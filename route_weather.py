"""Route geometry, consistent forecast times and shared GFS map calculations."""
from __future__ import annotations

import math
from datetime import timedelta
from typing import Callable

import numpy as np

from gfs_core import GfsProfileError, GfsRun, forecast_file_exists, latest_available_run_for_lead
from icing_io import check_cancel
from route_profile import great_circle_point, haversine_km
from route_weather_config import (RouteWeatherData, RouteWeatherFrame, normalize_route_map_params,
                                  route_map_leads, ROUTE_MAP_MAX_GRID_POINTS, DEFAULT_ROUTE_MAP_PARAMS)


def route_geometry(origin, destination, corridor_km, context_km=None):
    for point in (origin, destination):
        try:
            valid = (np.isfinite([point.lat, point.lon]).all() and -80 <= point.lat <= 80
                     and -180 <= point.lon <= 180)
        except (TypeError, ValueError, AttributeError):
            valid = False
        if not valid:
            raise GfsProfileError("Карта маршрута поддерживает координаты между 80° ю.ш. и 80° с.ш.")
    distance = haversine_km(origin.lat, origin.lon, destination.lat, destination.lon)
    if not 5 <= distance <= 3000:
        raise GfsProfileError("Длина маршрута для карты должна быть от 5 до 3000 км")
    fractions = np.linspace(0, 1, max(3, math.ceil(distance / 10) + 1))
    points = np.array([great_circle_point(origin.lat, origin.lon, destination.lat, destination.lon, f)
                       for f in fractions])
    lat, lon = points[:, 0], points[:, 1]
    if np.ptp(lon) > 180:
        raise GfsProfileError("Маршрут пересекает 180° долготы. Для этой версии разделите его на две карты")
    # The weather context is independent of the corridor used for route statistics.
    # Keep complete native cells outside both; never crop surrounding weather to the corridor.
    if context_km is None:
        context_km = DEFAULT_ROUTE_MAP_PARAMS["context"]
    if (not np.isfinite([corridor_km, context_km]).all() or corridor_km <= 0 or context_km <= 0):
        raise GfsProfileError("Коридор и охват карты должны быть положительными расстояниями")
    margin = max(float(corridor_km), float(context_km)) + 35
    dlat = margin / 110.574
    if np.max(np.abs(lat))+dlat >= 85:
        raise GfsProfileError("Обзор проходит слишком близко к полюсу. Уменьшите охват карты или разделите маршрут")
    dlon = margin / (111.320 * np.cos(np.deg2rad(np.max(np.abs(lat)) + dlat)))
    bbox = (math.floor((lon.min()-dlon)*4)/4, math.ceil((lon.max()+dlon)*4)/4,
            math.floor((lat.min()-dlat)*4)/4, math.ceil((lat.max()+dlat)*4)/4)
    w, e, s, n = bbox
    if not (-180 <= w < e <= 180 and -85 <= s < n <= 85):
        raise GfsProfileError("Обзор выходит за границы поддерживаемой области. Уменьшите охват карты")
    if (round((e-w)*4)+1)*(round((n-s)*4)+1) > ROUTE_MAP_MAX_GRID_POINTS:
        raise GfsProfileError("Область карты слишком велика. Уменьшите охват карты или разделите маршрут")
    return distance, lat, lon, bbox


def corridor_mask(lat, lon, origin, destination, width_km):
    """Exact angular distance to the minor great-circle segment, including ends."""
    def unit(la, lo):
        la, lo = np.deg2rad(la), np.deg2rad(lo)
        return np.stack((np.cos(la)*np.cos(lo), np.cos(la)*np.sin(lo), np.sin(la)), axis=-1)
    a, b = unit(origin.lat, origin.lon), unit(destination.lat, destination.lon)
    q = unit(np.asarray(lat), np.asarray(lon))
    normal = np.cross(a, b)
    normal /= np.linalg.norm(normal)
    dot = np.sum(q*normal, axis=-1)
    projected = q-dot[..., None]*normal
    magnitude = np.linalg.norm(projected, axis=-1)
    projected = np.divide(projected, magnitude[..., None], out=np.zeros_like(projected),
                          where=magnitude[..., None] > 1e-12)
    angle = math.acos(float(np.clip(np.dot(a, b), -1, 1)))
    along = np.arctan2(np.sum(np.cross(a, projected)*normal, axis=-1), np.sum(a*projected, axis=-1))
    end_distance = np.minimum(np.arccos(np.clip(np.sum(q*a, axis=-1), -1, 1)),
                              np.arccos(np.clip(np.sum(q*b, axis=-1), -1, 1)))
    distance = np.where((along >= 0) & (along <= angle) & (magnitude > 1e-12),
                        np.arcsin(np.clip(np.abs(dot), 0, 1)), end_distance)
    return distance*6371 <= width_km


def select_route_run(leads, run=None, *, progress_callback=None, cancel_event=None,
                     run_selector=None, lead_checker=None):
    selector = run_selector or latest_available_run_for_lead
    checker = lead_checker or forecast_file_exists
    reference = None
    for _ in range(12):
        check_cancel(cancel_event)
        candidate = run or selector(max(leads), reference_time=reference)
        if progress_callback:
            progress_callback({"stage": "check", "message": "Проверяю публикацию всех сроков карты",
                               "run_date": candidate.date, "run_cycle": candidate.cycle})
        available = True
        for lead in leads:
            check_cancel(cancel_event)
            if not checker(candidate.date, candidate.cycle, lead):
                available = False
                break
        if available:
            return candidate
        if run is not None:
            raise GfsProfileError(f"В цикле {run.date} {run.cycle} UTC ещё нет срока +{lead} ч")
        reference = candidate.run_datetime_utc - timedelta(seconds=1)
    raise GfsProfileError("Не найден один цикл GFS со всеми выбранными сроками")


def build_route_weather(origin, destination, params=None, run=None, *,
                        progress_callback: Callable | None = None, cancel_event=None,
                        frame_loader=None, run_selector=None, lead_checker=None):
    from route_weather_io import load_route_weather_frame
    request = normalize_route_map_params(params)
    leads = route_map_leads(request)
    distance, route_lat, route_lon, bbox = route_geometry(origin, destination, request["corridor"], request["context"])
    selected = select_route_run(leads, run, progress_callback=progress_callback,
        cancel_event=cancel_event, run_selector=run_selector, lead_checker=lead_checker)
    frames = []
    loader = frame_loader or load_route_weather_frame
    for i, lead in enumerate(leads):
        check_cancel(cancel_event)
        if progress_callback:
            progress_callback({"stage": "download", "message": f"Загружаю данные для срока {i+1}/{len(leads)} · +{lead} ч",
                               "current": i+1, "total": len(leads)})
        frame = loader(selected, lead, bbox, request, progress_callback=progress_callback,
                       cancel_event=cancel_event)
        if frame.run != selected or frame.lead_hour != lead or frame.valid_time_utc != selected.run_datetime_utc+timedelta(hours=lead):
            raise GfsProfileError("В анимации обнаружен другой цикл или срок данных")
        if frames and (not np.array_equal(frame.lat, frames[0].lat) or not np.array_equal(frame.lon, frames[0].lon)):
            raise GfsProfileError("Сетка GFS изменилась между кадрами. Анимация остановлена")
        frame.corridor_mask = corridor_mask(frame.lat, frame.lon, origin, destination, request["corridor"])
        if not frame.corridor_mask.any():
            raise GfsProfileError("В коридор не попало ни одного узла GFS. Увеличьте его ширину")
        frames.append(frame)
    return RouteWeatherData(selected, request, origin, destination, distance, route_lat, route_lon, bbox, frames)
