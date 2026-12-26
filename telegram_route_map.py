"""Thin Telegram entry point for the shared route weather map use case."""
from __future__ import annotations

from dataclasses import replace

from telegram.ext import ApplicationHandlerStop, CallbackQueryHandler, CommandHandler, MessageHandler, filters
from gfs_core import GfsProfileError

from messenger.icing_labels import point_reply_action
from messenger.menu_catalog import is_cancel_text
from messenger.runtime_resources import get_runtime_resources
from telegram_icing import TelegramIcingGateway, _normalized

SESSION_KEY = "route_map_wizard"
_ROUTER = None
_INPUT_STEPS = {"await_route", "await_destination", "choose_point"}


def set_router(router):
    global _ROUTER
    _ROUTER = router


def get_router():
    global _ROUTER
    if _ROUTER is None:
        from messenger.route_map_router import RouteMapMessengerRouter
        _ROUTER = get_runtime_resources().configure_router(RouteMapMessengerRouter.default())
    return _ROUTER


def _state(router, event):
    state = router.sessions.get(event.platform, event.user_id, event.chat_id) if router else None
    return state if state is not None and state.product == "route_map" else None


def _has_job(router, event):
    return router is not None and router._route_map_key(event) in router.route_map_jobs


async def route_map_update(update, context):
    event = _normalized(update)
    if event is None:
        return
    router = _ROUTER
    state = _state(router, event)
    if event.event_type == "TEXT":
        cancel = is_cancel_text(event.text) or point_reply_action(event.text) in {"cancel", "back"}
        if state is None and not (cancel and _has_job(router, event)):
            return
        if cancel:
            event = replace(event, event_type="COMMAND", command="cancel", text="/cancel")
        elif point_reply_action(event.text) == "home":
            import telegram_bot
            router.sessions.clear(event.platform, event.user_id, event.chat_id)
            context.user_data.pop(SESSION_KEY, None)
            await TelegramIcingGateway(context.bot, context.user_data).remove_location_keyboard(event.chat_id)
            await telegram_bot.start(update, context)
            raise ApplicationHandlerStop
    elif event.event_type == "LOCATION":
        if state is None or state.step not in _INPUT_STEPS:
            return

    native_route = None
    if event.callback_payload == "route:weather":
        # Read the existing endpoint selection before clearing native wizards.
        from telegram_route import ROUTE_SESSION_KEY
        native_route = context.user_data.get(ROUTE_SESSION_KEY)
    if event.command == "route_map" or event.callback_payload == "route:weather":
        import telegram_bot
        telegram_bot._clear_pending(context)

    router = router or get_router()
    gateway = TelegramIcingGateway(context.bot, context.user_data)
    if event.callback_payload == "route:weather":
        await gateway.answer_callback(event)
        try:
            from telegram_route import _unpack_point
            if not isinstance(native_route, dict) or native_route.get("step") != "settings":
                raise ValueError("Маршрут не выбран. Откройте /route_map.")
            origin = _unpack_point(native_route["origin"])
            destination = _unpack_point(native_route["destination"])
            lead = int(native_route.get("lead", 24))
            from route_weather_config import initial_route_map_params
            await router._route_map_card(event, gateway, origin, destination,
                                         initial_route_map_params(lead))
        except (ValueError, TypeError, KeyError, GfsProfileError) as exc:
            await gateway.send_text(event.chat_id, str(exc))
    else:
        await router.handle(event, gateway)

    state = _state(router, event)
    if state is None or state.step not in _INPUT_STEPS:
        await gateway.remove_location_keyboard(event.chat_id)
    if state is not None or _has_job(router, event):
        context.user_data[SESSION_KEY] = True
    else:
        context.user_data.pop(SESSION_KEY, None)
    raise ApplicationHandlerStop


async def _command_guard(update, context):
    event = _normalized(update)
    if event is None:
        return
    router = _ROUTER
    state = _state(router, event)
    if event.location is not None and state is not None and state.step in _INPUT_STEPS:
        return
    if state is None and not _has_job(router, event):
        context.user_data.pop(SESSION_KEY, None)
        return
    if event.command == "route_map":
        return
    gateway = TelegramIcingGateway(context.bot, context.user_data)
    if event.command in {"cancel", "status"}:
        await router.handle(event, gateway)
        if event.command == "cancel":
            context.user_data.pop(SESSION_KEY, None)
            await gateway.remove_location_keyboard(event.chat_id)
        raise ApplicationHandlerStop
    context.user_data.pop(SESSION_KEY, None)
    if state is not None:
        router.sessions.clear(event.platform, event.user_id, event.chat_id)
    await gateway.remove_location_keyboard(event.chat_id)


async def _navigation_guard(update, context):
    payload = getattr(update.callback_query, "data", "") or ""
    if payload == "route:weather" or payload.startswith(("v1|rm|", "v1|rmq|")):
        return
    event = _normalized(update)
    if event is None:
        return
    state = _state(_ROUTER, event)
    if state is not None:
        _ROUTER.sessions.clear(event.platform, event.user_id, event.chat_id)
    if state is not None or context.user_data.pop(SESSION_KEY, None):
        context.user_data.pop(SESSION_KEY, None)
        await TelegramIcingGateway(context.bot, context.user_data).remove_location_keyboard(event.chat_id)


def register(application):
    # Run before the native point, route and icing handlers. Only the matching
    # route-map flow is consumed; unrelated commands keep their existing flow.
    application.add_handler(MessageHandler(filters.COMMAND | filters.LOCATION, _command_guard), group=-33)
    application.add_handler(CallbackQueryHandler(_navigation_guard), group=-33)
    application.add_handler(CommandHandler("route_map", route_map_update), group=-32)
    application.add_handler(CallbackQueryHandler(route_map_update, pattern=r"^(route:weather$|v1\|rm\||v1\|rmq\|)"), group=-32)
    application.add_handler(MessageHandler((filters.TEXT & ~filters.COMMAND) | filters.LOCATION, route_map_update), group=-32)
    previous_shutdown = application.post_shutdown

    async def shutdown(app):
        if _ROUTER is not None:
            await _ROUTER.shutdown_route_maps()
        if previous_shutdown:
            await previous_shutdown(app)

    application.post_shutdown = shutdown
