"""Translate legacy Telegram navigation into the common approach flow."""
from __future__ import annotations

from dataclasses import replace

from telegram.ext import ApplicationHandlerStop, CallbackQueryHandler, CommandHandler, MessageHandler, filters

from messenger.approach import OPEN
from messenger.icing_labels import point_reply_action
from messenger.router import MessengerRouter
from messenger.runtime_resources import get_runtime_resources
from telegram_icing import TelegramIcingGateway, _normalized

_ROUTER = None


def set_router(router):
    global _ROUTER
    _ROUTER = router


def _active(event):
    if _ROUTER is None:
        return False
    state = _ROUTER.sessions.get(event.platform, event.user_id, event.chat_id)
    return state is not None and state.product == "approach"


async def _leave(update, context):
    """Release the temporary native keyboard before a different wizard opens."""
    if _ROUTER is None:
        return
    event = _normalized(update)
    if event is None or not _active(event):
        return
    if event.command in {"approach", "approach_settings", "status", "cancel"}:
        return
    if event.callback_payload in {"home:approach", OPEN} or (event.callback_payload or "").startswith("v1|approach|"):
        return
    _ROUTER.sessions.clear(event.platform, event.user_id, event.chat_id)
    await TelegramIcingGateway(context.bot, context.user_data).remove_location_keyboard(event.chat_id)


async def approach_update(update, context):
    event = _normalized(update)
    if event is None:
        return
    if event.command in {"status", "cancel"}:
        if not _active(event) and not (_ROUTER is not None and _ROUTER.approaches.active(event)):
            return
    if event.event_type in {"TEXT", "LOCATION"} and not _active(event):
        return

    if _ROUTER is None:
        set_router(get_runtime_resources().configure_router(MessengerRouter.default()))
    gateway = TelegramIcingGateway(context.bot, context.user_data)
    if event.callback_payload == "home:approach":
        event = replace(event, callback_payload=OPEN)
    if event.command == "approach" or event.callback_payload == OPEN:
        import telegram_bot
        telegram_bot._clear_pending(context)
    if event.event_type == "TEXT":
        action = point_reply_action(event.text)
        if action in {"home", "back"}:
            import telegram_bot
            _ROUTER.sessions.clear(event.platform, event.user_id, event.chat_id)
            await gateway.remove_location_keyboard(event.chat_id)
            await telegram_bot.start(update, context)
            raise ApplicationHandlerStop
        if action == "cancel":
            event = replace(event, event_type="COMMAND", command="cancel", text="/cancel")

    await _ROUTER.handle(event, gateway)
    if not _active(event):
        await gateway.remove_location_keyboard(event.chat_id)
    raise ApplicationHandlerStop


def register(application):
    application.add_handler(MessageHandler(filters.COMMAND, _leave), group=-34)
    application.add_handler(CallbackQueryHandler(_leave), group=-34)
    application.add_handler(CommandHandler(["approach", "approach_settings", "status", "cancel"], approach_update),
                            group=-28)
    application.add_handler(CallbackQueryHandler(
        approach_update, pattern=r"^(home:approach$|v1\|product\|open\|approach$|v1\|approach\|)"), group=-28)
    application.add_handler(MessageHandler((filters.TEXT & ~filters.COMMAND) | filters.LOCATION, approach_update),
                            group=-28)
    previous = application.post_shutdown

    async def shutdown(app):
        if _ROUTER is not None:
            await _ROUTER.approaches.shutdown()
        if previous:
            await previous(app)

    application.post_shutdown = shutdown
