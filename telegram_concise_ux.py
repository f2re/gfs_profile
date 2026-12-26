from __future__ import annotations

from composite_map_config import MAP_RADIUS_KM

"""Compact Telegram copy and stage-aware keyboards.

The reply keyboard with location sharing exists only while the bot is waiting
for a point. Home and parameter navigation use inline keyboards. The product
catalogue and source label are shared with the other messengers.
"""

import asyncio
import html
from typing import Any

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, ReplyKeyboardMarkup, ReplyKeyboardRemove
from telegram.constants import ParseMode
from telegram.ext import ApplicationHandlerStop, CallbackQueryHandler

from feature_flags import weathernext3_enabled
from forecast_presentation import FORECAST_READING_HELP
from messenger.menu_catalog import HOME_TEXT, PRODUCT_LABELS, product_button_label
from telegram_product_wizard import PRODUCT_WIZARD_KEY, copy_command, wizard_forecast_text
from telegram_ui import CANCEL_TEXT, is_cancel_text, location_keyboard, product_button_rows
from user_location_session import RECENT_LOCATION_PREFIX


def home_text() -> str:
    return HOME_TEXT


def help_text() -> str:
    return (
        "❓ Помощь · GFS data\n\n"
        "Выберите продукт, точку и срок. Быстрый запрос: Москва +24.\n\n"
        "/profile — вертикальный профиль\n"
        "/aero — аэрограмма\n"
        "/windgram — ветер, температура и влажность по высоте и времени\n"
        "/cloudgram — облака и осадки\n"
        "/meteogram — метеограмма или отчёт\n"
        "/map — карта, серия или анимация\n"
        "/icing — обледенение; район уже задан\n"
        "/route — разрез по маршруту\n"
        "/route_map — карта маршрута и анимация\n"
        "/approach — направления подлёта · /approach_settings — критерии\n"
        + ("/wn3 — WeatherNext 3\n" if weathernext3_enabled() else "")
        + "\nПримеры:\n"
        "<code>/profile Москва +24</code>\n"
        "<code>/route Москва -&gt; Санкт-Петербург +6</code>\n"
        "<code>/meteogram Москва ensemble=gefs days=5 format=pdf</code>\n\n"
        "/settings — точка и сохранённые параметры\n"
        "/schedule — автоматическая отправка\n"
        "/cycle — цикл · /status — доступность · /cancel — сброс\n\n"
        + html.escape(FORECAST_READING_HELP)
    )


def home_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        *product_button_rows(),
        [InlineKeyboardButton("🕒 Расписания", callback_data="home:schedule"),
         InlineKeyboardButton("⚙️ Настройки", callback_data="home:settings")],
        [InlineKeyboardButton("❓ Помощь", callback_data="home:help")],
    ])


def point_keyboard(recent_locations: list[Any] | None = None) -> ReplyKeyboardMarkup:
    return location_keyboard(recent_locations)


def point_prompt_text(state: dict[str, object]) -> str:
    product = str(state.get("product", ""))
    title = product_button_label(product) if product in PRODUCT_LABELS else "🌦️ GFS data"
    return f"{title}\n\n📍 Укажите город, координаты или отправьте геолокацию."


def _point_line(state: dict[str, object]) -> str:
    point = state.get("point")
    if not isinstance(point, dict):
        return "📍 Точка не выбрана"
    label = " ".join(str(point.get("label", "точка")).split())
    return f"📍 {label} · {float(point.get('lat', 0.0)):.4f}, {float(point.get('lon', 0.0)):.4f}"


def params_text(state: dict[str, object]) -> str:
    product = str(state.get("product", ""))
    point = _point_line(state)
    command = copy_command(state)
    command_line = f"\n<code>{html.escape(command)}</code>" if command else ""

    if product == "aero":
        body = f"{product_button_label(product)}\n{point}\n+{int(state.get('lead', 24))} ч · Skew-T · годограф"
    elif product == "windgram":
        param = {"wind": "ветер", "temp": "температура", "rh": "влажность"}.get(str(state.get("param", "wind")), "ветер")
        body = (
            f"{product_button_label(product)}\n{point}\n"
            f"{param} · +{int(state.get('from', 0))}…+{int(state.get('to', 120))} ч · "
            f"шаг {int(state.get('time_step', 6))} ч · до {int(state.get('top', 500))} гПа"
        )
    elif product == "cloudgram":
        mode = "упрощённый" if str(state.get("mode", "pro")) == "simple" else "профессиональный"
        body = (
            f"☁️ Облака и осадки\n{point}\n"
            f"{mode} · +{int(state.get('from', 0))}…+{int(state.get('to', 72))} ч · шаг {int(state.get('time_step', 3))} ч"
        )
    elif product == "map":
        mode = str(state.get("mode", "single"))
        if mode == "single":
            period = f"срок +{int(state.get('lead', 24))} ч"
            mode_label = "одна карта"
        else:
            period = f"+{int(state.get('from', 0))}…+{int(state.get('to', 24))} ч · шаг {int(state.get('time_step', 6))} ч"
            mode_label = "анимация" if mode == "gif" else "серия PNG"
        body = f"🗺️ Карта\n{point}\n{mode_label} · {period} · радиус {int(state.get('radius', MAP_RADIUS_KM))} км"
    else:
        body = f"Параметры\n{point}"
    timing = wizard_forecast_text(state)
    return body + ("\n" + timing if timing else "") + command_line


async def _remove_reply_keyboard(message) -> None:
    """Remove a previous reply keyboard without leaving a visible service row."""

    if message is None:
        return
    try:
        marker = await message.reply_text("\u2063", reply_markup=ReplyKeyboardRemove())
        await asyncio.sleep(0)
        try:
            await marker.delete()
        except Exception:
            pass
    except Exception:
        pass


def _patch_route_messages() -> None:
    import telegram_route as route

    if getattr(route, "_CONCISE_COPY_PATCHED", False):
        return
    original_route_command = route.route_command

    async def route_command(update, context) -> None:
        raw = " ".join(context.args or []).strip()
        if raw:
            await _remove_reply_keyboard(update.effective_message)
            await original_route_command(update, context)
            return
        route.record_telegram_user(update.effective_user)
        message = update.effective_message
        if not message:
            return
        await _remove_reply_keyboard(message)
        context.user_data[route.ROUTE_SESSION_KEY] = {
            "step": "await_route",
            "lead": 24,
            "speed": route.ROUTE_DEFAULT_SPEED_KMH,
            "mode": "simple",
            "spatial_step": int(route.ROUTE_SPATIAL_STEP_KM),
        }
        await message.reply_text(
            "✈️ Маршрутный профиль\n\n"
            "Введите начало и конец:\n"
            "<code>Москва -&gt; Санкт-Петербург</code>\n\n"
            "Далее выберите срок, скорость, детализацию и режим.",
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("✖️ Отмена", callback_data="route:cancel")]]),
        )

    def route_settings_text(state: dict[str, object]) -> str:
        origin = route._unpack_point(state["origin"])
        destination = route._unpack_point(state["destination"])
        speed = int(state.get("speed", route.ROUTE_DEFAULT_SPEED_KMH))
        lead = int(state.get("lead", 24))
        mode = "профи" if str(state.get("mode", "simple")) == "pro" else "упрощённый"
        grid = route.validate_spatial_step(int(state.get("spatial_step", route.ROUTE_SPATIAL_STEP_KM)))
        distance, duration, specs = route._route_plan(origin, destination, lead, speed, grid)
        max_lead = max(item[4] for item in specs)
        warning = "\n⚠️ Долгий расчёт: выберите 50 или 100 км." if len(specs) >= route.ROUTE_LONG_POINT_WARNING else ""
        return (
            f"✈️ {origin.label} → {destination.label}\n"
            f"{distance:.0f} км · {duration:.1f} ч · вылет +{lead} ч от расчёта GFS\n"
            "Дата и время UTC — после выбора доступного расчёта.\n"
            f"{speed} км/ч · сетка {grid} км ({len(specs)} точек) · {mode}{warning}"
        )

    route.route_command = route_command
    route.route_settings_text = route_settings_text
    route._CONCISE_COPY_PATCHED = True


def install(namespace: dict[str, Any]) -> None:
    """Patch core handlers after telegram_bot_core is embedded."""

    if namespace.get("_CONCISE_UX_INSTALLED"):
        return
    _patch_route_messages()

    original_aero_command = namespace["aero_command"]
    original_skewt_command = namespace["skewt_command"]
    original_windgram_command = namespace["windgram_command"]
    original_cloudgram_command = namespace["cloudgram_command"]
    original_map_command = namespace["map_command"]
    original_product_callback = namespace["product_wizard_callback"]

    def location_keyboard_for_user(user_id: int):
        return point_keyboard(namespace["get_recent_locations"](user_id))

    async def show_home(message, prefix: str | None = None) -> None:
        await _remove_reply_keyboard(message)
        text = f"{prefix}\n\n{home_text()}" if prefix else home_text()
        await message.reply_text(text, reply_markup=home_keyboard())

    async def show_profile_leads(message, context, point, run=None) -> None:
        namespace["_set_pending_point"](context, point, run)
        await _remove_reply_keyboard(message)
        await namespace["_show_profile_leads"](message, context, point)

    async def resolve_wizard_point(message, context, raw: str) -> bool:
        state = namespace["_wizard_state"](context)
        if not state or state.get("step") not in {"await_point", "choose_place"}:
            return False
        state = dict(state)
        state["step"] = "await_point"
        user_id = namespace["_user_id_from_message"](message)
        recent = namespace["match_recent_location_button"](user_id, raw)
        if recent is not None:
            namespace["remember_location"](user_id, recent)
            await show_wizard_params(message, context, namespace["wizard_set_point"](state, namespace["_pack_point"](recent)))
            return True
        if raw.startswith(RECENT_LOCATION_PREFIX):
            await message.reply_text("Последняя точка недоступна. Укажите её заново.", reply_markup=location_keyboard_for_user(user_id))
            return True
        try:
            async with namespace["GEOCODE_SEMAPHORE"]:
                candidates = await asyncio.to_thread(namespace["search_location_candidates"], raw, 5)
        except (namespace["GeocodeError"], ValueError, namespace["GfsProfileError"]) as exc:
            await message.reply_text(f"Не удалось найти точку: {exc}", reply_markup=location_keyboard_for_user(user_id))
            return True
        if not candidates:
            await message.reply_text("Точка не найдена. Уточните город или координаты.", reply_markup=location_keyboard_for_user(user_id))
            return True
        if len(candidates) > 1:
            state["candidates"] = [namespace["_pack_point"](point) for point in candidates[:5]]
            state["step"] = "choose_place"
            context.user_data[PRODUCT_WIZARD_KEY] = state
            await _remove_reply_keyboard(message)
            await message.reply_text("Выберите точку:", reply_markup=namespace["wizard_place_keyboard"]([point.label for point in candidates[:5]]))
            return True
        point = candidates[0]
        namespace["remember_location"](user_id, point)
        await show_wizard_params(message, context, namespace["wizard_set_point"](state, namespace["_pack_point"](point)))
        return True

    async def resolve_profile_request(message, context, raw: str) -> None:
        user_id = namespace["_user_id_from_message"](message)
        try:
            parsed = namespace["parse_request"](raw)
            async with namespace["GEOCODE_SEMAPHORE"]:
                candidates = await asyncio.to_thread(namespace["search_location_candidates"], parsed.location_query, 3)
        except (namespace["GeocodeError"], ValueError, namespace["GfsProfileError"]) as exc:
            await message.reply_text(f"Не удалось найти точку: {exc}", reply_markup=location_keyboard_for_user(user_id))
            return
        if not candidates:
            await message.reply_text("Точка не найдена. Уточните город или координаты.", reply_markup=location_keyboard_for_user(user_id))
            return
        if len(candidates) > 1:
            context.user_data["pending_candidates"] = {
                "candidates": [namespace["_pack_point"](point) for point in candidates[:3]],
                "lead_hour": parsed.lead_hour,
                "run": namespace["_pack_run"](parsed.run),
                "lead_from_user": parsed.lead_from_user,
            }
            await _remove_reply_keyboard(message)
            await message.reply_text("Выберите точку:", reply_markup=namespace["place_keyboard"]([point.label for point in candidates[:3]]))
            return
        point = candidates[0]
        namespace["remember_location"](user_id, point)
        if parsed.lead_from_user:
            await _remove_reply_keyboard(message)
            await namespace["_tracked_run_profile"](message, point, parsed.lead_hour, parsed.run, request_text=f"/profile {raw}")
            return
        await show_profile_leads(message, context, point, parsed.run)

    async def start(update, context) -> None:
        message = update.effective_message
        if not message:
            return
        namespace["_clear_pending"](context)
        context.user_data.pop("route_profile_wizard", None)
        await show_home(message)

    async def help_command(update, context) -> None:
        message = update.effective_message
        if not message:
            return
        await _remove_reply_keyboard(message)
        await message.reply_text(help_text(), parse_mode=ParseMode.HTML, reply_markup=home_keyboard())

    async def cancel_command(update, context) -> None:
        namespace["_clear_pending"](context)
        context.user_data.pop("route_profile_wizard", None)
        message = update.effective_message
        if message:
            await show_home(message, "Выбор сброшен.")

    async def start_product_wizard(message, context, state) -> None:
        namespace["_clear_pending"](context)
        context.user_data[PRODUCT_WIZARD_KEY] = state
        await message.reply_text(
            point_prompt_text(state),
            reply_markup=location_keyboard_for_user(namespace["_user_id_from_message"](message)),
        )

    async def show_wizard_params(message, context, state) -> None:
        context.user_data[PRODUCT_WIZARD_KEY] = state
        await _remove_reply_keyboard(message)
        status = await message.reply_text("Проверяю данные GFS…")
        await namespace["_prepare_wizard_forecast"](state)
        if context.user_data.get(PRODUCT_WIZARD_KEY) is not state:
            return
        await status.edit_text(
            params_text(state),
            parse_mode=ParseMode.HTML,
            reply_markup=namespace["params_keyboard"](state),
        )

    async def profile_command(update, context) -> None:
        message = update.effective_message
        if not message:
            return
        raw = " ".join(context.args or []).strip()
        if raw:
            await resolve_profile_request(message, context, raw)
            return
        namespace["_clear_pending"](context)
        await message.reply_text(
            "📈 Вертикальный профиль\n\nУкажите город, координаты или отправьте геолокацию.",
            reply_markup=location_keyboard_for_user(namespace["_user_id_from_update"](update)),
        )

    def wrap_product_command(original):
        async def wrapped(update, context) -> None:
            raw = " ".join(context.args or []).strip()
            if raw:
                await _remove_reply_keyboard(update.effective_message)
            await original(update, context)

        return wrapped

    async def text_message(update, context) -> None:
        message = update.effective_message
        if not message or not message.text:
            return
        text = message.text.strip()
        if is_cancel_text(text):
            await cancel_command(update, context)
            return
        if text in {"❓ Помощь", "Помощь", "help"}:
            await help_command(update, context)
            return
        if await resolve_wizard_point(message, context, text):
            return
        user_id = namespace["_user_id_from_update"](update)
        recent = namespace["match_recent_location_button"](user_id, text)
        if recent is not None:
            namespace["remember_location"](user_id, recent)
            await show_profile_leads(message, context, recent)
            return
        if text.startswith(RECENT_LOCATION_PREFIX):
            await message.reply_text("Последняя точка недоступна. Укажите её заново.", reply_markup=location_keyboard_for_user(user_id))
            return
        await resolve_profile_request(message, context, text)

    async def location_message(update, context) -> None:
        message = update.effective_message
        if not message or not message.location:
            return
        point = namespace["GeoPoint"](message.location.latitude, message.location.longitude, "Текущая геолокация", "telegram")
        user_id = namespace["_user_id_from_update"](update)
        namespace["remember_location"](user_id, point)
        state = namespace["_wizard_state"](context)
        if state and state.get("step") in {"await_point", "choose_place"}:
            await show_wizard_params(message, context, namespace["wizard_set_point"](state, namespace["_pack_point"](point)))
            return
        await show_profile_leads(message, context, point)

    async def place_callback(update, context) -> None:
        query = update.callback_query
        if not query:
            return
        await query.answer()
        data = query.data or ""
        if data == "cancel":
            context.user_data.pop("pending_candidates", None)
            namespace["_clear_pending"](context)
            await query.edit_message_text(home_text(), reply_markup=home_keyboard())
            return
        pending = context.user_data.get("pending_candidates")
        if not isinstance(pending, dict):
            await query.edit_message_text("Выбор устарел.", reply_markup=home_keyboard())
            return
        index = int(data.split(":", 1)[1])
        candidates = pending.get("candidates", [])
        if index < 0 or index >= len(candidates):
            await query.edit_message_text("Выбор устарел.", reply_markup=home_keyboard())
            return
        point = namespace["_unpack_point"](candidates[index])
        namespace["remember_location"](namespace["_user_id_from_update"](update), point)
        run = namespace["_unpack_run"](pending.get("run"))
        lead = int(pending.get("lead_hour", namespace["DEFAULT_LEAD"]))
        lead_from_user = bool(pending.get("lead_from_user", False))
        context.user_data.pop("pending_candidates", None)
        if not query.message:
            return
        if lead_from_user:
            await query.edit_message_text(f"📍 {point.label}\nЗапускаю профиль +{lead} ч…")
            await namespace["_tracked_run_profile"](query.message, point, lead, run, user=update.effective_user)
            return
        namespace["_set_pending_point"](context, point, run)
        await namespace["_show_profile_leads"](query.message, context, point, query=query)

    async def product_wizard_callback(update, context) -> None:
        query = update.callback_query
        data = (query.data or "") if query else ""
        if query and data == "wiz:cancel":
            await query.answer()
            context.user_data.pop(PRODUCT_WIZARD_KEY, None)
            await query.edit_message_text(home_text(), reply_markup=home_keyboard())
            raise ApplicationHandlerStop
        if query and data == "wiz:point":
            await query.answer()
            state = namespace["_wizard_state"](context)
            if not state:
                await query.edit_message_text(home_text(), reply_markup=home_keyboard())
                return
            state = dict(state)
            state["step"] = "await_point"
            state.pop("point", None)
            state.pop("candidates", None)
            context.user_data[PRODUCT_WIZARD_KEY] = state
            await query.edit_message_text("Выберите другую точку.")
            if query.message:
                await query.message.reply_text(
                    point_prompt_text(state),
                    reply_markup=location_keyboard_for_user(namespace["_user_id_from_update"](update)),
                )
            raise ApplicationHandlerStop
        await original_product_callback(update, context)

    namespace.update(
        {
            "_CONCISE_UX_INSTALLED": True,
            "_location_keyboard_for_user": location_keyboard_for_user,
            "point_prompt_text": point_prompt_text,
            "params_text": params_text,
            "_profile_repeat_message": lambda point, lead, run: f"📋 <code>{html.escape(namespace['_profile_command'](point, lead, run))}</code>",
            "_resolve_wizard_point": resolve_wizard_point,
            "resolve_profile_request": resolve_profile_request,
            "start": start,
            "help_command": help_command,
            "cancel_command": cancel_command,
            "_start_product_wizard": start_product_wizard,
            "_show_wizard_params": show_wizard_params,
            "profile_command": profile_command,
            "aero_command": wrap_product_command(original_aero_command),
            "skewt_command": wrap_product_command(original_skewt_command),
            "windgram_command": wrap_product_command(original_windgram_command),
            "cloudgram_command": wrap_product_command(original_cloudgram_command),
            "map_command": wrap_product_command(original_map_command),
            "text_message": text_message,
            "location_message": location_message,
            "place_callback": place_callback,
            "product_wizard_callback": product_wizard_callback,
        }
    )


def register(application, namespace: dict[str, Any]) -> None:
    async def home_callback(update, context) -> None:
        query = update.callback_query
        if not query:
            return
        await query.answer()
        action = (query.data or "").split(":", 1)[-1]
        try:
            await query.edit_message_reply_markup(reply_markup=None)
        except Exception:
            pass
        if action == "help":
            await namespace["help_command"](update, context)
            return

        handlers = {
            "profile": namespace["profile_command"],
            "aero": namespace["aero_command"],
            "windgram": namespace["windgram_command"],
            "cloudgram": namespace["cloudgram_command"],
            "map": namespace["map_command"],
        }
        if action == "route":
            import telegram_route

            handler = telegram_route.route_command
        else:
            handler = handlers.get(action)
        if handler is None:
            return

        old_args = getattr(context, "args", None)
        context.args = []
        try:
            await handler(update, context)
        finally:
            context.args = old_args

    application.add_handler(CallbackQueryHandler(home_callback, pattern=r"^home:"), group=-2)
