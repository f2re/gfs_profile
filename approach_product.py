"""Sector diagnostics and time-dependent GFS connectivity. No transport dependencies."""
from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import timedelta
from io import StringIO, BytesIO, TextIOWrapper
import math
from zipfile import ZipFile, ZIP_DEFLATED

import numpy as np
from pyproj import Geod

from approach_settings import HAZARDS, LIMITS, Settings, operator_settings
from gfs_core import GfsProfileError, snap_to_gfs_grid, validate_lead

GEOD = Geod(ellps="WGS84")
RANK = {"na": 0, "red": 1, "gray": 2, "yellow": 3, "green": 4}
COLUMN_ONLY = set(HAZARDS) - {"turbulence", "icing"}
METHOD = "approach_v3"


@dataclass(frozen=True)
class ApproachResult:
    summary: str
    map_png: bytes
    sections_png: bytes
    csv_bytes: bytes
    bundle: bytes = b""
    time_png: bytes = b""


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
    return tuple(round(x, 10) for x in _components(u, v, east, north))


def _components(u, v, east, north):
    return -u * east - v * north, abs(u * north - v * east)


def wind_components_array(u, v, course):
    """Vector projection for candidate links, equivalent to wind_components."""
    angle = np.deg2rad(course)
    east, north = np.sin(angle), np.cos(angle)
    return tuple(np.round(x, 10) for x in _components(u, v, east, north))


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
                         "column_ceiling_m": profile[0]["ceiling_m"],
                         "color": color, "reasons": reasons, "missing": missing, "incomplete": bool(missing)})
    return rows


def _cell(value):
    if value is None or not math.isfinite(value):
        return ""
    return value if isinstance(value, int) else round(float(value), 6)


def export_csv(rows, run_dt, lead, prefs, source, *, cube=None):
    stream = StringIO(newline="")
    writer = csv.writer(stream, delimiter=";")
    numeric = ("number", "azimuth", "course_deg", "distance_km", "height_m", "lat", "lon",
               "grid_lat", "grid_lon", "u", "v", "head_ms", "cross_ms", "temp_c", "ceiling_m",
               "vis_m", "gust_ms", "precip_mmh", "conv_mmh", "cape_jkg", "shear_ms_km", "icing_index",
               "cloud_pct", "lwc_gm3", "terrain_m", "column_ceiling_m")
    extras = []
    if cube is not None:
        from approach_sectors import PATH_NAMES
        keys = ("green", "yellow", "red", "gray", "na")
        extras = [f"{group}_{key}_pct" for group in ("ring", "sector") for key in keys]
        extras.extend(["column_warn_pct", "column_missing_pct", "partial_pct", "connectivity"])
        levels = {height: i for i, height in enumerate(cube.heights)}
        width = cube.ranks.shape[1]
    writer.writerow(["run_utc", "lead_h", "valid_utc", *numeric, "color", "reasons", "missing",
                     "clear_ceiling", *HAZARDS, "source", "method", "settings", *extras])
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
        base = r.get("column_ceiling_m", r["ceiling_m"] if surface else None)
        clear = int(base == math.inf) if base is not None else ""
        if cube is not None:
            s, d, h = r["number"] - 1, r["distance_km"] // 10, levels[r["height_m"]]
            ring = np.bincount(cube.ranks[s, :, d, h], minlength=len(RANK)) / width
            extras = [round(group[RANK[key]] * 100, 4)
                      for group in (ring, cube.shares[s, h]) for key in keys]
            extras.extend(round(float(mask.mean()) * 100, 4) for mask in (
                cube.column_warn[s, :, d], cube.column_missing[s, :, d], cube.incomplete[s, :, d, h]))
            extras.append(PATH_NAMES[cube.paths[s, h]])
        writer.writerow([*stamp, *(_cell(r.get(key)) for key in numeric), r["color"],
                         ", ".join(r["reasons"]), ", ".join(r["missing"]), clear, *flags,
                         source, METHOD, params, *extras])
    return stream.getvalue().encode("utf-8-sig")


def _summary(cube, name, lat, lon, prefs, subtitle, timing=""):
    center = cube.axis[0]
    h = cube.selected
    lines = [f"🧭 Подлёт • {name}", subtitle,
             f"Центр {lat:.4f}, {lon:.4f} • узел {center['grid_lat']:.2f}, {center['grid_lon']:.2f}",
             f"Радиус {prefs.radius} км • шаг 10 км • карта {cube.heights[h]} м над землёй",
             "🟢 Сильный сигнал   🟡 Средний   🔴 Без срабатываний",
             "Площадь по секторам • 🟢 / 🔴, %"]
    def pct(value):
        x = round(100 * value, 8)
        return "<1" if 0 < x < .5 else ">99" if 99.5 <= x < 100 else f"{x:.0f}"
    shares = cube.shares[:, h]
    if prefs.height != cube.heights[h]:
        lines.insert(3, "На выбранной высоте нет применимых критериев. Показан доступный уровень.")
    for first in range(0, 12, 3):
        lines.append("   ".join(f"{s+1:02} · {pct(shares[s, RANK['green']])}/{pct(shares[s, RANK['red']])}"
                                for s in range(first, first+3)))
    def fmt(value, unit):
        if value is None or not math.isfinite(value):
            return "н/д"
        digits = {"м": 0, "%": 1, "г/м³": 4}[unit]
        return f"{value:.{digits}f} {unit}".replace(".", ",")
    ceiling = center["ceiling_m"]
    base = "нет потолка" if ceiling == math.inf else fmt(ceiling, "м")
    lines.append(f"В центре • ВНГО {base} • видимость {fmt(center.get('vis_m'), 'м')}")
    if h:
        row = cube.axis[h]
        ice = {True: "есть", False: "нет"}.get(row["hazards"].get("icing"), "н/д")
        lines.append(f"На {cube.heights[h]} м • облачность {fmt(row.get('cloud_pct'), '%')} • "
                     f"водность {fmt(row.get('lwc_gm3'), 'г/м³')} • обледенение {ice}")
    signals = cube.axis[h]["hazards"]
    at_center = [label for k, label in HAZARDS.items() if k not in prefs.disabled and signals.get(k)]
    if at_center:
        lines.append("Сигнал в центре • " + ", ".join(at_center))
    if h == 0:
        lines.append("Приземный срез • связность не оценивается.")
    else:
        status = cube.paths[:, h]
        lines.append("Связность от края до центра на высоте карты")
        for code, title in ((2, "Только 🔴"), (1, "С участками 🟡"), (0, "Разрыв по сетке"), (3, "Нет оценки")):
            group = np.flatnonzero(status == code)
            if group.size:
                lines.append(title + " • " + " ".join(f"{s+1:02}" for s in group))
    if cube.incomplete.any() or cube.column_missing.any():
        lines.append("Есть пропуски. Проверьте серые и отмеченные ячейки.")
    if prefs.disabled:
        lines.append("Отключено • " + ", ".join(prefs.disabled))
    if timing:
        lines.append(timing)
    lines.append("Связность по модели не подтверждает возможность полёта.")
    return "\n".join(lines)


def _bundle(cube, viewer, run_dt, lead, prefs, source, cancel_event=None, *, track=None, time_png=b"", timing=""):
    """Archive the offline viewer and the full polar grid without a large text buffer."""
    out = BytesIO()
    order = sorted(RANK, key=RANK.get)
    with ZipFile(out, "w", ZIP_DEFLATED, compresslevel=4) as archive:
        archive.writestr("approach.html", viewer)
        if track is not None:
            from approach_time import time_csv
            archive.writestr("time_section.csv", time_csv(track))
            archive.writestr("time_section.png", time_png)
        archive.writestr("source.txt", f"{source}\n{run_dt.isoformat()} +{lead} h\n"
                         f"{METHOD}\n{prefs.parameters()}\n"
                         f"center={cube.axis[0]['lat']},{cube.axis[0]['lon']}\n"
                         "azimuth_deg from center, height_m AGL, head_ms positive for headwinds\n"
                         "green=strong signal, yellow=intermediate, red=no trigger, gray=unknown, na=inapplicable\n"
                         "cells.csv: 10 m icing = CFRZR, ceiling_m and surface fields apply to the column.\n"
                         "time_section: UTC at each ring, level_agl_m = vertical sample, height = chain AGL.\n"
                         "severity = incoming segment (0 no trigger, 1 intermediate). 1st repeats 2nd.\n"
                         "Icing/turbulence and SFIP = maximum, ceiling and visibility = minimum over bounding times.\n"
                         f"{timing}\nМодельная диагностика. Не для навигации.")
        with archive.open("cells.csv", "w") as binary, TextIOWrapper(binary, "utf-8-sig", newline="") as stream:
            writer = csv.writer(stream, delimiter=";")
            weather = cube.weather or {}
            writer.writerow(["number", "azimuth_deg", "distance_km", "height_m", "course_deg", "head_ms",
                             "cross_ms", "temp_c", "color", "reasons", "incomplete", "column_warn", "column_missing",
                             *weather, "clear_ceiling"])
            labels = {int(bits): ", ".join(label for i, label in enumerate(cube.labels) if bits & (1 << i))
                      for bits in np.unique(cube.reason_bits)}
            head, cross = wind_components_array(cube.u, cube.v, cube.courses[..., None])
            for s, j in np.ndindex(cube.azimuths.shape):
                if cancel_event is not None and cancel_event.is_set():
                    raise GfsProfileError("Расчёт подлёта отменён.")
                for d, km in enumerate(cube.radii):
                    p = (s, j, d)
                    for h, height in enumerate(cube.heights):
                        pos = (*p, h)
                        base = weather["ceiling_m"][pos] if "ceiling_m" in weather else np.nan
                        writer.writerow([s+1, _cell(cube.azimuths[s, j]), km, height, _cell(cube.courses[p]),
                                         _cell(head[pos]), _cell(cross[pos]), _cell(cube.temp_c[pos]),
                                         order[cube.ranks[pos]], labels[cube.reason_bits[pos]],
                                         int(cube.incomplete[pos]), int(cube.column_warn[p]), int(cube.column_missing[p]),
                                         *(_cell(values[pos]) for values in weather.values()),
                                         "" if math.isnan(base) else int(base == math.inf)])
    return out.getvalue()


def build_approach(lat, lon, lead, name, platform, user_id, progress=None, run=None, cancel_event=None):
    from approach_data import HEIGHTS, fetch_approach
    from approach_render import render_approach
    from approach_sectors import sector_geometry, evaluate_sectors
    from approach_viewer import viewer_html

    validate_lead(lead)
    prefs = operator_settings(platform, user_id)
    geometry = list(sector_geometry(lat, lon, prefs.radius))
    points = [(p["lat"], p["lon"]) for p in geometry]
    run_dt, profiles = fetch_approach(points, lead, progress=progress, run=run, cancel_event=cancel_event)
    if progress:
        progress({"stage": "map_done", "message": "Считаю площади и проверяю связность по высотам…"})
    cube = evaluate_sectors(geometry, profiles, HEIGHTS, prefs, cancel_event)
    track, timing, time_png = None, "", b""
    if prefs.timed:
        from approach_time import timed_product, time_summary
        track, reason = timed_product(geometry, profiles, run_dt, lead, prefs, progress, cancel_event)
        timing = time_summary(track, reason)
    valid = run_dt + timedelta(hours=lead)
    name = " ".join(str(name or "").split())[:48] or f"{lat:.3f}, {lon:.3f}"
    subtitle = f"GFS 0.25° • {run_dt:%d.%m %H} UTC +{lead} ч → {valid:%d.%m.%Y %H} UTC"
    if progress:
        progress({"stage": "map_plot", "message": "Строю карту и 12 разрезов…"})
    chart, sections = render_approach(cube, lat, lon, name, subtitle)
    if track is not None:
        from approach_time_render import render_time
        time_png = render_time(cube, lat, lon, name, subtitle, track)
    source = "NOAA/NCEP GFS 0.25 NOMADS"
    data = export_csv(cube.axis, run_dt, lead, prefs, source, cube=cube)
    if progress:
        progress({"stage": "viewer", "message": "Собираю интерактивную карту и таблицу всех ячеек…"})
    viewer = viewer_html(cube, lat, lon, name, subtitle, settings=prefs.parameters(), time_png=time_png, timing=timing)
    bundle = _bundle(cube, viewer, run_dt, lead, prefs, source, cancel_event,
                     track=track, time_png=time_png, timing=timing)
    return ApproachResult(_summary(cube, name, lat, lon, prefs, subtitle, timing), chart, sections,
                          data, bundle, time_png)
