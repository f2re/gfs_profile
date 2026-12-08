from __future__ import annotations

import csv
import math
import tempfile
from dataclasses import dataclass
from datetime import datetime, timedelta
from io import StringIO
from pathlib import Path
from typing import Iterable

import numpy as np
import pandas as pd

from aviation_style import risk_label
from ceiling_status import surface_ceiling
from vertical_coordinates import TerrainAudit, native_level_row, level_status
from route_low_domain import ROUTE_DOMAIN_TOP_GPM, ROUTE_NATIVE_TOP_HPA, ROUTE_DOMAIN_VERSION, route_native_heights, route_domain_mask
from cloudgram_product import CloudgramCell, _read_cloudgram_cell
from geocode import GeoPoint
from gfs_core import GfsProfileError, GfsRun, ProgressCallback, build_profile, canonical_leads

ROUTE_LEVELS_HPA = (1000, 975, 950, 925, 900, 850, 800, 750, 700, 650, 600, 550, 500, 450, 400, 350, 300)
# Source context for elevated terrain; not the displayed upper boundary.
ROUTE_TOP_HPA = ROUTE_NATIVE_TOP_HPA
ROUTE_DEFAULT_SPEED_KMH = 300
ROUTE_MIN_SPEED_KMH = 50
ROUTE_MAX_SPEED_KMH = 1000
ROUTE_MAX_POINTS = 25


@dataclass(frozen=True)
class RouteWaypoint:
    index: int
    fraction: float
    lat: float
    lon: float
    distance_km: float
    elapsed_hours: float
    lead_hour: int
    valid_time_utc: datetime
    grid_lat: float
    grid_lon: float
    profile: pd.DataFrame
    surface: CloudgramCell
    risk_score: int
    risk_reasons: tuple[str, ...]
    terrain: TerrainAudit | None = None


@dataclass(frozen=True)
class RouteProfileData:
    run: GfsRun
    origin: GeoPoint
    destination: GeoPoint
    departure_lead: int
    speed_kmh: int
    mode: str
    total_distance_km: float
    duration_hours: float
    levels_hpa: tuple[int, ...]
    waypoints: tuple[RouteWaypoint, ...]
    temperature_c: np.ndarray
    humidity_pct: np.ndarray
    wind_speed_ms: np.ndarray
    wind_dir_deg: np.ndarray
    u_wind_ms: np.ndarray
    v_wind_ms: np.ndarray
    height_m: np.ndarray
    icing_score: np.ndarray
    turbulence_score: np.ndarray
    cloud_mask: np.ndarray
    point_risk: np.ndarray

    @property
    def arrival_lead(self) -> int:
        return int(self.waypoints[-1].lead_hour)

    @property
    def max_risk(self) -> int:
        return int(np.nanmax(self.point_risk)) if self.point_risk.size else 0


EARTH_RADIUS_KM = 6371.0088


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2.0) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2.0) ** 2
    return 2.0 * EARTH_RADIUS_KM * math.asin(min(1.0, math.sqrt(a)))


def _to_unit(lat: float, lon: float) -> np.ndarray:
    p = math.radians(lat)
    l = math.radians(lon)
    return np.array([math.cos(p) * math.cos(l), math.cos(p) * math.sin(l), math.sin(p)], dtype=float)


def _from_unit(vector: np.ndarray) -> tuple[float, float]:
    vector = vector / np.linalg.norm(vector)
    lat = math.degrees(math.asin(float(vector[2])))
    lon = math.degrees(math.atan2(float(vector[1]), float(vector[0])))
    return lat, lon


def great_circle_point(lat1: float, lon1: float, lat2: float, lon2: float, fraction: float) -> tuple[float, float]:
    fraction = max(0.0, min(1.0, float(fraction)))
    a = _to_unit(lat1, lon1)
    b = _to_unit(lat2, lon2)
    dot = max(-1.0, min(1.0, float(np.dot(a, b))))
    omega = math.acos(dot)
    if omega < 1e-9:
        return lat1, lon1
    if abs(math.pi - omega) < 1e-6:
        blended = (1.0 - fraction) * a + fraction * b
        if np.linalg.norm(blended) < 1e-9:
            blended = a
        return _from_unit(blended)
    sin_omega = math.sin(omega)
    vector = math.sin((1.0 - fraction) * omega) / sin_omega * a + math.sin(fraction * omega) / sin_omega * b
    return _from_unit(vector)


def normalize_eta_lead(raw_lead: float) -> int:
    allowed = canonical_leads()
    if raw_lead < 0 or raw_lead > allowed[-1]:
        raise GfsProfileError(f"Срок маршрута выходит за диапазон GFS 0…+{allowed[-1]} ч")
    return min(allowed, key=lambda value: (abs(value - raw_lead), value))


def route_waypoint_specs(
    origin: GeoPoint,
    destination: GeoPoint,
    departure_lead: int,
    speed_kmh: int = ROUTE_DEFAULT_SPEED_KMH,
    max_points: int = ROUTE_MAX_POINTS,
) -> tuple[float, float, list[tuple[float, float, float, float, int]]]:
    if not ROUTE_MIN_SPEED_KMH <= int(speed_kmh) <= ROUTE_MAX_SPEED_KMH:
        raise GfsProfileError(f"Скорость маршрута должна быть {ROUTE_MIN_SPEED_KMH}…{ROUTE_MAX_SPEED_KMH} км/ч")
    distance = haversine_km(origin.lat, origin.lon, destination.lat, destination.lon)
    if distance < 5.0:
        raise GfsProfileError("Начало и конец маршрута почти совпадают; задайте маршрут длиннее 5 км")
    duration = distance / float(speed_kmh)
    max_points = max(2, int(max_points))
    interval_h = max(1.0, duration / float(max_points - 1))
    elapsed_values = [0.0]
    current = interval_h
    while current < duration - 1e-9:
        elapsed_values.append(current)
        current += interval_h
    elapsed_values.append(duration)

    specs: list[tuple[float, float, float, float, int]] = []
    for elapsed in elapsed_values:
        fraction = 0.0 if duration <= 0 else elapsed / duration
        lat, lon = great_circle_point(origin.lat, origin.lon, destination.lat, destination.lon, fraction)
        lead = normalize_eta_lead(float(departure_lead) + elapsed)
        specs.append((fraction, lat, lon, distance * fraction, lead))
    return distance, duration, specs


def _row_for_level(profile: pd.DataFrame, level: int) -> pd.Series | None:
    return native_level_row(profile, level)


def _icing_severity(temperature_c: float, rh_pct: float) -> int:
    if not (-20.0 <= temperature_c <= 0.5 and rh_pct >= 80.0):
        return 0
    score = 1
    if -15.0 <= temperature_c <= -3.0 and rh_pct >= 90.0:
        score = 2
    if -12.0 <= temperature_c <= -5.0 and rh_pct >= 95.0:
        score = 3
    return score


def _shear_severity(shear_ms_per_km: float) -> int:
    if shear_ms_per_km >= 10.0:
        return 3
    if shear_ms_per_km >= 6.0:
        return 2
    if shear_ms_per_km >= 4.0:
        return 1
    return 0


def _surface_risk(cell: CloudgramCell) -> int:
    if cell.hazard_score >= 3:
        return 3
    return max(0, min(2, int(cell.hazard_score)))


def _finite_max(values: np.ndarray, default: float = 0.0) -> float:
    finite = np.asarray(values, dtype=float)
    finite = finite[np.isfinite(finite)]
    return float(np.max(finite)) if finite.size else float(default)


def _point_reasons(
    surface: CloudgramCell,
    icing: np.ndarray,
    turbulence: np.ndarray,
    wind_speed: np.ndarray,
    humidity: np.ndarray,
) -> tuple[str, ...]:
    reasons: list[str] = []
    if surface.phenomena and surface.phenomena != "—":
        reasons.append(surface.phenomena)
    if surface.cb_score >= 2:
        reasons.append("конвекция/гроза")
    if surface.visibility_km is not None and surface.visibility_km < 5:
        reasons.append("видимость <5 км")
    if surface.ceiling_m is not None and surface.ceiling_m < 1000:
        reasons.append("низкий ВНГО")
    if _finite_max(icing) >= 2:
        reasons.append("обледенение")
    elif _finite_max(icing) >= 1:
        reasons.append("риск обледенения")
    if _finite_max(turbulence) >= 2:
        reasons.append("сильный сдвиг/турбулентность")
    elif _finite_max(turbulence) >= 1:
        reasons.append("сдвиг ветра")
    if _finite_max(wind_speed) >= 30:
        reasons.append("ветер ≥30 м/с")
    elif _finite_max(wind_speed) >= 20:
        reasons.append("сильный ветер")
    if _finite_max(humidity) >= 90:
        reasons.append("облачный слой")
    if not reasons:
        reasons.append("значимых модельных рисков нет")
    return tuple(dict.fromkeys(reasons))


def build_route_profile_data(
    run: GfsRun,
    origin: GeoPoint,
    destination: GeoPoint,
    departure_lead: int,
    speed_kmh: int = ROUTE_DEFAULT_SPEED_KMH,
    mode: str = "simple",
    progress_callback: ProgressCallback | None = None,
    max_points: int = ROUTE_MAX_POINTS,
) -> RouteProfileData:
    mode = mode.lower().strip()
    if mode not in {"simple", "pro"}:
        raise GfsProfileError("Режим маршрута: simple или pro")
    distance, duration, specs = route_waypoint_specs(origin, destination, departure_lead, speed_kmh, max_points=max_points)
    max_lead = max(item[4] for item in specs)
    if max_lead > 384:
        raise GfsProfileError("Маршрут заканчивается позже доступного диапазона GFS +384 ч")

    n_levels = len(ROUTE_LEVELS_HPA)
    n_points = len(specs)
    arrays = {name: np.full((n_levels, n_points), np.nan, dtype=float) for name in (
        "temperature", "humidity", "wind_speed", "wind_dir", "u", "v", "height"
    )}
    icing = np.zeros((n_levels, n_points), dtype=int)
    turbulence = np.zeros((n_levels, n_points), dtype=int)
    cloud_mask = np.zeros((n_levels, n_points), dtype=bool)
    waypoints: list[RouteWaypoint] = []
    point_risk = np.zeros(n_points, dtype=int)

    for point_index, (fraction, lat, lon, distance_km, lead_hour) in enumerate(specs):
        if progress_callback:
            progress_callback({
                "stage": "route_step",
                "message": f"Точка {point_index + 1}/{n_points} · {distance_km:.0f} км · прогноз +{lead_hour} ч от расчёта GFS",
                "index": point_index + 1,
                "total": n_points,
                "lead_hour": lead_hour,
            })
        profile_result = build_profile(run, lead_hour, lat, lon, progress_callback=None)
        surface, _, _, _ = _read_cloudgram_cell(
            run,
            lead_hour,
            lat,
            lon,
            progress_callback=None,
            duration_hours=1,
        )
        profile = profile_result.dataframe[profile_result.dataframe["pressure_hpa"] >= ROUTE_TOP_HPA].copy()

        for level_index, level in enumerate(ROUTE_LEVELS_HPA):
            row = _row_for_level(profile, level)
            if row is None:
                continue
            arrays["temperature"][level_index, point_index] = float(row["temperature_c"])
            arrays["humidity"][level_index, point_index] = float(row["relative_humidity_pct"])
            arrays["wind_speed"][level_index, point_index] = float(row["wind_speed_ms"])
            arrays["wind_dir"][level_index, point_index] = float(row["wind_dir_deg"])
            arrays["u"][level_index, point_index] = float(row["u_wind_ms"])
            arrays["v"][level_index, point_index] = float(row["v_wind_ms"])
            arrays["height"][level_index, point_index] = float(row["geopotential_height_m"])
            icing[level_index, point_index] = _icing_severity(
                arrays["temperature"][level_index, point_index],
                arrays["humidity"][level_index, point_index],
            )
            cloud_mask[level_index, point_index] = arrays["humidity"][level_index, point_index] >= 80.0

        for level_index in range(n_levels - 1):
            u0, u1 = arrays["u"][level_index : level_index + 2, point_index]
            v0, v1 = arrays["v"][level_index : level_index + 2, point_index]
            z0, z1 = arrays["height"][level_index : level_index + 2, point_index]
            if not np.all(np.isfinite([u0, u1, v0, v1, z0, z1])):
                continue
            dz_km = abs(z1 - z0) / 1000.0
            if dz_km < 0.05:
                continue
            shear = math.hypot(u1 - u0, v1 - v0) / dz_km
            severity = _shear_severity(shear)
            turbulence[level_index, point_index] = max(turbulence[level_index, point_index], severity)
            turbulence[level_index + 1, point_index] = max(turbulence[level_index + 1, point_index], severity)

        vertical_risk = 0
        if _finite_max(icing[:, point_index]) >= 3 or _finite_max(turbulence[:, point_index]) >= 3:
            vertical_risk = 3
        elif _finite_max(icing[:, point_index]) >= 2 or _finite_max(turbulence[:, point_index]) >= 2 or _finite_max(arrays["wind_speed"][:, point_index]) >= 30:
            vertical_risk = 2
        elif _finite_max(icing[:, point_index]) >= 1 or _finite_max(turbulence[:, point_index]) >= 1 or _finite_max(arrays["wind_speed"][:, point_index]) >= 20:
            vertical_risk = 1
        convection_risk = 3 if surface.cb_score >= 2 else min(2, int(surface.cb_score))
        point_score = max(_surface_risk(surface), vertical_risk, convection_risk)
        point_risk[point_index] = point_score
        reasons = _point_reasons(
            surface,
            icing[:, point_index],
            turbulence[:, point_index],
            arrays["wind_speed"][:, point_index],
            arrays["humidity"][:, point_index],
        )
        waypoints.append(
            RouteWaypoint(
                index=point_index,
                fraction=fraction,
                lat=lat,
                lon=lon,
                distance_km=distance_km,
                elapsed_hours=duration * fraction,
                lead_hour=lead_hour,
                valid_time_utc=run.run_datetime_utc + timedelta(hours=lead_hour),
                grid_lat=profile_result.grid_lat,
                grid_lon=profile_result.grid_lon,
                profile=profile,
                surface=surface,
                risk_score=point_score,
                risk_reasons=reasons,
                terrain=getattr(profile_result, "terrain", None),
            )
        )

    if progress_callback:
        progress_callback({"stage": "route_done", "message": f"маршрутный профиль готов: {n_points} точек"})
    return RouteProfileData(
        run=run,
        origin=origin,
        destination=destination,
        departure_lead=int(departure_lead),
        speed_kmh=int(speed_kmh),
        mode=mode,
        total_distance_km=distance,
        duration_hours=duration,
        levels_hpa=ROUTE_LEVELS_HPA,
        waypoints=tuple(waypoints),
        temperature_c=arrays["temperature"],
        humidity_pct=arrays["humidity"],
        wind_speed_ms=arrays["wind_speed"],
        wind_dir_deg=arrays["wind_dir"],
        u_wind_ms=arrays["u"],
        v_wind_ms=arrays["v"],
        height_m=arrays["height"],
        icing_score=icing,
        turbulence_score=turbulence,
        cloud_mask=cloud_mask,
        point_risk=point_risk,
    )


def route_summary(data: RouteProfileData) -> str:
    from forecast_presentation import forecast_run_label, forecast_valid_range_label, route_eta, run_datetime

    counts = {score: int(np.sum(data.point_risk == score)) for score in range(4)}
    worst_points = [point for point in data.waypoints if point.risk_score == data.max_risk]
    worst = worst_points[0] if worst_points else data.waypoints[0]
    reasons = ", ".join(worst.risk_reasons[:4])
    unknown_ceiling = sum(surface_ceiling(getattr(point, "surface", None)).status == "unknown" for point in data.waypoints)
    coverage_note = f"ВНГО: нет данных в {unknown_ceiling}/{len(data.waypoints)} точках\n" if unknown_ceiling else ""
    terrain_info = route_terrain_metadata(data)
    risk_text = f"{data.max_risk}/3"
    missing_count = 0
    if terrain_info:
        coverage_note += f"0–4000 гп.м над рельефом модели + приземные поля; {terrain_info['in_domain_cells']} нативных узлов\n"
        if terrain_info["points_without_domain_nodes"]:
            coverage_note += f"Нет вертикального покрытия: {terrain_info['points_without_domain_nodes']} точек\n"
        from route_data_quality import route_point_quality
        quality = [route_point_quality(data, index) for index in range(len(data.waypoints))]
        incomplete = sum(not item["complete"] for item in quality)
        known_points = np.array([item["available"] for item in quality], dtype=bool)
        counts = {score: int(np.sum((data.point_risk == score) & known_points)) for score in range(4)}
        missing_count = int(np.count_nonzero(~known_points))
        if not known_points.any():
            risk_text = "нет данных"
        if incomplete:
            coverage_note += f"Оценка неполная: {incomplete} из {len(data.waypoints)} точек; балл по доступным данным.\n"
    departure = run_datetime(data.run) + timedelta(hours=float(data.departure_lead))
    arrival = route_eta(data)
    valid_times = [point.valid_time_utc for point in data.waypoints if getattr(point, "valid_time_utc", None) is not None]
    forecast_line = (forecast_valid_range_label(min(valid_times), max(valid_times)) + "\n" if valid_times else "")
    coordinates = ""
    if all(hasattr(point, name) for point in (data.origin, data.destination) for name in ("lat", "lon")):
        coordinates = (f"Точки: {data.origin.lat:.3f}, {data.origin.lon:.3f} → {data.destination.lat:.3f}, {data.destination.lon:.3f}\n"
                       "Координаты расчётных узлов GFS по маршруту — в CSV.\n")
    if data.max_risk == 0:
        reasons = "сигналы по доступным показателям не выявлены"
    if risk_text == "нет данных":
        reasons = "недостаточно данных для оценки"
    return (
        f"✈️ GFS 0.25 · маршрутный профиль · {'Профи' if data.mode == 'pro' else 'Простой'}\n"
        f"🧭 {data.origin.label} → {data.destination.label}\n"
        f"{coordinates}{forecast_run_label(data.run)}\n"
        f"🕒 Вылет: {departure:%d.%m.%Y %H:%M} UTC · +{data.departure_lead} ч от расчёта\n"
        f"Расчётное прибытие: {arrival:%d.%m.%Y %H:%M} UTC\n"
        f"{forecast_line}"
        f"📏 {data.total_distance_km:.0f} км · {data.duration_hours:.1f} ч · {data.speed_kmh} км/ч · точек {len(data.waypoints)}\n"
        "Время пути = расстояние / заданная скорость; для каждой точки выбран ближайший доступный срок GFS.\n"
        f"🚦 Максимальный балл по доступным данным: {risk_text} · около {worst.distance_km:.0f} км: {reasons}\n"
        f"Точек с баллом 0/1/2/3: {counts[0]}/{counts[1]}/{counts[2]}/{counts[3]} · без оценки: {missing_count}\n"
        f"{coverage_note}"
        "GFS data"
    )


def route_terrain_metadata(data):
    """Expose actual source-level coverage; no inferred zero-risk cells."""
    points = getattr(data, "waypoints", ())
    if not points or not hasattr(data, "height_m"):
        return None
    if not any(getattr(point, "terrain", None) is not None for point in points):
        return None
    below = unknown = 0
    for point in points:
        audit = getattr(point, "terrain", None)
        for i, pressure in enumerate(data.levels_hpa):
            height = data.height_m[i, point.index]
            status = level_status(audit, pressure, height if np.isfinite(height) else None)
            below += status == "below_ground"
            unknown += status == "unknown"
    domain = route_domain_mask(data)
    return {"below_ground_cells": below, "unknown_cells": unknown,
            "route_domain_version": ROUTE_DOMAIN_VERSION,
            "route_domain_top_gpm": ROUTE_DOMAIN_TOP_GPM,
            "in_domain_cells": int(domain.sum()),
            "points_without_domain_nodes": int(np.count_nonzero(~domain.any(axis=0))),
            "vertical_coordinate": "Zg MSL; Zg minus model surface Zg in gpm",
            "surface_references": [
                point.terrain.metadata() if getattr(point, "terrain", None) is not None else None
                for point in points
            ]}


def route_csv_text(data: RouteProfileData) -> str:
    from route_data_quality import diagnostic_known_masks, route_point_quality
    output = StringIO()
    writer = csv.writer(output)
    writer.writerow([
        "point", "distance_km", "elapsed_h", "lead_h", "valid_utc", "lat", "lon", "grid_lat", "grid_lon",
        "pressure_hpa", "height_m", "temperature_c", "rh_pct", "wind_speed_ms", "wind_dir_deg",
        "icing_score", "turbulence_score", "surface_phenomena", "visibility_km", "ceiling_m", "cape_jkg",
        "cb_score", "route_risk_score", "route_risk_label", "risk_reasons", "ceiling_status",
        "level_status", "height_above_model_surface_gpm", "surface_zg_gpm", "surface_pressure_hpa",
        "route_domain_status",
        "icing_known", "turbulence_known", "route_risk_complete", "route_missing_fields", "arrival_utc",
        "route_risk_available", "icing_method", "surface_precip_source",
    ])
    for point in data.waypoints:
        known = diagnostic_known_masks(data, point.index)
        quality = route_point_quality(data, point.index)
        ceiling = surface_ceiling(point.surface)
        terrain = getattr(point, "terrain", None)
        for level_index, level in enumerate(data.levels_hpa):
            profile = getattr(point, "profile", None)
            row = native_level_row(profile, level) if profile is not None else None
            height = data.height_m[level_index, point.index]
            status = level_status(terrain, level, height if np.isfinite(height) else None)
            height_agl = height - terrain.surface.zg_gpm if terrain is not None and status == "present" else np.nan
            writer.writerow([
                point.index,
                f"{point.distance_km:.1f}",
                f"{point.elapsed_hours:.2f}",
                point.lead_hour,
                point.valid_time_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
                f"{point.lat:.5f}",
                f"{point.lon:.5f}",
                f"{point.grid_lat:.3f}",
                f"{point.grid_lon:.3f}",
                level,
                _csv_value(data.height_m[level_index, point.index], 0),
                _csv_value(data.temperature_c[level_index, point.index], 1),
                _csv_value(data.humidity_pct[level_index, point.index], 0),
                _csv_value(data.wind_speed_ms[level_index, point.index], 1),
                _csv_value(data.wind_dir_deg[level_index, point.index], 0),
                int(data.icing_score[level_index, point.index]) if status == "present" and known["icing"][level_index] else "",
                int(data.turbulence_score[level_index, point.index]) if status == "present" and known["turbulence"][level_index] else "",
                point.surface.phenomena,
                "" if point.surface.visibility_km is None else f"{point.surface.visibility_km:.1f}",
                "" if ceiling.agl_m is None else f"{ceiling.agl_m:.0f}",
                "" if point.surface.cape_jkg is None else f"{point.surface.cape_jkg:.0f}",
                point.surface.cb_score,
                point.risk_score if quality["available"] else "",
                risk_label(point.risk_score, short=True) if quality["available"] else "нет данных",
                "; ".join(point.risk_reasons),
                ceiling.status,
                status,
                _csv_value(height_agl, 1),
                _csv_value(terrain.surface.zg_gpm, 3) if terrain is not None else "",
                _csv_value(terrain.surface.pressure_hpa, 4) if terrain is not None else "",
                ("outside" if status == "below_ground" else ("inside" if 0 <= height_agl <= ROUTE_DOMAIN_TOP_GPM else "outside")
                 if np.isfinite(height_agl) else "unknown"),
                bool(status == "present" and known["icing"][level_index]),
                bool(status == "present" and known["turbulence"][level_index]),
                quality["complete"],
                "; ".join(quality["missing"]),
                (data.run.run_datetime_utc + timedelta(hours=data.departure_lead + point.elapsed_hours)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                quality["available"],
                row.get("icing_proxy_source", "") if row is not None else "",
                getattr(point.surface, "precip_source", "accumulation"),
            ])
    return output.getvalue()


def _csv_value(value: float, digits: int) -> str:
    return "" if not np.isfinite(value) else f"{float(value):.{digits}f}"


def write_route_csv(data: RouteProfileData) -> Path:
    suffix = f"_{data.run.date}_{data.run.cycle}_f{data.departure_lead:03d}_{data.speed_kmh}kmh.csv"
    tmp = tempfile.NamedTemporaryFile(prefix="gfs_route_profile", suffix=suffix, delete=False)
    path = Path(tmp.name)
    tmp.close()
    path.write_text(route_csv_text(data), encoding="utf-8-sig")
    return path
