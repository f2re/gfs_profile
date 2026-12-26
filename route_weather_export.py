"""Human-readable route samples with explicit nearest native-grid coordinates."""
from __future__ import annotations

import csv
from pathlib import Path

import numpy as np

HEADERS = (
    "модель", "расчёт_UTC", "срок_ч", "действителен_UTC", "расстояние_от_начала_км",
    "широта_маршрута", "долгота_маршрута", "широта_узла_GFS", "долгота_узла_GFS",
    "до_узла_GFS_км", "облачность_проценты", "осадки_мгновенная_интенсивность_мм_ч",
    "ветер_10м_м_с", "ветер_откуда_градусы", "порывы_у_поверхности_м_с",
    "выбранное_поле_ветра", "порог_ветра_м_с", "порог_ветра_достигнут",
    "уровень_обледенения_гПа", "высота_над_модельной_землёй_приближённо_м",
    "индекс_обледенения_0_100", "земля_на_выбранном_уровне",
    "холодная_вода_при_нулевой_облачности", "условия_грозы", "неполные_входы_для_грозы",
)


def _unit(lat, lon):
    lat, lon = np.deg2rad(lat), np.deg2rad(lon)
    return np.stack((np.cos(lat)*np.cos(lon), np.cos(lat)*np.sin(lon), np.sin(lat)), axis=-1)


def export_route_weather_csv(data, path):
    """Export sampled route positions; rows are forecasts, never a travelling user's ETA.

    A blank numeric cell means no value. The route is sampled along its actual
    great-circle arc. Every sample retains its nearest GFS node, without spatial
    interpolation or implying finer meteorological resolution.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    grid = _unit(data.frames[0].lat, data.frames[0].lon).reshape(-1, 3)
    positions = _unit(data.route_lat, data.route_lon)
    dots = np.clip(positions @ grid.T, -1, 1)
    nearest = np.argmax(dots, axis=1)
    distances = np.linspace(0, data.distance_km, len(positions))
    grid_offsets = np.arccos(dots[np.arange(len(nearest)), nearest])*6371
    wind_key = "gust_ms" if data.request["wind_field"] == "gust" else "wind_speed_ms"
    wind_label = "порывы у поверхности" if wind_key == "gust_ms" else "ветер на 10 м"
    def number(value, decimals=None):
        if not np.isfinite(value):
            return ""
        value = float(value)
        result = round(value, decimals) if decimals is not None else float(f"{value:.10g}")
        # Preserve the zero/positive distinction even in very weak signals.
        return float(f"{value:.10g}") if result == 0 and value != 0 else result
    def flag(value):
        return "нет данных" if not np.isfinite(value) else ("да" if value else "нет")
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(HEADERS)
        for frame in data.frames:
            for i, node in enumerate(nearest):
                def field(key):
                    values = frame.fields.get(key)
                    return np.asarray(values).ravel()[node] if values is not None else np.nan
                def meta(key):
                    values = frame.metadata.get(key)
                    return np.asarray(values).ravel()[node] if values is not None else np.nan
                speed, u, v = field("wind_speed_ms"), field("u10_ms"), field("v10_ms")
                direction = np.degrees(np.arctan2(-u, -v)) % 360 if speed > 0 else np.nan
                wind = field(wind_key)
                exceeds = float(wind >= data.request["wind"]) if np.isfinite(wind) else np.nan
                icing_calculated = "icing_level_hpa" in frame.metadata
                row = (
                    "GFS 0,25° — модель", data.run.run_datetime_utc.isoformat(), frame.lead_hour,
                    frame.valid_time_utc.isoformat(), number(distances[i]),
                    number(data.route_lat[i], 6), number(data.route_lon[i], 6),
                    number(frame.lat.ravel()[node], 6), number(frame.lon.ravel()[node], 6),
                    number(grid_offsets[i], 3), number(field("cloud_pct")), number(field("precip_rate_mmh")),
                    number(speed), number(direction, 1), number(field("gust_ms")), wind_label,
                    data.request["wind"], flag(exceeds), frame.metadata.get("icing_level_hpa", ""),
                    number(field("icing_agl_m"), 1), number(field("icing_index")),
                    flag(field("ground_status")) if icing_calculated else "не рассчитано",
                    flag(meta("icing_conflict")) if icing_calculated else "не рассчитано",
                    flag(field("thunder_signal")),
                    flag(meta("thunder_partial")) if np.isfinite(field("thunder_signal")) else "нет данных",
                )
                writer.writerow(row)
    return path
