from __future__ import annotations

from feature_flags import weathernext3_enabled

"""Production single-process Telegram + MAX + VK + web/API runtime."""

import logging
import os
import re
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from telegram import Update

import app as legacy_web_module
from messenger.schedule_router import ScheduleMessengerRouter
from messenger.scheduler import MessengerScheduler, ScheduleExecutor
from messenger.platform_config import PlatformStatus, platform_statuses
from messenger.runtime_resources import RuntimeResources, get_runtime_resources
from messenger.approach_mini import MiniApp
from messenger.mini_launch import launch_config
from messenger.webhooks import MessengerWebhookService

LOG = logging.getLogger(__name__)
# Read once at process startup. An install-state file can outlive the running code.
_revision = os.getenv("GFS_RUNTIME_REVISION", "")
SOURCE_REV = _revision if re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", _revision) else None
RESOURCES = get_runtime_resources()
if weathernext3_enabled():
    from messenger.weathernext3_router import WeatherNext3MessengerRouter
    ROUTER = RESOURCES.configure_router(WeatherNext3MessengerRouter.default())
else:
    ROUTER = RESOURCES.configure_router(ScheduleMessengerRouter.default())
MINI = MiniApp(ROUTER)
SERVICE = MessengerWebhookService.from_env(router=ROUTER)
SCHEDULER = MessengerScheduler(
    store=ROUTER.schedule_store,
    executor=ScheduleExecutor(RESOURCES),
    gateways=lambda: {"max": SERVICE.max_gateway, "vk": SERVICE.vk_gateway, "telegram": _wn3_telegram_gateway()},
)
ROUTER.schedule_executor = SCHEDULER.executor


def _wn3_telegram_gateway():
    if not weathernext3_enabled():
        return None  # Legacy Telegram GFS schedules have their own existing executor.
    from telegram_weathernext3 import gateway_for_application
    return gateway_for_application(getattr(app.state, "telegram_application", None))


def configure_process_resources(resources: RuntimeResources = RESOURCES) -> None:
    import telegram_bot
    import telegram_meteogram
    telegram_bot.GFS_SEMAPHORE = resources.gfs_semaphore
    telegram_bot.GEOCODE_SEMAPHORE = resources.geocode_semaphore
    telegram_bot.MAX_CONCURRENT_GFS = resources.gfs_limit
    telegram_bot.MAX_CONCURRENT_GEOCODE = resources.geocode_limit
    telegram_meteogram.METEOGRAM_SEMAPHORE = resources.meteogram_semaphore
    telegram_meteogram.MAX_CONCURRENT_METEOGRAM = resources.meteogram_limit
    import telegram_icing
    telegram_icing.set_router(ROUTER)
    import telegram_route_map
    telegram_route_map.set_router(ROUTER)
    import telegram_approach
    telegram_approach.set_router(ROUTER)
    if weathernext3_enabled():
        import telegram_weathernext3
        telegram_weathernext3.WN3_SEMAPHORE = resources.weathernext3_semaphore
        telegram_weathernext3.WN3_MAX_CONCURRENT = resources.weathernext3_limit
        telegram_weathernext3.set_router(ROUTER)
    telegram_meteogram.search_location_candidates = resources.wrap_blocking_geocode(telegram_meteogram.search_location_candidates)
    legacy_web_module.build_profile = resources.wrap_blocking_gfs(legacy_web_module.build_profile)


configure_process_resources()
legacy_web_app = legacy_web_module.app


def _status_dict(status: PlatformStatus) -> dict[str, object]: return status.as_dict()
def _runtime_degraded(name: str, reason: str) -> dict[str, object]: return {"requested": True, "ready": False, "state": "degraded", "reason": reason}


async def _cleanup_partial_telegram(application: Any | None) -> None:
    if application is None: return
    updater = getattr(application, "updater", None)
    try:
        if updater is not None and bool(getattr(updater, "running", False)): await updater.stop()
    except Exception: LOG.exception("Telegram updater cleanup failed")
    try:
        if bool(getattr(application, "running", False)): await application.stop()
    except Exception: LOG.exception("Telegram application cleanup failed")
    try: await application.shutdown()
    except Exception: LOG.exception("Telegram shutdown after failed startup failed")


async def _start_telegram(app: FastAPI, config: PlatformStatus) -> Any | None:
    if not config.ready: return None
    import telegram_bot
    application = None
    try:
        application = telegram_bot.build_application()
        await application.initialize()
        if application.post_init: await application.post_init(application)
        if application.updater is None: raise RuntimeError("Telegram updater is unavailable")
        await application.updater.start_polling(allowed_updates=Update.ALL_TYPES)
        await application.start()
        app.state.platform_runtime["telegram"] = {"requested": True, "ready": True, "state": "ready", "reason": ""}
        return application
    except Exception as exc:
        LOG.exception("Telegram startup failed; MAX/VK/web continue")
        app.state.platform_runtime["telegram"] = _runtime_degraded("telegram", f"startup: {exc}")
        await _cleanup_partial_telegram(application)
        return None


async def _stop_telegram(application: Any | None) -> None:
    if application is None: return
    updater = getattr(application, "updater", None)
    if updater is not None and bool(getattr(updater, "running", False)): await updater.stop()
    if bool(getattr(application, "running", False)):
        await application.stop()
        if application.post_stop: await application.post_stop(application)
    await application.shutdown()
    if application.post_shutdown: await application.post_shutdown(application)


@asynccontextmanager
async def lifespan(app: FastAPI):
    configs = platform_statuses()
    app.state.runtime_ready = False
    app.state.platform_runtime = {name: _status_dict(status) for name, status in configs.items()}
    app.state.platform_runtime["max"] = _status_dict(SERVICE.platform_status["max"])
    app.state.platform_runtime["vk"] = _status_dict(SERVICE.platform_status["vk"])
    telegram_application = await _start_telegram(app, configs["telegram"])
    app.state.telegram_application = telegram_application
    SCHEDULER.start()
    app.state.runtime_ready = True
    try: yield
    finally:
        app.state.runtime_ready = False
        await SCHEDULER.shutdown()
        await SERVICE.tasks.shutdown()
        await ROUTER.shutdown_icing()
        await ROUTER.shutdown_route_maps()
        await MINI.shutdown()
        await ROUTER.approaches.shutdown()
        if weathernext3_enabled():
            await ROUTER.shutdown_wn3()
        try: await _stop_telegram(telegram_application)
        except Exception: LOG.exception("Telegram shutdown failed; runtime shutdown continues")


app = FastAPI(title="GFS Profile Messenger Runtime", lifespan=lifespan)


def _current_platform_runtime() -> dict[str, dict[str, object]]:
    value = getattr(app.state, "platform_runtime", None)
    if isinstance(value, dict): return value
    return {name: status.as_dict() for name, status in platform_statuses().items()}


@app.get("/health")
async def health() -> dict[str, object]:
    states = _current_platform_runtime()
    requested_degraded = any(bool(item.get("requested")) and item.get("state") != "ready" for item in states.values())
    result = {
        "status": "degraded" if requested_degraded else "ok",
        "runtime": "multi-messenger",
        "platforms": {name: item.get("state") == "ready" for name, item in states.items()},
        "platform_status": states,
        "products": ["profile", "aero", "windgram", "cloudgram", "map", "icing", "meteogram", "route", "approach"],
        "features": ["saved_recipes", "settings", "schedules", "location_history"],
        "scheduler": {"last_error": SCHEDULER.last_error},
        "resources": RESOURCES.snapshot(),
    }
    if weathernext3_enabled():
        from weathernext3_status import status
        result['products'].append('weathernext3')
        result['weathernext3'] = status()
    return result


@app.get("/ready")
async def ready():
    if not bool(getattr(app.state, "runtime_ready", False)):
        return JSONResponse(status_code=503, content={"status": "starting", "runtime": "multi-messenger"})
    payload = await health()
    payload["source_rev"] = SOURCE_REV
    payload["mini_app_launch"] = {
        name: bool(payload["platforms"].get(name) and launch_config(name))
        for name in ("telegram", "max")
    }
    return payload


if weathernext3_enabled():
    from messenger.weathernext3_api import router as wn3_api_router
    app.include_router(wn3_api_router)
app.include_router(MINI.api)
app.include_router(SERVICE.api_router())
app.mount("/", legacy_web_app)
