"""Validated request and data contract for maps along a great-circle route."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
import math

import numpy as np

from geocode import GeoPoint
from gfs_core import GfsProfileError, GfsRun, validate_lead, canonical_leads
from icing_config import ICING_LEVELS_HPA

LAYERS = {"clouds": "Облачность", "precip": "Осадки", "icing": "Обледенение",
          "thunder": "Условия грозы", "wind": "Сильный ветер"}
DEFAULT_ROUTE_MAP_PARAMS = {"layer": "hazards", "from": 24, "to": 48, "step": 3,
    "corridor": 50, "context": 500, "level": 850, "wind": 15.0, "wind_field": "wind", "mode": "animation"}
# Index zero preserves the meaning of earlier callback flags with no context bits.
ROUTE_MAP_CONTEXT_KM = (500, 250, 750, 1000)
ROUTE_MAP_MAX_FRAMES = 18
ROUTE_MAP_MAX_GRID_POINTS = 20000
METHOD_VERSION = "route_weather_v2_regional_context"


def _integer(value, low, high, name):
    try:
        result = int(value)
        if isinstance(value, bool) or float(value) != result or not low <= result <= high:
            raise ValueError
        return result
    except (ValueError, TypeError, OverflowError) as exc:
        raise GfsProfileError(f"{name} — целое число от {low} до {high}") from exc


def normalize_route_map_params(value: dict[str, Any] | None = None) -> dict[str, Any]:
    params = dict(DEFAULT_ROUTE_MAP_PARAMS)
    if value:
        extra = set(value) - set(params)
        if extra:
            raise GfsProfileError("Неизвестные параметры карты маршрута — " + ", ".join(sorted(extra)))
        params.update(value)
    for key in ("layer", "mode", "wind_field"):
        params[key] = str(params[key]).lower()
    if params["layer"] not in (*LAYERS, "all", "hazards"):
        raise GfsProfileError("Выберите слой облачности, осадков, обледенения, гроз или ветра")
    if params["mode"] not in ("single", "animation"):
        raise GfsProfileError("Выберите одну карту или анимацию")
    if params["wind_field"] not in ("wind", "gust"):
        raise GfsProfileError("Для ветра выберите скорость на 10 м или порывы у земли")
    for key, low, high, name in (("from", 0, 384, "Начальный срок"), ("to", 0, 384, "Конечный срок"),
        ("step", 1, 24, "Шаг времени, ч"), ("corridor", 10, 200, "Ширина коридора в каждую сторону, км"),
        ("context", 250, 1000, "Охват карты вокруг маршрута, км"),
        ("level", 300, 1000, "Уровень обледенения, гПа")):
        params[key] = _integer(params[key], low, high, name)
    if params["context"] not in ROUTE_MAP_CONTEXT_KM:
        raise GfsProfileError("Охват карты — 250, 500, 750 или 1000 км вокруг маршрута")
    if params["level"] not in ICING_LEVELS_HPA:
        raise GfsProfileError("Выберите один из изобарических уровней GFS 1000–300 гПа")
    try:
        wind = float(params["wind"])
        if isinstance(params["wind"], bool) or not math.isfinite(wind) or not 1 <= wind <= 100:
            raise ValueError
        if abs(wind * 10 - round(wind * 10)) > 1e-6:
            raise ValueError
        params["wind"] = wind
    except (ValueError, TypeError, OverflowError) as exc:
        raise GfsProfileError("Порог ветра — от 1 до 100 м/с, с точностью до 0,1 м/с") from exc
    if params["mode"] == "single":
        params["to"] = params["from"]
    route_map_leads(params)
    return params


def route_map_leads(params: dict[str, Any]) -> list[int]:
    start, end, step = int(params["from"]), int(params["to"]), int(params["step"])
    if end < start or step <= 0:
        raise GfsProfileError("Конечный срок должен быть не раньше начального, шаг положительным")
    validate_lead(start)
    validate_lead(end)
    canonical = canonical_leads()
    leads = [start]
    while leads[-1] < end:
        candidates = [lead for lead in canonical if leads[-1] < lead <= min(end, leads[-1]+step)]
        if not candidates:
            raise GfsProfileError("После +120 ч GFS выдаёт сроки через 3 ч. Увеличьте шаг карты")
        leads.append(max(candidates))
    if len(leads) > ROUTE_MAP_MAX_FRAMES:
        raise GfsProfileError(f"Анимация содержит больше {ROUTE_MAP_MAX_FRAMES} сроков. Увеличьте шаг или сократите период")
    for lead in leads:
        validate_lead(lead)
    return leads


def initial_route_map_params(lead: int) -> dict[str, Any]:
    """Open a valid map window from any canonical legacy route lead."""
    validate_lead(lead)
    end = max(value for value in canonical_leads() if value <= min(384, lead+24))
    return normalize_route_map_params({"from": lead, "to": end})


@dataclass
class RouteWeatherFrame:
    run: GfsRun
    lead_hour: int
    valid_time_utc: datetime
    lat: np.ndarray
    lon: np.ndarray
    fields: dict[str, np.ndarray]
    corridor_mask: np.ndarray
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class RouteWeatherData:
    run: GfsRun
    request: dict[str, Any]
    origin: GeoPoint
    destination: GeoPoint
    distance_km: float
    route_lat: np.ndarray
    route_lon: np.ndarray
    bbox: tuple[float, float, float, float]
    frames: list[RouteWeatherFrame]
