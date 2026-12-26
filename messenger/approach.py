"""Shared controls and nonblocking delivery for the approach map and sections."""
from __future__ import annotations

import asyncio
import logging
import re
import secrets
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event

from gfs_core import GfsProfileError

from .callback_codec import encode_callback
from .mini_launch import launch_rows
from .contracts import MessengerGateway, NormalizedEvent, UiButton, UiKeyboard
from .state import FlowState

LOG = logging.getLogger(__name__)
RADII_KM = ("100", "200", "300", "500")
SECTORS = tuple(map(str, range(13)))
SPEEDS = ("180", "300", "360", "600")
HEIGHTS_M = ("500", "1000", "1500", "2000", "3000", "5000")
SETTINGS_LABEL = "⚙️ Дальность и критерии"
OPEN = encode_callback("product", "open", "approach")
SETTINGS = UiButton(SETTINGS_LABEL, "callback", encode_callback("approach", "settings"))
HOME = UiButton("🏠 Меню", "callback", encode_callback("flow", "home"))
NEW_POINT = UiButton("📍 Другая точка", "callback", OPEN)
RESULT_KEYS = UiKeyboard.from_rows([[SETTINGS], [NEW_POINT, HOME]])
CANCEL_KEYS = UiKeyboard.from_rows([[UiButton("✖️ Остановить", "callback", encode_callback("approach", "cancel"))]])


def point_payload(state: FlowState, action: str, value: int) -> str:
    if "_point_token" not in state.params:
        state.params["_point_token"] = secrets.token_hex(4)
    return encode_callback("approach", action, f"{state.params['_point_token']}.{value}")


def retry_keys(state: FlowState, lead: int, *, pack: bool) -> UiKeyboard:
    retry = UiButton(f"🔄 Повторить +{lead} ч", "callback", point_payload(state, "pack" if pack else "lead", lead))
    change = UiButton("🕒 Другой срок", "callback", point_payload(state, "leadpage", 0))
    return UiKeyboard.from_rows([[retry], [change], *RESULT_KEYS.rows])


def error_message(exc: Exception) -> str:
    """Only short, localised diagnostics belong in the chat and Mini App."""
    if isinstance(exc, GfsProfileError):
        detail = str(exc).strip()
        if 0 < len(detail) <= 180 and re.fullmatch(
                r"(?:[А-Яа-яЁё0-9 +.,()°…–—-]|GFS|NOMADS|GRIB|UTC)+", detail):
            return detail
        return "Не удалось получить данные GFS. Повторите позже или выберите другой срок."
    return "Не удалось завершить расчёт GFS. Повторите позже."


async def show_settings(event: NormalizedEvent, gateway: MessengerGateway, argument: str = "", *,
                        point_token: str = "", panel: str = "") -> None:
    from approach_settings import settings_text

    try:
        text = await asyncio.to_thread(settings_text, event.platform, event.user_id, argument)
    except ValueError as exc:
        text = str(exc)
    except Exception:
        LOG.exception("Approach preferences unavailable")
        text = "Настройки подлёта временно недоступны. Повторите /approach_settings."
    presets = [UiButton(f"{v} км", "callback", encode_callback("approach", "radius", v))
               for v in RADII_KM]
    heights = [UiButton(f"{v} м", "callback", encode_callback("approach", "height", v))
               for v in HEIGHTS_M]
    speeds = [UiButton(f"{v} км/ч", "callback", encode_callback("approach", "speed", v))
              for v in SPEEDS]
    timed = [UiButton(label, "callback", encode_callback("approach", "timed", value))
             for label, value in (("⏱ 12 секторов", "on"), ("Только срезы", "off"))]
    back = (UiButton("🕒 К срокам", "callback", encode_callback("approach", "leadpage", f"{point_token}.0"))
            if point_token else UiButton("🧭 Подлёт", "callback", OPEN))
    def button(label, page):
        return UiButton(label, "callback", encode_callback("approach", "panel", page))

    if panel == "sector":
        buttons = [UiButton(f"{i:02} · {(i-1)*30:03}°", "callback", encode_callback("approach", "sector", i))
                   for i in range(1, 13)]
        auto = UiButton("Автовыбор оси", "callback", encode_callback("approach", "sector", 0))
        rows = [buttons[i:i+3] for i in range(0, 12, 3)] + [[auto, button("Назад", "main")]]
    elif panel == "motion":
        rows = [speeds[:2], speeds[2:], timed, [button("Входной сектор", "sector"), button("Назад", "main")]]
    else:
        rows = [presets[:2], presets[2:], heights[:3], heights[3:], [button("⏱ Скорость", "motion"),
                button("🧭 Сектор", "sector")], [back, HOME]]
    keyboard = UiKeyboard.from_rows([*launch_rows(event), *rows])
    if event.event_type == "CALLBACK" and event.message_id and (argument or panel):
        try:
            await gateway.edit_text(event.chat_id, event.message_id, text, keyboard=keyboard)
        except Exception:
            # Telegram may reject an identical card on a second press.
            LOG.debug("Settings card refresh skipped", exc_info=True)
    else:
        await gateway.send_text(event.chat_id, text, keyboard=keyboard)


@dataclass
class _Job:
    cancel: Event
    text: str
    status_id: str = ""
    task: asyncio.Task | None = None
    waiting: bool = False


def stop_job(job):
    """Cancel queued work promptly. Running threads stop at a progress boundary."""
    job.cancel.set()
    if job.waiting and job.task:
        job.waiting = False
        job.task.cancel()


class ApproachJobs:
    """One job per user and chat. Keep the shared GFS slot until the worker exits."""

    def __init__(self):
        self.jobs: dict[tuple[str, str, str], _Job] = {}

    @staticmethod
    def key(event):
        return event.platform, event.user_id, event.chat_id

    def active(self, event):
        return self.key(event) in self.jobs

    async def control(self, event, gateway, command):
        job = self.jobs.get(self.key(event))
        if job is None:
            await gateway.send_text(event.chat_id, "Сейчас расчёта нет. Откройте /approach.")
            return
        if command == "cancel":
            stop_job(job)
            job.text = "Останавливаю расчёт направлений подлёта…"
        if job.status_id:
            try:
                await gateway.edit_text(event.chat_id, job.status_id, job.text,
                                        keyboard=None if job.cancel.is_set() else CANCEL_KEYS)
            except Exception:
                # An unchanged status can be rejected by the platform.
                await gateway.send_text(event.chat_id, job.text)

    async def start(self, router, event, gateway, point, lead, run, *, pack=False):
        key = self.key(event)
        if key in self.jobs:
            await gateway.send_text(event.chat_id, "Расчёт уже идёт. /status · /cancel")
            return
        # Keep only a user-pinned run. Retrying an automatic selection rechecks fXXX.idx.
        previous = router.sessions.get(*key)
        pinned = previous.pending_run if previous and previous.step == "choose_lead" else run
        state = FlowState(product="approach", step="calculating", point=point, pending_run=pinned)
        router.sessions.set(*key, state)
        header = f"🧭 Направления подлёта · +{lead} ч\n📍 {point.label}\n"
        job = self.jobs[key] = _Job(Event(), header + f"Проверяю GFS f{lead:03d}.idx…")
        try:
            status = await gateway.send_text(event.chat_id, job.text, keyboard=CANCEL_KEYS)
            job.status_id = status.message_id
            job.task = asyncio.create_task(self._work(router, event, gateway, state, lead, run, header, job, pack))
        except BaseException:
            self.jobs.pop(key, None)
            if router.sessions.get(*key) is state:
                router.sessions.clear(*key)
            raise

    async def _work(self, router, event, gateway, state, lead, run, header, job, pack):
        point = state.point
        key = self.key(event)
        result = None
        loop = asyncio.get_running_loop()

        def update(message):
            if message and not job.cancel.is_set():
                job.text = header + str(message)

        def progress(info):
            # The worker can stop between downloads, decoding and rendering.
            if job.cancel.is_set():
                raise GfsProfileError("Расчёт подлёта отменён.")
            loop.call_soon_threadsafe(update, info.get("message"))

        async def edit(text, keyboard=None):
            await gateway.edit_text(event.chat_id, job.status_id, text, keyboard=keyboard)

        async def finish(text, keyboard):
            try:
                await edit(text, keyboard)
            except Exception:
                LOG.warning("Could not edit approach status", exc_info=True)
                try:
                    await gateway.send_text(event.chat_id, text, keyboard=keyboard)
                except Exception:
                    LOG.warning("Could not deliver approach status", exc_info=True)

        try:
            from approach_product import build_approach

            if job.cancel.is_set():
                await finish("Расчёт подлёта отменён.", RESULT_KEYS)
                return
            job.waiting = True
            async with router.gfs_semaphore:
                job.waiting = False
                if not job.cancel.is_set():
                    task = asyncio.create_task(asyncio.to_thread(
                        build_approach, point.lat, point.lon, lead, point.label, event.platform,
                        event.user_id, progress=progress, run=run, cancel_event=job.cancel,
                        **({"force_timed": True} if pack else {}),
                    ))
                    previous = job.text
                    while not task.done():
                        await asyncio.wait({task}, timeout=router.progress_interval_seconds)
                        if not task.done() and not job.cancel.is_set() and previous != job.text:
                            previous = job.text
                            try:
                                await edit(previous, CANCEL_KEYS)
                            except Exception:
                                LOG.debug("Progress edit skipped", exc_info=True)
                    result = await task

            if job.cancel.is_set():
                await finish("Расчёт подлёта отменён.", RESULT_KEYS)
                return
            job.text = header + "Отправляю карту, разрезы и таблицы…"
            with TemporaryDirectory(prefix="gfs-approach-") as folder:
                if result.matrix_png:
                    media = (
                        ("matrix.png", result.matrix_png, "Столбец — сектор, строка — высота входа. В ячейке — причина и участок в км от центра."),
                        ("overview.png", result.overview_png, "12 направлений • фон на старте, линии с учётом времени"),
                        ("comparison.png", result.comparison_png, "Разрезы по времени • облачность, обледенение, болтанка, ВНГО"),
                        *([("time_section.png", result.time_png, "Подробно • выбранный сектор и высота")] if pack else []),
                        ("matrix.csv", result.matrix_csv, "240 оценок • причины, удаление и время UTC"),
                    )
                else:
                    media = (
                        ("time_section.png", result.time_png, "⏱ Высота и погода по времени UTC"),
                        ("approach.png", result.map_png, "🧭 Подлёт · 🟢 сильный сигнал · 🟡 средний · 🔴 без срабатываний"),
                        ("approach_sections.png", result.sections_png, "Разрезы по азимутам · высота над землёй"),
                        ("approach.csv", result.csv_bytes, "CSV · погода по осям, доли площади и путь до центра"),
                    )
                for name, data, caption in (*media,
                    ("approach.zip", result.bundle, "Карта по высотам и все ячейки · распакуйте ZIP и откройте approach.html"),
                ):
                    if job.cancel.is_set():
                        await finish("Отправка остановлена.", RESULT_KEYS)
                        return
                    if not data:
                        continue
                    path = Path(folder) / name
                    path.write_bytes(data)
                    if path.suffix == ".png":
                        await gateway.send_image(event.chat_id, path, caption=caption)
                    else:
                        await gateway.send_file(event.chat_id, path, filename=name, caption=caption)
            await finish(result.summary, UiKeyboard.from_rows([*launch_rows(event, point, lead), *RESULT_KEYS.rows]))
        except asyncio.CancelledError:
            if not job.cancel.is_set():
                raise
            await finish("Расчёт подлёта отменён.", RESULT_KEYS)
        except Exception as exc:
            keyboard = RESULT_KEYS
            detail = "Расчёт подлёта отменён."
            if not job.cancel.is_set():
                LOG.exception("Approach product failed")
                detail = header + (error_message(exc) if result is None else
                                   "Не удалось отправить все результаты. Повторите позже.")
                # Do not replace a newer point or reopen a dismissed wizard.
                if router.sessions.get(*key) is state:
                    state.step = "choose_lead"
                    router.sessions.set(*key, state)
                    keyboard = retry_keys(state, lead, pack=pack)
            await finish(detail, keyboard)
        finally:
            self.jobs.pop(key, None)
            if state.step == "calculating" and router.sessions.get(*key) is state:
                router.sessions.clear(*key)

    async def wait_idle(self):
        await asyncio.gather(*(job.task for job in self.jobs.values() if job.task is not None))

    async def shutdown(self):
        for job in self.jobs.values():
            stop_job(job)
        await self.wait_idle()
