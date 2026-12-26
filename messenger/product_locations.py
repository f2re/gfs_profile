"""Location selection shared by product prompts and route endpoints."""
from __future__ import annotations

import asyncio
from typing import Any

from geocode import GeoPoint

from .callback_codec import CallbackData
from .contracts import MessengerGateway, NormalizedEvent
from .location_history import point_by_id, private_chat, recent_reply, remember_point
from .state import FlowState


async def save_choice(router: Any, event: NormalizedEvent, point: GeoPoint, *,
                      activate: bool = True, count: bool = False) -> None:
    """Persist before fetching data. Products with recipes count successful runs separately."""
    if private_chat(event):
        await asyncio.to_thread(
            remember_point, router, event.platform, event.user_id, point, activate=activate, count=count,
        )


async def pick_recent(router: Any, event: NormalizedEvent, gateway: MessengerGateway,
                      state: FlowState | None, value: str | None = None, *,
                      step: str = "await_point") -> GeoPoint | None:
    point = None
    if state and state.step == step and private_chat(event):
        if value:
            point = await asyncio.to_thread(point_by_id, router, event.platform, event.user_id, value)
        elif event.platform == "telegram" and not event.callback_payload:
            point = await recent_reply(router, event, (event.text or "").strip())
        if router.sessions.get(event.platform, event.user_id, event.chat_id) is not state or state.step != step:
            return None
    if point is None:
        await gateway.send_text(event.chat_id, "Выбор устарел. Укажите точку заново.")
    return point


async def select_point(router: Any, event: NormalizedEvent, gateway: MessengerGateway,
                       state: FlowState, data: CallbackData) -> GeoPoint | None:
    if data.action == "recent":
        point = await pick_recent(router, event, gateway, state, data.value)
        if point is None:
            return None
    else:
        index = data.value or ""
        if not index.isdecimal() or int(index) >= len(state.candidates):
            await gateway.send_text(event.chat_id, "Вариант точки устарел. Укажите точку заново.")
            return None
        point = state.candidates[int(index)]
    await save_choice(router, event, point)
    return point
