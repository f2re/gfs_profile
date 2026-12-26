from __future__ import annotations

from feature_flags import weathernext3_enabled

from pathlib import Path

_ENTRYPOINT_MODULE_NAME = __name__
_CORE_PATH = Path(__file__).with_name("telegram_bot_core.py")

try:
    __name__ = "telegram_bot_embedded_core"
    exec(compile(_CORE_PATH.read_text(encoding="utf-8"), str(_CORE_PATH), "exec"), globals(), globals())
finally:
    __name__ = _ENTRYPOINT_MODULE_NAME

import admin_product_policy  # noqa: E402
import aero_single_mode  # noqa: E402
import route_profile_contract  # noqa: F401,E402
import route_profile_vertical_policy  # noqa: F401,E402
import route_profile_rendering  # noqa: F401,E402
import telegram_concise_ux  # noqa: E402
import meteorological_policy  # noqa: E402
import telegram_profile_common  # noqa: E402

telegram_concise_ux.install(globals())
aero_single_mode.install(globals())
admin_product_policy.install(globals())
meteorological_policy.install(globals())
telegram_profile_common.install(globals())

_core_clear_pending = _clear_pending


def _clear_pending(context):
    _core_clear_pending(context)
    context.user_data.pop("meteogram_wizard", None)
    context.user_data.pop("schedule_wizard", None)
    context.user_data.pop("schedule_profile_setup", None)
    context.user_data.pop("schedule_route_setup", None)
    context.user_data.pop("weathernext3_wizard", None)
    context.user_data.pop("icing_wizard", None)
    context.user_data.pop("route_profile_wizard", None)
    context.user_data.pop("route_map_wizard", None)
    context.user_data.pop("personal_profile", None)
    context.user_data.pop("personal_meteogram", None)


_concise_start_product_wizard = _start_product_wizard


async def _start_product_wizard(message, context, state):
    user_id = int(context.user_data.pop("_ux_home_user_id", 0) or 0)
    if user_id <= 0:
        await _concise_start_product_wizard(message, context, state)
        return
    _clear_pending(context)
    context.user_data[PRODUCT_WIZARD_KEY] = state
    await message.reply_text(
        telegram_concise_ux.point_prompt_text(state),
        reply_markup=telegram_concise_ux.point_keyboard(get_recent_locations(user_id)),
    )


from telegram_route import register_route_handlers
from telegram_meteogram import register_meteogram_handlers
from telegram_schedules import register_schedule_handlers
import telegram_schedule_ux  # noqa: E402

telegram_schedule_ux.install(globals())

# Install messenger-neutral runners before personal wrappers. Personal UX then
# decorates the final common runner and keeps existing Telegram preferences.
import telegram_meteogram_common  # noqa: E402
import telegram_route_common  # noqa: E402
telegram_meteogram_common.install()
telegram_route_common.install()

# Fill the remaining native Telegram schedule gap without duplicating route
# meteorology; the adapter delegates execution to the common route runner.
import telegram_schedule_route_compat  # noqa: E402
telegram_schedule_route_compat.install()

import telegram_personal_ux  # noqa: E402
telegram_personal_ux.install(globals())

if weathernext3_enabled():
    import telegram_weathernext3  # noqa: E402
    telegram_weathernext3.install()

import telegram_saved_recipes  # noqa: E402
telegram_saved_recipes.install(globals())

import telegram_saved_recipes_schedule_compat  # noqa: E402
telegram_saved_recipes_schedule_compat.install()

import telegram_personal_wizard_policy  # noqa: E402
telegram_personal_wizard_policy.install()

_core_build_application = build_application


def build_application():
    application = _core_build_application()

    async def reset_command_navigation(update, context):
        text = getattr(update.effective_message, "text", "") or ""
        command = text.split()[0].split("@", 1)[0].lower() if text else ""
        if command in {"/start", "/help", "/profile", "/aero", "/skewt", "/windgram",
                       "/cloudgram", "/clouds", "/meteogram", "/map", "/route",
                       "/schedule", "/settings"}:
            _clear_pending(context)

    application.add_handler(MessageHandler(filters.COMMAND, reset_command_navigation), group=-29)

    async def capture_home_user(update, context):
        _clear_pending(context)
        await telegram_concise_ux._remove_reply_keyboard(update.effective_message)
        if update.effective_user:
            context.user_data["_ux_home_user_id"] = int(update.effective_user.id)

    application.add_handler(
        CallbackQueryHandler(capture_home_user, pattern=r"^home:"),
        group=-11,
    )
    telegram_saved_recipes.register(application, globals())
    telegram_personal_ux.register(application, globals())
    telegram_concise_ux.register(application, globals())
    import telegram_icing
    telegram_icing.register(application)
    import telegram_route_map
    telegram_route_map.register(application)
    import telegram_approach
    telegram_approach.register(application)
    if weathernext3_enabled():
        telegram_weathernext3.register(application)
    else:
        from telegram_feature_guard import register
        register(application)
    register_meteogram_handlers(application)
    telegram_schedule_ux.register_input_guards(application, globals())
    register_schedule_handlers(application, globals())
    telegram_schedule_route_compat.register(application)
    register_route_handlers(application, gfs_semaphore=GFS_SEMAPHORE, geocode_semaphore=GEOCODE_SEMAPHORE)
    aero_single_mode.configure_application(application)
    from telegram_commands import install_command_registration
    install_command_registration(application)
    return application


def main() -> None:
    build_application().run_polling(allowed_updates=Update.ALL_TYPES)


if _ENTRYPOINT_MODULE_NAME == "__main__":
    main()
