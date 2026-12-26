"""Radial, single-valid-time GFS approach product. No transport dependencies."""
from __future__ import annotations

from collections import Counter, defaultdict
import csv
from dataclasses import dataclass
from datetime import timedelta
from io import StringIO
import math

from pyproj import Geod

from approach_settings import HAZARDS, LIMITS, Settings, operator_settings
from gfs_core import GfsProfileError, snap_to_gfs_grid, validate_lead

GEOD = Geod(ellps="WGS84")
RANK = {"na": 0, "red": 1, "gray": 2, "yellow": 3, "green": 4}
COLUMN_ONLY = set(HAZARDS) - {"turbulence", "icing"}
METHOD = "approach_v1"


@dataclass(frozen=True)
class ApproachResult:
    summary: str
    map_png: bytes
    sections_png: bytes
    csv_bytes: bytes


def radial_geometry(lat, lon, radius):
    """Return origin azimuth and true local track *towards* the requested point."""
    snap_to_gfs_grid(lat, lon)  # validate, keep the unsnapped centre
    if abs(lat) == 90:
        raise GfsProfileError("На полюсе азимут подлёта не определён.")
    for number, azimuth in enumerate(range(0, 360, 30), 1):
        for km in range(0, radius + 1, 10):
            if km:
                x, y, back = GEOD.fwd(lon, lat, azimuth, km * 1000)
            else:
                x, y, back = lon, lat, azimuth + 180
            yield dict(number=number, azimuth=azimuth, distance_km=km, lat=y, lon=x,
                       course_deg=back % 360)


def wind_components(u, v, course):
    """Signed headwind (+ opposing motion), absolute crosswind, both in m/s."""
    if u is None or v is None or not (math.isfinite(u) and math.isfinite(v)):
        return None, None
    angle = math.radians(course)
    east, north = math.sin(angle), math.cos(angle)
    # Avoid a threshold flip from cos(90°) != 0 in floating point.
    return round(-u * east - v * north, 10), round(abs(u * north - v * east), 10)


def classify(values, hazards, prefs: Settings):
    strong, medium, missing = [], [], []
    for key, (label, *_) in LIMITS.items():
        if key in prefs.disabled:
            continue
        a, b = getattr(prefs, key)
        val = values.get(key)
        if key == "ceiling" and val == math.inf:
            continue  # explicitly clear column
        if val is None or not math.isfinite(val):
            missing.append(label)
        elif a <= val <= b:
            medium.append(label)
        elif (val > b if key in ("head", "cross") else val < a):
            strong.append(label)
    for key, label in HAZARDS.items():
        if key in prefs.disabled:
            continue
        signal = hazards.get(key)
        if signal is None or not math.isfinite(signal):
            missing.append(label)
        elif signal:
            strong.append(label)
    color = "green" if strong else "yellow" if medium else "gray" if missing else "red"
    return color, tuple(strong + medium), tuple(missing)


def diagnose(geometry, profiles, heights, prefs):
    rows = []
    if len(profiles) != len(geometry):
        raise GfsProfileError("Получены не все точки подлёта.")
    enabled = (LIMITS.keys() | HAZARDS.keys()) - set(prefs.disabled)
    applicable = {True: enabled - {"turbulence"}, False: enabled - COLUMN_ONLY - {"ceiling"}}
    for point, profile in zip(geometry, profiles):
        if len(profile) != len(heights):
            raise GfsProfileError("Получены не все уровни профиля подлёта.")
        for height, sample in zip(heights, profile):
            head, cross = wind_components(sample["u"], sample["v"], point["course_deg"])
            values = dict(head=head, cross=cross, ceiling=sample["ceiling_m"], temp=sample["temp_c"])
            color, reasons, missing = classify(values, sample["hazards"], prefs)
            if not applicable[height == 10]:
                color, reasons, missing = "na", (), ()
            rows.append({**sample, **point, "height_m": height, "head_ms": head, "cross_ms": cross,
                         "color": color, "reasons": reasons, "missing": missing, "incomplete": bool(missing)})
    return rows


def _cell(value):
    if value is None or not math.isfinite(value):
        return ""
    return value if isinstance(value, int) else round(float(value), 6)


def export_csv(rows, run_dt, lead, prefs, source):
    stream = StringIO(newline="")
    writer = csv.writer(stream, delimiter=";")
    numeric = ("number", "azimuth", "course_deg", "distance_km", "height_m", "lat", "lon",
               "grid_lat", "grid_lon", "u", "v", "head_ms", "cross_ms", "temp_c", "ceiling_m",
               "vis_m", "gust_ms", "precip_mmh", "conv_mmh", "cape_jkg", "shear_ms_km", "icing_index")
    writer.writerow(["run_utc", "lead_h", "valid_utc", *numeric, "color", "reasons", "missing",
                     "clear_ceiling", *HAZARDS, "source", "method", "settings"])
    stamp = [run_dt.isoformat(), lead, (run_dt + timedelta(hours=lead)).isoformat()]
    params = prefs.parameters()
    for r in rows:
        surface = r["height_m"] == 10
        flags = []
        for key in HAZARDS:
            signal = r["hazards"].get(key)
            if (key in COLUMN_ONLY and not surface) or (key == "turbulence" and surface):
                flags.append("NA")
            else:
                flags.append("" if signal is None or not math.isfinite(signal) else int(signal))
        clear = int(r["ceiling_m"] == math.inf) if surface and r["ceiling_m"] is not None else ""
        writer.writerow([*stamp, *(_cell(r.get(key)) for key in numeric), r["color"],
                         ", ".join(r["reasons"]), ", ".join(r["missing"]), clear, *flags,
                         source, METHOD, params])
    return stream.getvalue().encode("utf-8-sig")


def percent_green(fraction):
    pct = fraction * 100
    return "<1%" if 0 < pct < .5 else ">99%" if 99.5 <= pct < 100 else f"{pct:.0f}%"


def _summary(rows, name, lat, lon, prefs, subtitle):
    sectors = defaultdict(list)
    for row in rows:
        if row["color"] != "na":
            sectors[row["number"]].append(row["color"])
    counts = Counter(max(group, key=RANK.get) for group in sectors.values())
    fractions = "  ".join(f"{i:02}·{percent_green(g.count('green') / len(g))}" for i, g in sectors.items())
    incomplete = sum(r["incomplete"] for r in rows)
    center = rows[0]
    lines = [f"🧭 Подлёт • {name}", subtitle,
             f"Центр {lat:.4f}, {lon:.4f} • узел {center['grid_lat']:.2f}, {center['grid_lon']:.2f}",
             f"Радиус {prefs.radius} км • шаг 10 км • до 5 км над землёй",
             f"🟢 Сильный сигнал · {counts['green']}   🟡 Средний · {counts['yellow']}",
             f"🔴 Без срабатываний · {counts['red']}   ⚪ Нет оценки · {counts['gray']}",
             "№ и доля зелёных ячеек в разрезе", fractions]
    center_signals = {}
    for r in rows:
        if r["distance_km"] == 0 and r["number"] == 1:
            for key, label in HAZARDS.items():
                if key not in prefs.disabled and r["hazards"].get(key):
                    center_signals[label] = None
    if center_signals:
        lines.append("В центре • " + ", ".join(center_signals))
    if incomplete:
        lines.append(f"Неполные данные в {incomplete} из {sum(map(len, sectors.values()))} ячеек. Пропуски указаны в CSV.")
    if prefs != Settings():
        lines.append("Пороги оператора • /approach_settings")
    lines.append("Явления оценены по модели. Цвет не определяет допуск к полёту.")
    return "\n".join(lines)


def build_approach(lat, lon, lead, name, platform, user_id, progress=None, run=None, cancel_event=None):
    from approach_data import HEIGHTS, fetch_approach
    from approach_render import render_approach

    validate_lead(lead)
    prefs = operator_settings(platform, user_id)
    geometry = list(radial_geometry(lat, lon, prefs.radius))
    points = [(p["lat"], p["lon"]) for p in geometry]
    run_dt, profiles = fetch_approach(points, lead, progress=progress, run=run, cancel_event=cancel_event)
    rows = diagnose(geometry, profiles, HEIGHTS, prefs)
    valid = run_dt + timedelta(hours=lead)
    name = " ".join(str(name or "").split())[:48] or f"{lat:.3f}, {lon:.3f}"
    subtitle = f"GFS 0.25° • {run_dt:%d.%m %H} UTC +{lead} ч → {valid:%d.%m.%Y %H} UTC"
    if progress:
        progress({"stage": "map_plot", "message": "Строю карту и 12 разрезов…"})
    chart, sections = render_approach(rows, lat, lon, name, subtitle)
    data = export_csv(rows, run_dt, lead, prefs, "NOAA/NCEP GFS 0.25 NOMADS")
    if progress:
        progress({"stage": "map_plot_done", "message": "Отправляю карту, разрезы и CSV…"})
    return ApproachResult(_summary(rows, name, lat, lon, prefs, subtitle), chart, sections, data)
