"""One location history per messenger identity for chat and the Mini App."""
from __future__ import annotations

import asyncio
import logging
import os
import sqlite3
from typing import Any

import telegram_user_state
from geocode import GeoPoint
from user_location_session import RECENT_LOCATION_PREFIX, match_recent_location_button, recent_location_button_labels

from .callback_codec import encode_callback
from .contracts import NormalizedEvent, UiButton
from .user_locations import MessengerLocationStore

_LOG = logging.getLogger(__name__)
_STORAGE_ERRORS = (OSError, sqlite3.Error, ValueError, TypeError, OverflowError, KeyError)
# Telegram keyboards containing a request_location button can only send text.
_REPLY_PRODUCTS = {"approach", "icing", "rmq", "route_map", "wn3"}


def _valid_id(value: Any) -> bool:
    raw = str(value)
    return raw.isascii() and raw.isdecimal() and len(raw) <= 19 and 0 < int(raw) < 2**63


def _owner(platform: str, user_id: str | int) -> bool:
    if platform == "telegram":
        return _valid_id(user_id)
    return platform in {"max", "vk"} and user_id is not None and bool(str(user_id).strip())


def private_chat(event: NormalizedEvent) -> bool:
    """Never expose personal points in a group keyboard or a forwarded callback."""
    if not _owner(event.platform, event.user_id):
        return False
    chat = str(event.chat_id)
    if not event.chat_id or chat.startswith(("-", "chat:")):
        return False
    if event.metadata.get("chat_type") in {"group", "supergroup", "channel", "chat"}:
        return False
    if event.platform == "vk":
        return _valid_id(chat) and int(chat) < 2_000_000_000
    if event.platform == "max" and chat.startswith("user:"):
        return chat == f"user:{event.user_id}"
    return True


def _store(router: Any) -> MessengerLocationStore:
    store = getattr(router, "locations", None)
    if isinstance(store, MessengerLocationStore):
        return store
    path = getattr(getattr(router, "recipes", None), "path", None)
    return MessengerLocationStore(path or os.getenv("MESSENGER_PREFERENCES_DB"))


def recent_points(router: Any, platform: str, user_id: str | int, limit: int = 4) -> list[dict]:
    if not _owner(platform, user_id) or limit <= 0:
        return []
    try:
        if platform == "telegram":
            points = telegram_user_state.get_recent_locations(int(user_id), limit=limit)
        else:
            points = _store(router).recent(platform, user_id, limit=limit)
        return [
            dict(id=str(p.location_id), lat=p.lat, lon=p.lon, label=p.label, source=p.source)
            for p in points
        ]
    except _STORAGE_ERRORS as exc:
        _LOG.warning("Cannot list %s locations (%s)", platform, type(exc).__name__)
        return []


def remember_point(router: Any, platform: str, user_id: str | int, point: Any, *,
                   activate: bool = True, count: bool = True) -> bool:
    """Save the confirmed choice, even if GFS or product generation later fails."""
    if not _owner(platform, user_id) or point is None:
        return False
    try:
        if platform == "telegram":
            return telegram_user_state.remember_location(int(user_id), point, activate=activate) is not None
        store = _store(router)
        save = store.remember if count else store.ensure
        save(platform, user_id, point, activate=activate)
        return True
    except _STORAGE_ERRORS as exc:
        _LOG.warning("Cannot save %s location (%s)", platform, type(exc).__name__)
        return False


def point_by_id(router: Any, platform: str, user_id: str | int, location_id: Any) -> GeoPoint | None:
    if not _owner(platform, user_id) or not _valid_id(location_id):
        return None
    try:
        if platform == "telegram":
            item = telegram_user_state.get_location(int(user_id), int(location_id))
        else:
            item = _store(router).get(platform, user_id, int(location_id))
        if item is not None:
            return GeoPoint(item.lat, item.lon, item.label, item.source)
    except _STORAGE_ERRORS as exc:
        _LOG.warning("Cannot get %s location (%s)", platform, type(exc).__name__)
    return None


async def recent_rows(router: Any, event: NormalizedEvent, product: str, limit: int = 4, *,
                      exclude: GeoPoint | None = None) -> list[list[UiButton]]:
    if not private_chat(event):
        return []
    points = await asyncio.to_thread(recent_points, router, event.platform, event.user_id, limit)
    reply = event.platform == "telegram" and product in _REPLY_PRODUCTS
    labels = recent_location_button_labels([
        GeoPoint(p["lat"], p["lon"], p["label"], p["source"]) for p in points
    ])
    buttons = [
        UiButton(label, "text") if reply else UiButton(label, "callback", encode_callback(product, "recent", p["id"]))
        for label, p in zip(labels, points)
        if exclude is None or (p["lat"], p["lon"]) != (exclude.lat, exclude.lon)
    ]
    # Keep long place names readable. VK's inline keyboard has a tighter row budget.
    rows: list[list[UiButton]] = []
    for button in buttons:
        if (rows and len(rows[-1]) == 1 and
                (event.platform == "vk" or max(len(rows[-1][0].text), len(button.text)) <= 15)):
            rows[-1].append(button)
        else:
            rows.append([button])
    return rows


async def recent_reply(router: Any, event: NormalizedEvent, text: str) -> GeoPoint | None:
    """Resolve Telegram reply text against this owner's current history only."""
    if event.platform != "telegram" or not private_chat(event) or not text.strip().startswith(RECENT_LOCATION_PREFIX):
        return None
    try:
        return await asyncio.to_thread(match_recent_location_button, int(event.user_id), text)
    except _STORAGE_ERRORS as exc:
        _LOG.warning("Cannot resolve Telegram location (%s)", type(exc).__name__)
        return None
