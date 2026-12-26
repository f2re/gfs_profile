"""Time-dependent connectivity of forecast cells. No aircraft guidance."""
from __future__ import annotations

import csv
import math
from dataclasses import dataclass, replace
from datetime import timedelta
from io import StringIO

import numpy as np

from approach_data import HEIGHTS, fetch_approach
from approach_product import GEOD, classify, wind_components_array
from approach_sectors import COLUMN, subdivisions, weather_fields
from approach_settings import HAZARDS, SURFACE_ONLY
from gfs_core import GfsProfileError, GfsRun, canonical_leads

# One representative per node and ETA bucket. All checks use the actual ETA.
BUCKET_SECONDS = 180
FRACTIONS = np.linspace(0., 1., 17)
VERIFY = np.linspace(0., 1., 513)
LEVELS = np.array(HEIGHTS[1:])


def forecast_window(lead, radius, speed):
    """Bound the duration of a step moving at most one angular interval."""
    # Planar polar distances bound geodesics in this local AEQD disk.
    da = math.radians(30/subdivisions(radius))
    limit = lead + sum(math.hypot(10, math.sqrt(r*(r-10))*da)
                       for r in range(10, radius+1, 10))/speed
    result = []
    for hour in canonical_leads():
        if hour >= lead:
            result.append(hour)
            if hour >= limit:
                break
    return result


CAUSES = {**{k: v for k, v in HAZARDS.items() if k not in SURFACE_ONLY}, "cross": "боковой ветер", "head": "встречный ветер",
          "temp": "низкая температура", "vertical": "набор или снижение",
          "bounds": "выход за 250–5000 м", "finish": "высота в центре",
          "missing": "неполные данные", "limit": "не подтверждено проверкой"}
BITS = {key: 1 << i for i, key in enumerate(CAUSES)}


def _status(values, hazards, prefs):
    color, _, missing = classify(values, hazards, prefs)
    if missing and color != "green":
        return 2, BITS["missing"]
    if color == "red":
        return 0, 0
    # Retain only causes at the governing intensity, excluding weaker flags.
    bits = sum(BITS[key] for key, flag in hazards.items() if flag and key not in prefs.disabled)
    for key, value in values.items():
        if key not in prefs.disabled and value is not None and math.isfinite(value):
            low, high = getattr(prefs, key)
            if value < low or (color == "yellow" and value <= high):
                bits |= BITS[key]
    return (3 if color == "green" else 1), bits


def _frame(columns, prefs):
    """Discrete hazards and temperature at one valid time, on the 20 levels."""
    # Wind is projected on each edge. The surface stays in weather_fields for
    # display and export, never in the severity of a 250–5000 m segment.
    aloft = prefs.aloft()
    no_wind = replace(aloft, disabled=tuple(set(aloft.disabled) | {"head", "cross"}))
    shape = (len(columns), len(HEIGHTS))
    fields = weather_fields(columns, shape)
    fields["turbulence_score"] = np.array([[r.get("turbulence_score") for r in col] for col in columns], float)
    for key in ("thunder_score", "conv_cloud_pct", "freezing_rain"):
        fields[key] = np.broadcast_to(np.array([col[0].get(key) for col in columns], float)[:, None], shape)
    fields["u"] = np.array([[r["u"] for r in col] for col in columns], float)
    fields["v"] = np.array([[r["v"] for r in col] for col in columns], float)
    fields["temp_c"] = np.array([[r["temp_c"] for r in col] for col in columns], float)
    fields["risk"] = np.full(shape, 2, np.uint8)
    fields["cause"] = np.zeros(shape, np.uint32)
    for n, col in enumerate(columns):
        base = col[0]
        for h, row in enumerate(col[1:], 1):
            flags = {**row["hazards"], **{k: base["hazards"].get(k) for k in COLUMN}}
            fields["risk"][n, h], fields["cause"][n, h] = _status({"temp": row["temp_c"]}, flags, no_wind)
    return fields


def _brackets(times, t):
    """Exact forecast times use just that field. Never extrapolate."""
    hi = np.searchsorted(times, t).clip(0, len(times)-1)
    lo = np.where(times[hi] == t, hi, (hi-1).clip(min=0))
    return lo, hi, (t-times[lo]) / np.maximum(1, times[hi]-times[lo])


def _mix(a, b, fraction):
    return a + (b-a)*fraction


def _edges(lon, lat, ring, lookup):
    """WGS84 samples for all adjacent angular transitions, including 12↔01."""
    n = len(lon)
    a = np.arange(n)[:, None]
    b = (a + [-1, 0, 1]) % n
    x0, y0 = (np.broadcast_to(q[a, ring], b.shape) for q in (lon, lat))
    x1, y1 = lon[b, ring-1], lat[b, ring-1]
    return _samples(x0, y0, x1, y1, lookup, FRACTIONS)


def _samples(x0, y0, x1, y1, lookup, fractions):
    course, _, distance = GEOD.inv(x0, y0, x1, y1)
    shape = (*x0.shape, fractions.shape[-1])
    x, y, back = GEOD.fwd(*(np.broadcast_to(q[..., None], shape) for q in (x0, y0, course)),
                          distance[..., None]*fractions)
    x[..., 0], y[..., 0], x[..., -1], y[..., -1] = x0, y0, x1, y1
    ids = lookup[np.rint(y*4).astype(int)+360, np.rint(x*4).astype(int) % 1440]
    return distance, ids, back + 180.


def _check(fields, times, nodes, bearing, start, duration, h0, h1, prefs, fractions=FRACTIONS, *,
           causes=None, evidence=None):
    """Sample the sloping segment in absolute height, then convert back to AGL."""
    terrain = fields["terrain_m"][0, :, 0]
    z0 = terrain[nodes[:, 0]] + h0*250
    z1 = terrain[nodes[:, -1]] + h1*250
    dz = z1-z0
    possible = ((dz <= prefs.climb*duration + 1e-7) & (-dz <= prefs.descent*duration + 1e-7))
    unknown = ((nodes < 0).any(axis=1) | ~np.isfinite(terrain[nodes]).all(axis=1)
               | (start+duration > times[-1]+1e-6))
    result = np.where(unknown, 2, 3).astype(np.uint8)
    if causes is not None:
        causes[:] = np.where(unknown, BITS["missing"], BITS["vertical"])
    keep = np.flatnonzero(possible & ~unknown)
    if evidence is not None:
        for i in np.flatnonzero(~possible & ~unknown):
            evidence[i]["vertical"] = dict(value=float(dz[i]/duration[i]), height=int(h0[i]*250))
    if not keep.size:
        return result
    n = nodes[keep]
    if fractions.ndim > 1:
        fractions = fractions[keep]
    t = np.round(start[keep, None] + duration[keep, None]*fractions, 6)
    t0, t1, ft = _brackets(times, t)
    height = (z0[keep, None]+dz[keep, None]*fractions-terrain[n])/250
    outside = (~np.isfinite(height) | (height < 1-1e-8) | (height > 20+1e-8)).any(axis=1)
    if evidence is not None:
        for i in np.flatnonzero(outside):
            values = height[i]*250
            value = values[np.argmax(np.maximum(250-values, values-5000))]
            if np.isfinite(value):
                evidence[keep[i]]["bounds"] = dict(value=float(value))
    height = np.nan_to_num(height).clip(1, 20).round(8)
    low, high = np.floor(height).astype(int), np.ceil(height).astype(int)
    # A categorical signal in any bounding layer or forecast cannot be
    # averaged away. Recompute the wind on the actual course and time.
    def corners(field):
        return field[t0, n, low], field[t0, n, high], field[t1, n, low], field[t1, n, high]

    def sample(field):
        a, b, c, d = corners(fields[field])
        return _mix(_mix(a, b, height-low), _mix(c, d, height-low), ft)

    risks = corners(fields["risk"])
    risk = np.maximum.reduce(risks).max(axis=1)
    if causes is not None:
        masks = np.zeros(len(keep), np.uint32)
        for values, bits in zip(risks, corners(fields["cause"])):
            masks |= np.bitwise_or.reduce(np.where(values == risk[:, None], bits, 0), axis=1)
    u, v = sample("u"), sample("v")
    wind = wind_components_array(u, v, bearing[keep])
    for key, values in zip(("head", "cross"), wind):
        if key in prefs.disabled:
            continue
        lo, hi = getattr(prefs, key)
        code = np.select([~np.isfinite(values), values > hi, values >= lo], [2, 3, 1], 0)
        maximum = code.max(axis=1)
        if causes is not None:
            masks[maximum > risk] = 0
            masks[(maximum >= risk) & (maximum > 0)] |= BITS[key]
        risk = np.maximum(risk, maximum)
    if causes is not None:
        masks[risk == 2] = BITS["missing"]
        masks[outside] = BITS["bounds"]
        causes[keep] = masks
        if evidence is not None:
            _record_samples(evidence, keep, masks, n, height, low, high, t0, t1, fields, u, v, wind)
    result[keep] = np.where(outside, 3, risk)
    return result


def _record_samples(records, keep, masks, nodes, height, low, high, t0, t1, fields, u, v, wind):
    """Retain values from the exact checks that triggered each cause, never the map background."""
    for code, values in zip(("head", "cross"), wind):
        ids = np.flatnonzero(masks & BITS[code])
        if not ids.size:
            continue
        for i, j in zip(ids, np.argmax(values[ids], axis=1)):
            speed = np.hypot(u[i, j], v[i, j])
            direction = float(np.degrees(np.arctan2(-u[i, j], -v[i, j])) % 360) if speed else None
            records[keep[i]][code] = dict(value=float(values[i, j]), height=float(height[i, j]*250),
                                          direction=direction, speed=float(speed))
    # The categorical decision uses all four bounding corners, not a time average.
    metric = {"temp": "temp_c", "icing": "icing_index", "turbulence": "turbulence_score",
              "cb": "thunder_score", "thunder": "thunder_score", "showers": "conv_mmh",
              "severe": "severe"}
    for code, field in metric.items():
        ids = np.flatnonzero(masks & BITS[code])
        if not ids.size:
            continue
        for ti, level in ((t0, low), (t0, high), (t1, low), (t1, high)):
            indices = ti[ids], nodes[ids], level[ids]
            valid = (fields["cause"][indices] & BITS[code]) != 0
            values = fields[field][indices]
            rank = np.where(valid & np.isfinite(values), -values if code == "temp" else values, -np.inf)
            for i, j, score in zip(ids, np.argmax(rank, axis=1), rank.max(axis=1)):
                if not np.isfinite(score):
                    continue
                dest = records[keep[i]]
                old = dest.get(code)
                if old and score <= (-old["value"] if code == "temp" else old["value"]):
                    continue
                key = ti[i, j], nodes[i, j], level[i, j]
                data = dict(value=float(fields[field][key]))
                if code not in COLUMN:
                    data["height"] = int(level[i, j])*250
                for extra in {"turbulence": ("shear_ms_km",), "icing": ("temp_c", "lwc_gm3"),
                              "thunder": ("precip_mmh",), "cb": ("conv_cloud_pct",),
                              "severe": ("gust_ms", "precip_mmh", "freezing_rain")}.get(code, ()):
                    value = fields[extra][key]
                    if np.isfinite(value):
                        data[extra] = float(value)
                dest[code] = data


@dataclass
class Layer:
    angle: np.ndarray
    level: np.ndarray
    eta: np.ndarray
    yellow: np.ndarray
    moves: np.ndarray
    parent: np.ndarray | None = None
    severity: np.ndarray | None = None
    origin: np.ndarray | None = None


def _advance(layer, ring, edges, fields, times, prefs, corrections, *, report=None, cap=None):
    # Vertically and laterally adjacent samples only. Never turn at radius zero.
    count = edges[0].shape[0]
    step, dh = np.meshgrid([0] if ring == 1 else [0, -1, 1], [0, -1, 1])
    target = layer.level[:, None] + dh.ravel()
    ok = (target >= 1) & (target <= len(LEVELS))
    if prefs.finish:
        ok &= abs(target - prefs.finish//250) <= ring-1
    parent, branch = np.nonzero(ok)
    h = target[parent, branch]
    shift = step.ravel()[branch]
    src = layer.angle[parent]
    angle = (src+shift) % count
    duration = edges[0][src, shift+1]*3.6/prefs.speed
    eta = layer.eta[parent]+duration
    # Share identical transitions between origins, without merging their search labels.
    origins = layer.origin[parent] if layer.origin is not None else None
    indices = np.arange(len(parent))
    inverse = None
    if origins is not None and len(parent) > 1000:
        transition = ((src*21+layer.level[parent])*21+h)*3+shift+1
        # Keep full time precision. Bucket times are for pruning only.
        records = np.stack([transition, layer.eta[parent]], axis=1)
        _, indices, inverse = np.unique(records.view("V16").ravel(), return_index=True, return_inverse=True)


    def check(index, causes=None, evidence=None):
        key = (src[index], shift[index]+1)
        return _check(fields, times, edges[1][key], edges[2][key], layer.eta[parent[index]],
                      duration[index], layer.level[parent[index]], h[index], prefs,
                      **({} if causes is None else {"causes": causes, "evidence": evidence}))
    severity = np.empty(len(indices), np.uint8)
    for i in range(0, len(indices), 4096):
        severity[i:i+4096] = check(indices[i:i+4096])
    if inverse is not None:
        severity = severity[inverse]
    overrides = []
    for (a0, a1, z0, z1, when), value in corrections.items():
        match = ((src == a0) & (angle == a1) & (layer.level[parent] == z0)
                 & (h == z1) & (abs(layer.eta[parent]-when) < 1e-6))
        if isinstance(value, tuple):
            value, bits, *record = value
            overrides.append((match, bits, record[0] if record else {}))
        severity[match] = np.maximum(severity[match], value)
    yellow = layer.yellow[parent]+duration*(severity == 1)
    moves = layer.moves[parent]+abs(shift)+abs(dh.ravel()[branch])
    # Minimize time with medium signals, then time overall, then manoeuvres.
    key = (np.floor(eta/BUCKET_SECONDS).astype(int)*count+angle)*21+h
    if origins is not None:
        key = key*240 + origins
    good = np.flatnonzero(severity < 2)
    order = good[np.lexsort((moves[good], eta[good].round(5), yellow[good].round(5), key[good]))]
    best = order[np.unique(key[order], return_index=True)[1]]
    if report is not None:
        for o in np.unique(origins[severity == 2]):
            report["gaps"].setdefault(int(o), ring)
        failed = np.setdiff1d(np.unique(layer.origin), np.unique(origins[best]))
        if failed.size:
            ix = np.flatnonzero(np.isin(origins, failed))
            masks = np.zeros(len(ix), np.uint32)
            records = [{} for _ in ix]
            for i in range(0, len(ix), 4096):
                check(ix[i:i+4096], masks[i:i+4096], records[i:i+4096])
            for match, bits, record in overrides:
                masks[match[ix]] = bits
                for i in np.flatnonzero(match[ix]):
                    records[i] = record
            for o in failed:
                group = np.flatnonzero(origins[ix] == o)
                report["failed"][int(o)] = (ring, masks[group])
                report.setdefault("evidence", {})[int(o)] = [records[i] for i in group]
        if cap and best.size:
            # Bounded first pass. Any disconnected origin pruned here is retried.
            order = np.lexsort((moves[best], eta[best].round(5), yellow[best].round(5), origins[best]))
            best = best[order]
            ids, first, sizes = np.unique(origins[best], return_index=True, return_counts=True)
            report["pruned"].update(ids[sizes > cap].tolist())
            best = best[np.arange(len(best))-np.repeat(first, sizes) < cap]
    return Layer(angle[best], h[best], eta[best], yellow[best], moves[best], parent[best],
                 severity[best], origins[best] if origins is not None else None), bool(np.any(severity == 2))


def _trace(layers, azimuths, lat, lon, lookup, fields, times, start, prefs, j=None):
    end = layers[-1]
    if j is None:
        j = np.lexsort((end.moves, end.eta.round(5), end.yellow.round(5)))[0]
    trace = []
    for layer in reversed(layers):
        trace.append((layer.angle[j], layer.level[j], layer.eta[j],
                      layer.severity[j] if layer.severity is not None else 0))
        if layer.parent is not None:
            j = layer.parent[j]
    angle, level, elapsed, severity = map(np.array, zip(*reversed(trace)))
    severity[0] = severity[1]
    rings = np.arange(len(layers)-1, -1, -1)
    x, y = lon[angle, rings], lat[angle, rings]
    nodes = lookup[np.rint(y*4).astype(int)+360, np.rint(x*4).astype(int) % 1440]
    t0, t1, f = _brackets(times, elapsed.round(6))
    out = dict(lat=y, lon=x, km=rings*10, azimuth=azimuths[angle], sector=angle//(len(azimuths)//12)+1,
               height=level*250, elapsed=elapsed, severity=severity, start=start, speed=prefs.speed,
               climb=prefs.climb, descent=prefs.descent, terrain_m=fields["terrain_m"][0, nodes, 0],
               t0=times[t0], t1=times[t1])
    for key in ("cloud_pct", "temp_c", "lwc_gm3", "u", "v", "shear_ms_km"):
        out[key] = _mix(fields[key][t0, nodes, 1:], fields[key][t1, nodes, 1:], f[:, None])
    # Keep the original endpoint inputs so that a conservative interval signal
    # can be traced back to a specific GFS time, even as a cloud dissipates.
    for key in ("temp_c", "cloud_pct", "lwc_gm3", "icing", "icing_index", "turbulence"):
        out[key+"_t0"], out[key+"_t1"] = fields[key][t0, nodes, 1:], fields[key][t1, nodes, 1:]
    for key in ("icing", "icing_index", "turbulence"):
        a, b = fields[key][t0, nodes, 1:], fields[key][t1, nodes, 1:]
        out[key] = np.where((a > 0) | (b > 0), np.fmax(a, b), np.maximum(a, b))
    for key in ("ceiling_m", "vis_m", "precip_mmh", "gust_ms", *COLUMN, "fog", "mist", "blizzard"):
        a, b = fields[key][t0, nodes, 0], fields[key][t1, nodes, 0]
        out[key] = (np.minimum if key in ("ceiling_m", "vis_m") else np.maximum)(a, b)
    out["angle_index"] = angle
    return out


def _verify(track, lookup, fields, times, prefs, corrections, *, causes=None, evidence=None):
    """Recheck the winner at <28 m spacing, including jumps between GFS nodes."""
    x, y, h = track["lon"], track["lat"], track["height"]//250
    a, eta = track["angle_index"], track["elapsed"]
    _, nodes, bearing = _samples(x[:-1], y[:-1], x[1:], y[1:], lookup, VERIFY)
    # A small change of the nearest terrain node can move a sloping
    # segment across an AGL boundary between regular samples. Retain
    # the original samples and refine each discontinuity on both sides.
    fractions = VERIFY
    segment, left = np.nonzero(nodes[:, 1:] != nodes[:, :-1])
    if len(segment):
        counts = np.bincount(segment, minlength=len(nodes))
        slot = np.arange(len(left)) - np.repeat(np.cumsum(counts)-counts, counts)
        offsets = np.zeros((len(nodes), counts.max(), 63))
        offsets[segment, slot] = (left[:, None]+np.arange(1, 64)/64)/(len(VERIFY)-1)
        extra = offsets.reshape(len(nodes), -1)
        fractions = np.column_stack([np.broadcast_to(VERIFY[:-1], (len(nodes), len(VERIFY)-1)),
                                     extra, np.ones(len(nodes))])
        _, nodes, bearing = _samples(x[:-1], y[:-1], x[1:], y[1:], lookup, fractions)
    status = _check(fields, times, nodes, bearing, eta[:-1], np.diff(eta), h[:-1], h[1:],
                    prefs, fractions, **({} if causes is None else {"causes": causes, "evidence": evidence}))
    issues = np.flatnonzero(status > track["severity"][1:])
    for i in issues:
        key = (a[i], a[i+1], h[i], h[i+1], eta[i])
        if causes is None:
            corrections[len(x)-1-i][key] = status[i]
        else:
            corrections[len(x)-1-i][key] = (status[i], causes[i], evidence[i] if evidence is not None else {})
    return int(issues.min()) if issues.size else None


def solve(geometry, snapshots, start, prefs, cancel_event=None):
    """Snapshots map seconds after start to profiles in geometry order."""
    if set(prefs.disabled).issuperset({"head", "cross", "temp", "icing", "turbulence", *COLUMN}):
        return None, "Включены только приземные критерии. Нужен хотя бы один высотный критерий."
    if len(snapshots) < 2 or min(snapshots) != 0:
        return None, "Нет двух сроков одного запуска GFS."
    lat, lon, az, lookup, fields, times = _prepare(geometry, snapshots, prefs)
    return _single(lat, lon, az, lookup, fields, times, start, prefs, cancel_event)


def _prepare(geometry, snapshots, prefs):
    times = np.array(sorted(snapshots))
    shape = (-1, prefs.radius//10+1)
    lat, lon, az = (np.array([g[k] for g in geometry]).reshape(shape) for k in ("lat", "lon", "azimuth"))
    positions = {(p[0]["grid_lat"], p[0]["grid_lon"]): i for i, p in enumerate(snapshots[0])}
    lookup = np.full((721, 1440), -1, dtype=np.int32)
    for idx, (y, x) in enumerate(positions):
        lookup[round(y*4)+360, round(x*4) % 1440] = idx
    frames = []
    for t in times:
        cols = [snapshots[t][i] for i in positions.values()]
        if any((col[0]["grid_lat"], col[0]["grid_lon"]) != node for col, node in zip(cols, positions)):
            raise GfsProfileError("Сетки сроков GFS не совпали.")
        frames.append(_frame(cols, prefs))
    fields = {k: np.stack([frame[k] for frame in frames]) for k in frames[0]}
    return lat, lon, az, lookup, fields, times


def _single(lat, lon, az, lookup, fields, times, start, prefs, cancel_event):
    count = len(lat)
    width = count//12
    axes = np.arange(12)*width + width//2
    if prefs.sector:
        axes = axes[[prefs.sector-1]]
    heights = [prefs.start//250] if prefs.start else np.arange(1, 21)
    a, h = (q.ravel() for q in np.meshgrid(axes, heights))
    layers = [Layer(a, h, np.zeros(len(a)), np.zeros(len(a)), np.zeros(len(a), int))]
    uncertain = False
    rings = prefs.radius//10
    corrections = [{} for _ in range(rings+1)]
    for _ in range(5):
        for ring in range(rings+1-len(layers), 0, -1):
            if cancel_event is not None and cancel_event.is_set():
                raise GfsProfileError("Расчёт подлёта отменён.")
            edges = _edges(lon, lat, ring, lookup)
            layer, unknown = _advance(layers[-1], ring, edges, fields, times, prefs, corrections[ring])
            uncertain |= unknown
            if not len(layer.angle):
                reason = ("Есть пробелы в данных или времени." if uncertain
                          else "Проверьте пороги и ограничения высоты.")
                return None, f"Расчёт остановился на участке {ring*10}–{(ring-1)*10} км от центра. {reason}"
            layers.append(layer)
        track = _trace(layers, az[:, 0], lat, lon, lookup, fields, times, start, prefs)
        first = _verify(track, lookup, fields, times, prefs, corrections)
        if first is None:
            return track, ""
        del layers[first+1:]
    return None, "Нет оценки. Повторная проверка не дала результата."


def timed_product(geometry, profiles, run_dt, lead, prefs, progress, cancel_event, *, matrix=False):
    """A missing future field must not be replaced by a frozen forecast."""
    start = run_dt + timedelta(hours=lead)
    run = GfsRun(run_dt.strftime("%Y%m%d"), run_dt.strftime("%H"))
    snapshots = {0: profiles}
    points = [(p["lat"], p["lon"]) for p in geometry]
    hours = forecast_window(lead, prefs.radius, prefs.speed)
    if len(hours) < 2:
        return None, "После +384 ч нет следующего срока GFS."
    for hour in hours[1:]:
        try:
            stamp, cols = fetch_approach(points, hour, progress, run=run, cancel_event=cancel_event)
        except GfsProfileError:
            if cancel_event is not None and cancel_event.is_set():
                raise
            break
        if stamp != run_dt:
            raise GfsProfileError("Смешение запусков GFS недопустимо.")
        snapshots[(hour-lead)*3600] = cols
    if max(snapshots) < prefs.radius*3600/prefs.speed - 1e-6:
        return None, "Недостаточно сроков одного запуска до центра. Показаны статические срезы."
    if progress:
        progress({"stage": "map_done", "message": "Проверяю смену секторов и высоты по времени UTC…"})
    if matrix:
        from approach_matrix import solve_matrix
        return solve_matrix(geometry, snapshots, start, prefs, cancel_event, progress), ""
    return solve(geometry, snapshots, start, prefs, cancel_event)


def time_summary(track, reason):
    if track is None:
        return "⏱ По времени • " + reason
    sectors = track["sector"]
    numbers = " → ".join(f"{s:02}" for s in sectors[np.r_[True, np.diff(sectors) != 0]])
    end = track["start"] + timedelta(seconds=float(track["elapsed"][-1]))
    h = track["height"]
    return (f"⏱ По времени • {track['speed']} км/ч • {track['start']:%H:%M} → {end:%d.%m %H:%M:%S} UTC\n"
            f"Вход по оси • секторы {numbers} • {h[0]} → {h[-1]} м • диапазон {h.min()}–{h.max()} м над землёй\n"
            f"Участков с жёлтым • {int(track['severity'][1:].sum())} из {len(h)-1}")


def time_csv(track):
    stream = StringIO(newline="")
    writer = csv.writer(stream, delimiter=";")
    keys = ("km", "sector", "azimuth", "height", "terrain_m", "severity", "ceiling_m", "vis_m",
            "precip_mmh", "gust_ms", *COLUMN, "fog", "mist", "blizzard")
    layers = ("cloud_pct", "lwc_gm3", "icing", "icing_index", "turbulence", "shear_ms_km", "temp_c", "u", "v")
    layers += tuple(k for k in track if k.endswith(("_t0", "_t1")))
    header = {"icing": "icing_any", "icing_index": "icing_index_max", "turbulence": "turbulence_any",
              "ceiling_m": "ceiling_min_m", "vis_m": "vis_min_m"}
    writer.writerow([header.get(k, k) for k in
                     ("utc", "interval_start_utc", "interval_end_utc", *keys, "level_agl_m", *layers)])
    def cell(value):
        return "" if np.isnan(value) else "clear" if np.isposinf(value) else round(float(value), 6)
    for i, elapsed in enumerate(track["elapsed"]):
        stamps = [(track["start"]+timedelta(seconds=float(t))).isoformat(timespec="seconds")
                  for t in (elapsed, track["t0"][i], track["t1"][i])]
        for j, level in enumerate(LEVELS):
            writer.writerow([*stamps, *(cell(track[k][i]) for k in keys), level,
                             *(cell(track[k][i, j]) for k in layers)])
    return stream.getvalue().encode("utf-8-sig")
