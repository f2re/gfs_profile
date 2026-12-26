"""Shared route weather cards, native buttons and cancellable background jobs."""
from __future__ import annotations

import asyncio
from messenger.runtime_resources import run_geocode
import base64
import hashlib
import hmac
import logging
import secrets
import struct
from dataclasses import replace
from threading import Event, Lock

from geocode import GeoPoint
from gfs_core import GfsRun, GfsProfileError, canonical_leads
from forecast_presentation import forecast_run_label, forecast_valid_range_label
from route_weather_config import ROUTE_MAP_CONTEXT_KM
from datetime import timedelta
from .location_history import recent_rows
from .product_locations import pick_recent, save_choice
from .callback_codec import encode_callback, decode_callback, CallbackCodecError
from .contracts import ProgressEvent, UiButton
from .meteogram_router import MeteogramMessengerRouter
from .menu_catalog import is_cancel_text
from .route_map_service import (LAYERS, build_route_map_product_result, cleanup_route_map_result, normalize_route_map_params,
                                parse_route_map_input)
from .router import _command_args, menu_keyboard
from .state import FlowState

_LAYER_CODES = tuple(LAYERS)
_WIRE = struct.Struct("!6s4iHHBHHHIBB")
LOG = logging.getLogger(__name__)


def _owner(event):
    return hashlib.blake2s("\0".join((event.platform, event.user_id, event.chat_id)).encode(), digest_size=6).digest()


def route_map_payload(action, origin, destination, params, *, event, run=None):
    p = normalize_route_map_params(params)
    # Bits 5–6 extend the old wire format without increasing its 64-byte payload.
    # A legacy payload has zero high bits, preserving the new 500 km default.
    flags = (_LAYER_CODES.index(p["layer"]) | (8 if p["wind_field"] == "gust" else 0)
             | (16 if p["mode"] == "single" else 0) | (ROUTE_MAP_CONTEXT_KM.index(p["context"]) << 5))
    coords = [int(round(float(v)*10000)) for v in (origin.lat, origin.lon, destination.lat, destination.lon)]
    raw = _WIRE.pack(_owner(event), *coords, p["from"], p["to"], p["step"], p["corridor"], p["level"],
                     round(p["wind"]*10), int(run.date) if run else 0, int(run.cycle) if run else 255, flags)
    return encode_callback("rm", action, base64.urlsafe_b64encode(raw).decode().rstrip("="))


def route_map_from_payload(payload, event):
    cb = decode_callback(payload)
    if cb.scope != "rm" or not cb.value:
        raise ValueError("В кнопке нет параметров маршрута")
    try:
        raw = base64.b64decode(cb.value+"="*(-len(cb.value)%4), altchars=b"-_", validate=True)
        owner, lat1, lon1, lat2, lon2, start, end, step, corridor, level, wind, date, cycle, flags = _WIRE.unpack(raw)
        if not hmac.compare_digest(owner, _owner(event)):
            raise ValueError("Кнопка принадлежит другому пользователю или чату")
        context_code = flags >> 5
        if context_code >= len(ROUTE_MAP_CONTEXT_KM) or (flags & 7) >= len(_LAYER_CODES) or (date == 0) != (cycle == 255):
            raise ValueError("Повреждены параметры карты")
        if date and cycle not in (0, 6, 12, 18):
            raise ValueError("Некорректный цикл")
        points = [GeoPoint(lat/10000, lon/10000, f"{lat/10000:.4f}, {lon/10000:.4f}", "route_map")
                  for lat, lon in ((lat1,lon1),(lat2,lon2))]
        if any(not -90 <= p.lat <= 90 or not -180 <= p.lon <= 180 for p in points):
            raise ValueError("Некорректные координаты")
        p = normalize_route_map_params({"from":start,"to":end,"step":step,"corridor":corridor,
                "context":ROUTE_MAP_CONTEXT_KM[context_code],"level":level,
                "wind":wind/10,"layer":_LAYER_CODES[flags & 7],"wind_field":"gust" if flags & 8 else "wind",
                "mode":"single" if flags & 16 else "animation"})
        run = GfsRun(str(date), f"{cycle:02d}") if date else None
        if run is not None:
            run.run_datetime_utc
        return cb.action, *points, p, run
    except (struct.error, IndexError, ValueError) as exc:
        raise ValueError(str(exc) or "Параметры кнопки повреждены") from exc


def _button(label, action, origin, destination, params, event, run):
    return UiButton(label, "callback", route_map_payload(action,origin,destination,params,event=event,run=run))


def _time_params(params, key, value):
    """Keep selected dates and increase the visible frame step when necessary."""
    candidate = {**params, key: value}
    if key == "from" and candidate["to"] < value:
        candidate["to"] = max(lead for lead in canonical_leads() if lead <= min(384, value+24))
    if key == "to" and value < candidate["from"]:
        raise ValueError("Конец периода раньше начала")
    if key == "to" and value != candidate["from"]:
        candidate["mode"] = "animation"
    for step in range(params["step"], 25):
        try:
            return normalize_route_map_params({**candidate, "step": step})
        except (ValueError, GfsProfileError):
            continue
    raise ValueError("Для этих сроков нужен другой начальный срок или более короткий период")


def _animation_params(params):
    candidate = {**params, "mode": "animation"}
    if candidate["to"] == candidate["from"]:
        try:
            return _time_params(candidate, "to", min(384, candidate["from"] + 24))
        except ValueError:
            pass
    return normalize_route_map_params(candidate)


class RouteMapMessengerRouter(MeteogramMessengerRouter):
    def __init__(self, dependencies, *, route_map_builder=build_route_map_product_result, **kwargs):
        super().__init__(dependencies, **kwargs)
        self.route_map_builder = route_map_builder
        self.route_map_jobs = {}

    @staticmethod
    def _route_map_key(event):
        return event.platform, event.user_id, event.chat_id

    async def _text(self,event,gateway):
        command = (event.command or "").lower().lstrip("/")
        state = self.sessions.get(event.platform,event.user_id,event.chat_id)
        active = state is not None and state.product == "route_map"
        if active or self._route_map_key(event) in self.route_map_jobs:
            if command == "cancel" or is_cancel_text(event.text):
                await self.cancel_route_map(event,gateway)
                return
            if command == "status":
                await self._route_map_status(event,gateway)
                return
        if command == "route_map":
            raw = _command_args(event.text or "")
            if raw:
                await self._route_map_resolve(event,gateway,raw,direct=True)
            else:
                self.sessions.set(event.platform,event.user_id,event.chat_id,FlowState(product="route_map",step="await_route"))
                await gateway.send_text(event.chat_id,"🗺️ Погода по маршруту\nВведите начало → конец, например Москва → Тула. Можно отправить геолокацию старта.",
                    keyboard=menu_keyboard([[UiButton("📍 Старт из геолокации","request_location")], *await recent_rows(self, event, "route_map")]))
            return
        if not command and active:
            if event.platform == "telegram" and (event.text or "").strip().startswith("🕘 "):
                await self._route_map_recent(event, gateway, state, None, state.step)
            elif state.step == "await_route":
                await self._route_map_resolve(event,gateway,event.text or "")
            elif state.step == "await_destination":
                await self._route_map_find(event,gateway,state,event.text or "",1)
            else:
                await gateway.send_text(event.chat_id,"Выберите вариант кнопкой или начните заново через /route_map.")
            return
        await super()._text(event,gateway)

    async def _location(self,event,gateway):
        state=self.sessions.get(event.platform,event.user_id,event.chat_id)
        if state is not None and state.product=="route_map" and event.location:
            point = GeoPoint(event.location.lat, event.location.lon,
                             f"геолокация {event.location.lat:.4f}, {event.location.lon:.4f}", event.platform)
            if state.step == "choose_point":
                await self._route_map_pick(event, gateway, state, point, state.params["candidate_index"])
            elif state.step in {"await_route", "await_destination"}:
                await self._route_map_accept(event, gateway, state, point)
            return
        await super()._location(event,gateway)

    async def _route_map_recent(self, event, gateway, state, value, step):
        if state is None or state.product != "route_map" or step not in {"await_route", "await_destination"}:
            await gateway.send_text(event.chat_id, "Выбор устарел. Начните /route_map заново.")
            return
        point = await pick_recent(self, event, gateway, state, value, step=step)
        if point:
            await self._route_map_accept(event, gateway, state, point)

    async def _route_map_accept(self, event, gateway, state, point):
        if state.step == "await_destination":
            await self._route_map_pick(event, gateway, state, point, 1)
            return
        await save_choice(self, event, point, activate=False, count=True)
        if self.sessions.get(event.platform, event.user_id, event.chat_id) is not state:
            return
        state.params = {"points": [point], "params": normalize_route_map_params(), "run": None, "direct": False}
        state.step = "await_destination"
        await gateway.send_text(
            event.chat_id, f"Старт: {point.label}. Выберите пункт назначения или введите город или координаты.",
            keyboard=menu_keyboard([[UiButton("📍 Финиш из геолокации", "request_location")],
                                    *await recent_rows(self, event, "rmq", exclude=point)]),
        )

    async def _route_map_resolve(self,event,gateway,text,direct=False):
        try:
            parsed=parse_route_map_input(text)
        except (ValueError,GfsProfileError) as exc:
            await gateway.send_text(event.chat_id,str(exc))
            return
        state=FlowState(product="route_map",step="searching",params={"points":[],"queries":[parsed.origin_query,parsed.destination_query],
                       "params":parsed.params,"run":parsed.run,"direct":direct})
        self.sessions.set(event.platform,event.user_id,event.chat_id,state)
        await self._route_map_find(event,gateway,state,parsed.origin_query,0)

    async def _route_map_find(self,event,gateway,state,query,index):
        state.step="searching"
        try:
            candidates=await asyncio.wait_for(run_geocode(self.deps.geocode,query,5),timeout=30)
            if self.sessions.get(event.platform,event.user_id,event.chat_id) is not state:
                return
            if not candidates:
                raise ValueError("Пункт не найден. Уточните название или координаты.")
            if len(candidates)==1:
                await self._route_map_pick(event,gateway,state,candidates[0],index)
                return
            state.step="choose_point"
            state.candidates=list(candidates[:5])
            nonce=secrets.token_hex(3)
            state.params.update({"candidate_index":index,"nonce":nonce})
            buttons=[[UiButton(str(c.label)[:65],"callback",encode_callback("rmq","pick",f"{nonce}.{i}"))] for i,c in enumerate(state.candidates)]
            await gateway.send_text(event.chat_id,"Выберите "+("начало" if index==0 else "конец")+" маршрута",keyboard=menu_keyboard(buttons))
        except Exception as exc:
            if self.sessions.get(event.platform,event.user_id,event.chat_id) is state:
                state.step="await_route" if index==0 else "await_destination"
                detail = str(exc)[:250] if isinstance(exc, ValueError) else "Уточните название или отправьте координаты."
                await gateway.send_text(event.chat_id,f"Не удалось найти пункт. {detail}")

    async def _route_map_pick(self,event,gateway,state,point,index):
        await save_choice(self, event, point, activate=False, count=True)
        if self.sessions.get(event.platform, event.user_id, event.chat_id) is not state:
            return
        if index==0:
            state.params["points"]=[point]
            await self._route_map_find(event,gateway,state,state.params["queries"][1],1)
        else:
            origin=state.params["points"][0]
            if state.params.get("direct"):
                await self._route_map_start(event,gateway,origin,point,state.params["params"],state.params.get("run"))
            else:
                await self._route_map_card(event,gateway,origin,point,state.params["params"],state.params.get("run"))

    async def _route_map_page(self,event,gateway,origin,destination,params,run,text,rows):
        self.sessions.set(event.platform,event.user_id,event.chat_id,FlowState(product="route_map",step="params",
                         params={"origin":origin,"destination":destination,"params":params,"run":run}))
        keyboard=menu_keyboard(rows)
        if event.event_type=="CALLBACK" and event.message_id:
            try:
                await gateway.edit_text(event.chat_id,event.message_id,text,keyboard=keyboard)
                return
            except Exception as exc:
                if "not modified" in str(exc).lower():
                    return
        await gateway.send_text(event.chat_id,text,keyboard=keyboard)

    async def _route_map_card(self,event,gateway,origin,destination,params=None,run=None):
        p=normalize_route_map_params(params)
        b=lambda title,action,q=p:_button(title,action,origin,destination,q,event,run)
        mode="Анимация" if p["mode"]=="animation" else "Одна карта"
        text=(f"🗺️ Погода по маршруту\n{origin.label} → {destination.label}\n{LAYERS[p['layer']]} · {mode}\n"
              f"+{p['from']}…+{p['to']} ч от расчёта · шаг до {p['step']} ч\n"
              f"Охват карты — {p['context']} км вокруг маршрута\n"
              f"Коридор оценки — по {p['corridor']} км с каждой стороны\n")
        if run:
            text+=forecast_run_label(run)+"\n"+forecast_valid_range_label(run.run_datetime_utc+timedelta(hours=p["from"]),run.run_datetime_utc+timedelta(hours=p["to"]))+"\n"
        else:
            text+="Цикл и календарные сроки уточнятся при проверке данных.\n"
        if p["layer"] in {"icing","all","hazards"}:text+=f"Обледенение на {p['level']} гПа\n"
        if p["layer"] in {"wind","all","hazards"}:text+=("Порывы у земли" if p["wind_field"]=="gust" else "Ветер на 10 м")+f" от {p['wind']:g} м/с\n"
        text+="Время кадра относится ко всей карте."
        rows=[[b("▶️ Построить","r"),b("☁️ Выбрать слой","l")],
              [b("🕒 Начало","f"),b("🕒 Конец","t")],
              [b("🎞 Анимация","c",_animation_params(p)),b("🖼 Один срок","c",{**p,"mode":"single"})],
              [b("⚙️ Параметры","o"),b("❓ Как читать","h")],
              [b("↩ Другой маршрут","n"),b("✖️ Отмена","x")]]
        await self._route_map_page(event,gateway,origin,destination,p,run,text,rows)

    async def _callback(self,event,gateway):
        try: cb=decode_callback(event.callback_payload or "")
        except CallbackCodecError:
            await super()._callback(event,gateway)
            return
        if cb.scope in {"route_map", "rmq"} and cb.action == "recent":
            await gateway.answer_callback(event)
            state = self.sessions.get(event.platform, event.user_id, event.chat_id)
            step = "await_route" if cb.scope == "route_map" else "await_destination"
            await self._route_map_recent(event, gateway, state, cb.value, step)
            return
        if cb.scope=="rmq":
            await gateway.answer_callback(event)
            state=self.sessions.get(event.platform,event.user_id,event.chat_id)
            value=(cb.value or "").split(".")
            if state is None or state.product!="route_map" or state.step!="choose_point" or len(value)!=2 or value[0]!=state.params.get("nonce") or not value[1].isdigit() or int(value[1])>=len(state.candidates):
                await gateway.send_text(event.chat_id,"Выбор пункта устарел. Начните /route_map заново.")
                return
            await self._route_map_pick(event,gateway,state,state.candidates[int(value[1])],state.params["candidate_index"])
            return
        if cb.scope!="rm":
            await super()._callback(event,gateway)
            return
        await gateway.answer_callback(event)
        try:
            action,origin,destination,p,run=route_map_from_payload(event.callback_payload,event)
            state=self.sessions.get(event.platform,event.user_id,event.chat_id)
            if state is not None and state.product=="route_map":
                known=state.params
                for key,point in (("origin",origin),("destination",destination)):
                    old=known.get(key)
                    if old and abs(old.lat-point.lat)<.00011 and abs(old.lon-point.lon)<.00011:
                        if key=="origin":origin=old
                        else:destination=old
            b=lambda title,a,q=p:_button(title,a,origin,destination,q,event,run)
            if action=="r":await self._route_map_start(event,gateway,origin,destination,p,run)
            elif action=="x":await self.cancel_route_map(event,gateway)
            elif action=="s":await self._route_map_status(event,gateway)
            elif action=="n":
                await self._text(replace(event,command="route_map",text="/route_map",event_type="COMMAND"),gateway)
            elif action=="u":
                await self._route_map_start(event,gateway,origin,destination,p,None)
            elif action=="c":
                await self._route_map_card(event,gateway,origin,destination,p,run)
            elif action=="l":
                keys=("hazards", *(key for key in LAYERS if key != "hazards"))
                buttons=[b(("✓ " if key==p["layer"] else "")+LAYERS[key],"c",{**p,"layer":key}) for key in keys]
                await self._route_map_page(event,gateway,origin,destination,p,run,"Что показать на карте",[buttons[i:i+2] for i in range(0,len(buttons),2)]+[[b("⬅️ Назад","c")]])
            elif action=="v":
                text=("Охват карты\nВыберите, сколько километров вокруг маршрута показать для обзора подходящих зон.\n"
                      f"Коридор оценки остаётся по {p['corridor']} км с каждой стороны.")
                choices=[b(("✓ " if value==p["context"] else "")+f"{value} км","c",{**p,"context":value})
                         for value in sorted(ROUTE_MAP_CONTEXT_KM)]
                await self._route_map_page(event,gateway,origin,destination,p,run,text,
                    [choices[i:i+2] for i in range(0,len(choices),2)]+[[b("⬅️ Назад","o")]])
            elif action=="d":
                text=("Коридор оценки\nШирина полосы по обе стороны маршрута для его сводки. "
                      "Погода за границами этой полосы остаётся видна на карте.\n"
                      f"Охват карты — {p['context']} км вокруг маршрута.")
                await self._route_map_page(event,gateway,origin,destination,p,run,text,
                    [[b(("✓ " if value==p["corridor"] else "")+f"±{value} км","c",{**p,"corridor":value})
                      for value in (25,50,100)], [b("⬅️ Назад","o")]])
            elif action in {"o","h"}:
                if action=="h":
                    text=("Каждый кадр показывает один срок GFS на всём маршруте. Даты указаны в UTC, МСК = UTC + 3 ч.\n"
                          "Погода показана на всей карте, включая подходящие зоны за пределами коридора. Серый пунктир — коридор оценки маршрута.\n"
                          "Серая штриховка означает отсутствие данных. Цветовая шкала относится к выбранному слою.\n"
                          "Для обледенения выбран уровень давления. Порог сильного ветра задаётся в м/с.\n"
                          "Анимация показывает изменения зон между сроками. Фиолетовый пунктир — зона достижения порога ветра в предыдущий срок.")
                    rows=[[b("⬅️ Назад","c")]]
                else:
                    text=("Параметры карты\nОхват задаёт размер обзора вокруг маршрута, коридор — полосу для его сводки. "
                          "Шаг по времени и порог сильного ветра настраиваются ниже. "
                          "До 18 кадров в анимации. Показаны подходящие шаги. Уровень обледенения выбирается отдельно.")
                    steps=[]
                    for value in (1,3,6,12,24):
                        try:steps.append(b(f"Шаг {value} ч","c",{**p,"step":value}))
                        except (ValueError,GfsProfileError):continue
                    rows=[[b("🗺️ Охват карты","v"),b("↔ Коридор оценки","d")],
                          *([steps[i:i+3] for i in range(0,len(steps),3)]),
                          [b(f"От {v} м/с","c",{**p,"wind":v}) for v in (10,15,20)],
                          [b("Ветер 10 м","c",{**p,"wind_field":"wind"}),b("Порывы","c",{**p,"wind_field":"gust"})],
                          [b("Уровень обледенения","z"),b("⬅️ Назад","c")]]
                await self._route_map_page(event,gateway,origin,destination,p,run,text,rows)
            elif action=="z":
                from icing_config import ICING_LEVELS_HPA
                choices=[b(f"{v} гПа","c",{**p,"level":v}) for v in ICING_LEVELS_HPA]
                await self._route_map_page(event,gateway,origin,destination,p,run,"Обледенение · уровень давления",[choices[i:i+3] for i in range(0,len(choices),3)]+[[b("⬅️ Назад","c")]])
            elif action[:1] in {"f","t"} and (len(action)==1 or action[1:].isdigit()):
                page=int(action[1:]) if len(action)>1 else None
                key="from" if action[0]=="f" else "to"
                leads=canonical_leads()
                if page is not None:page=min(page,(len(leads)-1)//12)
                choices=leads[page*12:(page+1)*12] if page is not None else sorted({0,3,6,12,24,48,p[key]})
                buttons=[]
                for v in choices:
                    try:buttons.append(b(f"+{v} ч","c",_time_params(p,key,v)))
                    except (ValueError,GfsProfileError):continue
                nav=[]
                if page is None:nav.append(b("Все сроки до +384 ч",action[0]+"0"))
                else:
                    if page:nav.append(b("← Раньше",action[0]+str(page-1)))
                    if (page+1)*12<len(leads):nav.append(b("Позже →",action[0]+str(page+1)))
                rows=[buttons[i:i+3] for i in range(0,len(buttons),3)]+([nav] if nav else [])+[[b("⬅️ Назад","c")]]
                text="Выберите "+("начальный" if key=="from" else "конечный")+" срок от расчёта GFS.\nПри расширении периода шаг увеличивается, чтобы осталось до 18 кадров."
                if not buttons:text+="\nНа этой странице нет сроков для текущего начала. Измените начало периода."
                await self._route_map_page(event,gateway,origin,destination,p,run,text,rows)
        except (ValueError,TypeError,GfsProfileError) as exc:
            await gateway.send_text(event.chat_id,f"Параметры карты. {exc}")

    async def _route_map_start(self,event,gateway,origin,destination,params,run):
        key=self._route_map_key(event)
        if key in self.route_map_jobs:
            await gateway.send_text(event.chat_id,"Карта уже рассчитывается. /status или /cancel.")
            return
        p=normalize_route_map_params(params)
        controls=menu_keyboard([[_button("✖️ Остановить","x",origin,destination,p,event,run)]])
        job={"cancel":Event(),"progress":ProgressEvent("check","Проверяю сроки GFS"),"lock":Lock(),
             "status":None,"keyboard":controls}
        self.route_map_jobs[key]=job
        self.sessions.clear(event.platform,event.user_id,event.chat_id)
        try:
            job["status"]=await gateway.send_text(event.chat_id,f"⏳ Карта {origin.label} → {destination.label}\nПроверяю сроки GFS…",
                keyboard=controls)
        except BaseException:
            self.route_map_jobs.pop(key,None)
            raise
        job["task"]=asyncio.create_task(self._route_map_work(event,gateway,origin,destination,p,run,job))

    async def _route_map_work(self,event,gateway,origin,destination,p,run,job):
        result=None
        def progress(value):
            with job["lock"]:job["progress"]=value
        async def build():
            async with self.gfs_semaphore:
                if job["cancel"].is_set():return None
                return await asyncio.to_thread(self.route_map_builder,origin,destination,p,run,
                      progress_callback=progress,cancel_event=job["cancel"])
        task=asyncio.create_task(build())
        last=""
        try:
            while not task.done():
                await asyncio.wait({task},timeout=self.progress_interval_seconds)
                with job["lock"]:e=job["progress"]
                text="⏳ "+origin.label+" → "+destination.label+"\n"+e.message
                if job["cancel"].is_set():text="Останавливаю расчёт карты…"
                if text!=last and not task.done():
                    try:await gateway.edit_text(event.chat_id,job["status"].message_id,text,keyboard=job["keyboard"])
                    except Exception:pass
                    last=text
            result=await task
            if job["cancel"].is_set() or result is None:
                await gateway.edit_text(event.chat_id,job["status"].message_id,"Расчёт карты остановлен.")
                return
            # Controls carry the actual run and survive process restarts. Finishing
            # a job does not replace a different wizard opened while it ran.
            actual=GfsRun(str(result.metadata["run_date"]),str(result.metadata["run_cycle"]))
            b=lambda title,action:_button(title,action,origin,destination,p,event,actual)
            controls=menu_keyboard([[b("↻ Этот расчёт","r"),b("🔄 Новый расчёт","u")],
                                   [b("⚙️ Настроить","c"),b("☁️ Другой слой","l")]])
            await gateway.edit_text(event.chat_id,job["status"].message_id,result.summary,keyboard=controls)
            for a in result.attachments:
                if job["cancel"].is_set():
                    await gateway.edit_text(event.chat_id,job["status"].message_id,"Отправка карты остановлена.")
                    return
                if a.kind=="image":await gateway.send_image(event.chat_id,a.path,caption=a.caption)
                elif a.kind=="animation":await gateway.send_animation(event.chat_id,a.path,caption=a.caption)
                else:await gateway.send_file(event.chat_id,a.path,caption=a.caption,filename=a.filename)
        except asyncio.CancelledError:
            # A worker thread cannot be canceled by asyncio. Keep ownership of
            # its artifacts until it observes the cooperative cancellation flag.
            job["cancel"].set()
            try:result=await asyncio.shield(task)
            except BaseException:pass
            raise
        except Exception as exc:
            detail = str(exc)[:500] if isinstance(exc, (ValueError, GfsProfileError)) else "Сервис данных или формирования карты временно недоступен. Повторите расчёт."
            if not job["cancel"].is_set():LOG.exception("Route weather map failed for %s", self._route_map_key(event))
            message="Расчёт карты остановлен." if job["cancel"].is_set() else f"Не удалось построить карту. {detail}"
            try:await gateway.edit_text(event.chat_id,job["status"].message_id,message)
            except Exception:
                try:await gateway.send_text(event.chat_id,message)
                except Exception:pass
        finally:
            if result is not None:cleanup_route_map_result(result)
            self.route_map_jobs.pop(self._route_map_key(event),None)

    async def cancel_route_map(self,event,gateway):
        state=self.sessions.get(event.platform,event.user_id,event.chat_id)
        if state is not None and state.product=="route_map":
            self.sessions.clear(event.platform,event.user_id,event.chat_id)
        job=self.route_map_jobs.get(self._route_map_key(event))
        if job:
            job["cancel"].set()
            if job["status"]:
                await gateway.edit_text(event.chat_id,job["status"].message_id,"Останавливаю расчёт карты…")
        else:await gateway.send_text(event.chat_id,"Выбор карты отменён.",keyboard=menu_keyboard([]))

    async def _route_map_status(self,event,gateway):
        job=self.route_map_jobs.get(self._route_map_key(event))
        if job and job["status"]:
            with job["lock"]:text=job["progress"].message
            await gateway.edit_text(event.chat_id,job["status"].message_id,"⏳ "+text,keyboard=job["keyboard"])
        else:await gateway.send_text(event.chat_id,"Карта сейчас не рассчитывается. Настройте её кнопками.")

    async def route_map_wait_idle(self):
        """Drain route map jobs for shutdown and deterministic gateway checks."""
        tasks=[job["task"] for job in list(self.route_map_jobs.values()) if "task" in job]
        if tasks:await asyncio.gather(*tasks,return_exceptions=True)

    async def shutdown_route_maps(self):
        jobs=list(self.route_map_jobs.values())
        for job in jobs:job["cancel"].set()
        await self.route_map_wait_idle()
