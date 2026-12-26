"""Small authenticated Mini App on the existing single-worker messenger runtime."""
from __future__ import annotations

import asyncio
from messenger.runtime_resources import run_geocode
from dataclasses import asdict, dataclass, field
import gzip
import hmac
import json
import logging
import os
from pathlib import Path
import secrets
from threading import Event
import time
from urllib.parse import parse_qsl

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse

from approach_settings import HAZARDS, LIMITS, operator_settings
from gfs_core import GfsProfileError
from .approach import error_message, stop_job
from .location_history import point_by_id, recent_points, remember_point
from .mini_launch import public_base
from .platform_config import max_status, telegram_status

LOG = logging.getLogger(__name__)
FILES = Path(__file__).with_name("miniapp")
BRIDGES = {"telegram": "https://telegram.org/js/telegram-web-app.js?65",
           "max": "https://st.max.ru/js/max-web-app.js"}
HEADERS = {"Cache-Control": "private, no-store", "Referrer-Policy": "no-referrer",
           "X-Content-Type-Options": "nosniff"}
TTL = 900


def identify(platform, raw):
    """Accept only the signed user of this platform. Never take an ID from the request body."""
    if platform not in BRIDGES or not public_base() or not (telegram_status() if platform == "telegram" else max_status()).ready:
        raise HTTPException(404, "Mini App не подключено.")
    token = ((os.getenv("TELEGRAM_BOT_TOKEN") or os.getenv("BOT_TOKEN")) if platform == "telegram"
             else os.getenv("MAX_BOT_TOKEN"))
    try:
        if not isinstance(raw, str) or not raw:
            raise ValueError
        pairs = parse_qsl(raw, strict_parsing=True, keep_blank_values=True, max_num_fields=48, errors="strict")
        data = dict(pairs)
        signature = data.pop("hash")
        if len(data)+1 != len(pairs) or any("\n" in k or "\n" in v for k, v in pairs):
            raise ValueError
        check = "\n".join(f"{k}={v}" for k, v in sorted(data.items())).encode()
        key = hmac.digest(b"WebAppData", token.strip().encode(), "sha256")
        if not hmac.compare_digest(signature, hmac.digest(key, check, "sha256").hex()):
            raise ValueError
        if not -60 <= time.time() - int(data["auth_date"]) <= 3600:
            raise ValueError
        uid = json.loads(data["user"])["id"]
        if type(uid) is not int or uid <= 0:
            raise ValueError
        return (platform, str(uid)), data.get("start_param", "")
    except (ValueError, KeyError, TypeError, OverflowError, RecursionError):
        raise HTTPException(401, "Откройте Mini App заново из бота.") from None


def make_result(point, lead, prefs, progress, cancel):
    from approach_product import calculate_approach
    from approach_viewer import mobile_data
    cube, rows, _, _, run, valid, name, _ = calculate_approach(
        point["lat"], point["lon"], lead, point["label"], prefs, progress, cancel_event=cancel)
    progress({"message": "Формирую карту и разрезы…"})
    data = mobile_data(cube, rows, prefs=prefs, **point)
    data.update(name=name, run=run.isoformat(), valid=valid.isoformat(), lead=lead, prefs=asdict(prefs))
    return gzip.compress(json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode(), 4)


def parse_point(raw):
    if not isinstance(raw, dict) or any(type(raw.get(k)) not in (int, float) for k in ("lat", "lon")):
        raise ValueError
    lat, lon = raw["lat"], raw["lon"]
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise ValueError
    label = str(raw.get("label") or "").strip()[:80] or f"{lat:.4f}, {lon:.4f}"
    return dict(lat=lat, lon=lon, label=label)


@dataclass
class Job:
    id: str = field(default_factory=lambda: secrets.token_urlsafe(16))
    cancel: Event = field(default_factory=Event)
    state: str = "running"
    message: str = "Ожидаю расчёта GFS…"
    result: bytes = b""
    task: asyncio.Task | None = None
    finished: float = 0
    waiting: bool = False


class MiniApp:
    def __init__(self, router):
        self.router = router
        self.jobs = {}
        self.instance = secrets.token_hex(16)
        self.api = APIRouter(prefix="/mini/approach", include_in_schema=False)
        self.api.add_api_route("/{platform}", self.page, methods=["GET"])
        self.api.add_api_route("/{platform}/{action}", self.handle, methods=["POST"])

    async def page(self, platform: str):
        from approach_viewer import SECTION_JS
        if platform not in BRIDGES or not public_base():
            raise HTTPException(404)
        html = (FILES/"index.html").read_text().replace("@bridge@", BRIDGES[platform])
        html = html.replace("@style@", (FILES/"app.css").read_text())
        html = html.replace("@script@", SECTION_JS.read_text()+"\n"+(FILES/"app.js").read_text())
        return HTMLResponse(html, headers={**HEADERS, "X-GFS-Mini-Instance": self.instance, "Content-Security-Policy":
            "default-src 'none'; base-uri 'none'; form-action 'none'; img-src data:; connect-src 'self'; "
            "style-src 'unsafe-inline'; script-src 'unsafe-inline' "+BRIDGES[platform].split("?")[0]})

    async def handle(self, platform: str, action: str, request: Request):
        if request.headers.get("content-type", "").split(";")[0].lower() != "application/json":
            raise HTTPException(415)
        payload = bytearray()
        async for chunk in request.stream():
            if len(payload)+len(chunk) > 24576:
                raise HTTPException(413)
            payload.extend(chunk)
        try:
            body = json.loads(payload)
            if not isinstance(body, dict):
                raise ValueError
        except (ValueError, RecursionError):
            raise HTTPException(400, "Ошибка формата.") from None
        owner, start = identify(platform, body.get("initData"))
        result = await self.dispatch(owner, start, action, body)
        if isinstance(result, bytes):
            headers = dict(HEADERS)
            if "gzip" in request.headers.get("accept-encoding", ""):
                headers["Content-Encoding"] = "gzip"
            else:
                result = await asyncio.to_thread(gzip.decompress, result)
            return Response(result, media_type="application/json", headers=headers)
        return JSONResponse(result, headers=HEADERS)

    async def dispatch(self, owner, start, action, body):
        job = self.jobs.get(owner)
        if action == "init":
            prefs = await asyncio.to_thread(operator_settings, *owner)
            recent = await asyncio.to_thread(recent_points, self.router, *owner, limit=10)
            return dict(prefs=asdict(prefs), recent=recent, leads=self.router.deps.leads(), start=start,
                        hazards=HAZARDS, limits=LIMITS, active=job.id if job and job.state=="running" else None)
        if action == "find":
            query = body.get("query")
            if not isinstance(query, str) or not 1 <= len(query.strip()) <= 150:
                raise HTTPException(400, "Укажите город или координаты.")
            try:
                points = await run_geocode(self.router.deps.geocode, query.strip(), 5)
                return [dict(lat=p.lat, lon=p.lon, label=p.label) for p in points[:5]]
            except Exception:
                raise HTTPException(422, "Не удалось найти город. Укажите координаты.") from None
        if action == "calculate":
            if job and job.state == "running":
                raise HTTPException(409, "Расчёт уже выполняется.")
            lead = body.get("lead")
            if type(lead) is not int or lead not in self.router.deps.leads():
                raise HTTPException(422, "Выберите срок GFS.")
            try:
                if "recent_id" in body:
                    key = body["recent_id"]
                    if not isinstance(key, str) or not key or len(key) > 64:
                        raise ValueError
                    saved = await asyncio.to_thread(point_by_id, self.router, *owner, key)
                    if saved is None:
                        raise HTTPException(404, "Точка удалена. Выберите другую или введите город.")
                    point = dict(lat=saved.lat, lon=saved.lon, label=saved.label)
                else:
                    point = parse_point(body.get("point"))
            except (ValueError, TypeError):
                raise HTTPException(422, "Проверьте координаты.") from None
            edits = body.get("settings", "")
            if not isinstance(edits, str) or len(edits)>1024:
                raise HTTPException(422, "Проверьте параметры.")
            # Resolving a history ID yields to the event loop. Recheck before reserving a slot.
            if owner in self.jobs and self.jobs[owner].state == "running":
                raise HTTPException(409, "Расчёт уже выполняется.")
            if owner not in self.jobs and len(self.jobs) >= 16:
                completed = [(j.finished, key) for key, j in self.jobs.items() if j.finished]
                if not completed:
                    raise HTTPException(429, "Сервер занят. Повторите позже.")
                del self.jobs[min(completed)[1]]
            job = self.jobs[owner] = Job()
            try:
                # Preserve the user's chat-only timed=off preference. Mini App always needs all rows.
                if any(item.lower().startswith("timed=") for item in edits.split()):
                    raise ValueError("Режим расчёта задаётся в боте.")
                prefs = await asyncio.to_thread(operator_settings, *owner, edits)
                # A confirmed location remains available even if NOMADS subsequently fails.
                remembered = await asyncio.to_thread(remember_point, self.router, *owner,
                                                     saved if "recent_id" in body else point)
                recent = await asyncio.to_thread(recent_points, self.router, *owner, limit=10)
            except ValueError as exc:
                self.jobs.pop(owner, None)
                raise HTTPException(422, str(exc)) from None
            except BaseException:
                self.jobs.pop(owner, None)
                raise
            job.task = asyncio.create_task(self.work(owner, job, point, lead, prefs.edit("timed=on")))
            return {"id": job.id, "recent": recent, "remembered": remembered}
        if not job or job.id != body.get("id"):
            raise HTTPException(404, "Результат устарел. Повторите расчёт.")
        if action == "cancel" and job.state == "running":
            stop_job(job)
        if action in {"status", "cancel"}:
            return dict(state=job.state, message=job.message)
        if action == "result" and job.state == "done":
            return job.result
        raise HTTPException(404)

    def expire(self, owner, job_id):
        if owner in self.jobs and self.jobs[owner].id == job_id:
            self.jobs.pop(owner)

    async def work(self, owner, job, point, lead, prefs):
        loop = asyncio.get_running_loop()

        def progress(info):
            if job.cancel.is_set():
                raise GfsProfileError("Расчёт остановлен.")
            if info.get("message"):
                loop.call_soon_threadsafe(setattr, job, "message", str(info["message"])[:220])

        try:
            if job.cancel.is_set():
                return
            job.waiting = True
            async with self.router.gfs_semaphore:
                job.waiting = False
                if not job.cancel.is_set():
                    job.result = await asyncio.to_thread(make_result, point, lead, prefs, progress, job.cancel)
            job.state, job.message = "done", "Готово"
        except asyncio.CancelledError:
            if not job.cancel.is_set():
                raise
        except Exception as exc:
            job.state = "error"
            if not job.cancel.is_set():
                LOG.exception("Mini App calculation failed")
            job.message = error_message(exc)
        finally:
            if job.cancel.is_set():
                job.state, job.message, job.result = "cancelled", "Расчёт остановлен.", b""
            job.finished = time.monotonic()
            loop.call_later(TTL, self.expire, owner, job.id)

    async def shutdown(self):
        jobs = list(self.jobs.values())
        for job in jobs:
            stop_job(job)
        await asyncio.gather(*(job.task for job in jobs if job.task), return_exceptions=True)
        self.jobs.clear()
