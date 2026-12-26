"""One diagnostic per starting axis and height, sharing GFS fields and geodesics."""
from __future__ import annotations

from collections import Counter
from datetime import timedelta
import csv
from io import StringIO

import numpy as np

from approach_sectors import COLUMN
from approach_time import (BITS, CAUSES, Layer, _advance, _edges, _prepare, _trace, _verify)
from gfs_core import GfsProfileError

LABEL = {"clear": "До центра без срабатываний", "yellow": "До центра с жёлтыми участками",
         "blocked": "Путь не найден", "unknown": "Нет оценки"}
CODES = {
    "head": ("Встр", "Встречный ветер"), "cross": ("Бок", "Боковой ветер"),
    "temp": ("Т", "Низкая температура"), "ceiling": ("ВНГО", "Нижняя граница облаков"),
    "icing": ("Лёд", "Обледенение"), "turbulence": ("Блт", "Болтанка"),
    "cb": ("Cb", "Кучево-дождевые облака"), "thunder": ("Г", "Гроза"),
    "severe": ("ОЯ", "Опасное явление"), "showers": ("Лв", "Ливень"),
    "fog": ("Тм", "Туман"), "mist": ("Д", "Дымка"), "blizzard": ("М", "Метель"),
    "vertical": ("↕", "Набор / снижение"), "bounds": ("Выс", "Вне 250–5000 м"),
    "finish": ("Ц", "Высота в центре"), "missing": ("?", "Не хватает данных"),
    "limit": ("Нп", "Проверка не завершена"),
}


def interval_code(row):
    # The most frequent cause on the entire path may differ from the first one.
    return row.get("first_code", row["code"])


def cause_text(row, prefs=None):
    code = interval_code(row)
    if row["status"] == "unknown":
        return row["reason"] or CODES.get(code, ("", ""))[1]
    name = CODES.get(code, ("", row["reason"]))[1]
    if code == "ceiling":
        name = "ВНГО в центре"
    if prefs is None or code not in ("head", "cross", "ceiling", "temp"):
        return name
    low, high = getattr(prefs, code)
    unit = {"ceiling": "м", "temp": "°C"}.get(code, "м/с")
    if row["status"] == "yellow":
        limit = f"{low:g}…{high:g}"
    else:
        limit = f"> {high:g}" if code in ("head", "cross") else f"< {low:g}"
    return f"{name} {limit.replace('.', ',')} {unit}"


def detail(row, prefs=None):
    km = row["km"]
    cause = cause_text(row, prefs)
    if km is None:
        return cause
    label = {"yellow": "Первый жёлтый участок", "blocked": "Остановка",
             "unknown": "Участок"}[row["status"]]
    return f"{label} {km+10}–{km} км от центра · {cause}"


def _row(origin, status, code="", reason="", km=None, track=None):
    return dict(sector=int(origin)//20+1, height=(int(origin)%20+1)*250, status=status,
                code=code, reason=reason, km=km, track=track, selected=False, focus=False)


def _score(row):
    tr = row["track"]
    if tr is None:
        return (2 if row["status"] == "unknown" else 3, row["km"] if row["km"] is not None else float("inf"), row["height"])
    yellow = np.diff(tr["elapsed"]) @ tr["severity"][1:]
    return (0 if not yellow else 1, round(yellow, 5), round(tr["elapsed"][-1], 5),
            np.count_nonzero(np.diff(tr["height"])) + np.count_nonzero(np.diff(tr["azimuth"])))


def _select(rows, prefs):
    # Operator preferences do not remove the other axes/heights from the comparison.
    for group in range(12):
        choices = rows[group*20:group*20+20]
        chosen = min(choices, key=_score)
        chosen["selected"] = True
    eligible = [r for r in rows if (not prefs.sector or r["sector"] == prefs.sector)
                and (not prefs.start or r["height"] == prefs.start)]
    min(eligible, key=_score)["focus"] = True
    return rows


def unavailable(prefs, reason):
    return _select([_row(i, "unknown", "missing", reason) for i in range(240)], prefs)


def _reasons(masks):
    """Rank distinct causes by number of affected transitions, not point count."""
    counts = {key: np.count_nonzero(masks & bit) for key, bit in BITS.items()}
    keys = sorted((key for key in counts if counts[key]), key=lambda k: -counts[k])
    return (keys[0] if keys else "", ", ".join(CAUSES[key] for key in keys))


def _failure(origin, report):
    ring, masks = report["failed"][origin]
    km = (ring-1)*10
    if not len(masks):
        return _row(origin, "blocked", "finish", "Высота в центре недостижима с шагом 250 м", km)
    if origin in report["gaps"]:
        gap = report["gaps"][origin]
        return _row(origin, "unknown", "missing", "Не хватает данных GFS", (gap-1)*10)
    code, reason = _reasons(masks)
    if not code:
        return _row(origin, "unknown", "limit", "Не удалось определить причину остановки", km)
    return _row(origin, "blocked", code, reason, km)


def _pass(ids, prepared, edges, start, prefs, cancel_event, corrections, cap, progress):
    lat, lon, az, lookup, fields, times = prepared
    width = len(lat)//12
    origins = np.asarray(ids, dtype=int)
    zeros = np.zeros(len(ids))
    layers = [Layer(origins//20*width+width//2, origins%20+1, zeros, zeros, zeros, origin=origins)]
    report = dict(failed={}, gaps={}, pruned=set())
    for ring in range(len(edges)-1, 0, -1):
        if cancel_event is not None and cancel_event.is_set():
            raise GfsProfileError("Расчёт подлёта отменён.")
        if progress and cap and ring % 5 == 0:
            progress({"stage": "map_done", "message": f"12 секторов × 20 высот • проверяю кольцо {ring*10} км…"})
        nxt, _ = _advance(layers[-1], ring, edges[ring], fields, times, prefs, corrections[ring],
                          report=report, cap=cap)
        layers.append(nxt)
        if not nxt.origin.size:
            break

    retry = set()
    results = {}
    for origin in report["failed"]:
        if origin in report["pruned"]:
            retry.add(origin)
        else:
            results[origin] = _failure(origin, report)
    last = layers[-1]
    order = np.lexsort((last.moves, last.eta.round(5), last.yellow.round(5), last.origin))
    for j in order[np.unique(last.origin[order], return_index=True)[1]]:
        if cancel_event is not None and cancel_event.is_set():
            raise GfsProfileError("Расчёт подлёта отменён.")
        origin = int(last.origin[j])
        # A limited search can prove that a signal-free connection exists.
        # It cannot establish that intermediate signals are necessary.
        if origin in report["pruned"] and last.yellow[j] > 0:
            retry.add(origin)
            continue
        track = _trace(layers, az[:, 0], lat, lon, lookup, fields, times, start, prefs, j)
        masks = np.zeros(len(edges)-1, np.uint32)
        if _verify(track, lookup, fields, times, prefs, corrections, causes=masks) is not None:
            retry.add(origin)
            continue
        yellow = np.flatnonzero(track["severity"][1:] == 1)
        if len(yellow):
            code, reason = _reasons(masks[yellow])
            km = int(track["km"][yellow[0]+1])
            results[origin] = _row(origin, "yellow", code, reason, km, track)
            results[origin]["first_code"] = _reasons(masks[yellow[:1]])[0]
        else:
            results[origin] = _row(origin, "clear", track=track)
    return results, sorted(retry)


def solve_matrix(geometry, snapshots, start, prefs, cancel_event=None, progress=None):
    """Evaluate 240 independent starts. A shared weather frame never merges starts."""
    if set(prefs.disabled).issuperset({"head", "cross", "temp", "icing", "turbulence", *COLUMN}):
        return unavailable(prefs, "Включены только приземные критерии")
    if len(snapshots) < 2 or min(snapshots) != 0:
        return unavailable(prefs, "Нет двух сроков одного запуска GFS")
    prepared = _prepare(geometry, snapshots, prefs)
    lat, lon, _, lookup, _, _ = prepared
    edges = [None]
    for ring in range(1, prefs.radius//10+1):
        if cancel_event is not None and cancel_event.is_set():
            raise GfsProfileError("Расчёт подлёта отменён.")
        edges.append(_edges(lon, lat, ring, lookup))
    corrections = [{} for _ in edges]
    results, retry = _pass(range(240), prepared, edges, start, prefs, cancel_event, corrections, 24, progress)
    for attempt in range(5):
        if not retry:
            break
        pending, retry = retry, []
        for i in range(0, len(pending), 12):
            if progress and i % 24 == 0:
                progress({"stage": "map_done", "message": f"Проверка {attempt+1} • осталось {len(pending)-i} из 240"})
            found, again = _pass(pending[i:i+12], prepared, edges, start, prefs, cancel_event,
                                 corrections, None, None)
            results.update(found)
            retry.extend(again)
    for origin in retry:
        results[origin] = _row(origin, "unknown", "limit", "Повторная проверка не дала результата")
    return _select([results[i] for i in range(240)], prefs)


def _height_ranges(heights):
    """Compress contiguous sampled heights only. Never bridge a failed or missing level."""
    spans = []
    for height in sorted(heights):
        if spans and spans[-1][1] + 250 == height:
            spans[-1][1] = height
        else:
            spans.append([height, height])
    return ", ".join(str(a) if a == b else f"{a}–{b}" for a, b in spans)


def matrix_summary(rows, prefs):
    counts = Counter(r["status"] for r in rows)
    total = counts["clear"] + counts["yellow"]
    lines = [f"До центра — {total} из {len(rows)} вариантов при {prefs.speed} км/ч",
             f"Без срабатываний — {counts['clear']} · с жёлтыми участками — {counts['yellow']}",
             f"Путь не найден — {counts['blocked']} · нет оценки — {counts['unknown']}"]
    if counts["unknown"] == len(rows) and len({r["reason"] for r in rows}) == 1:
        return "\n".join([*lines, rows[0]["reason"]])
    hits = {}
    for r in rows:
        if r["track"] is not None:
            hits.setdefault(r["sector"], []).append(r["height"])
    if hits:
        lines.append("\nПуть до центра · высоты входа с шагом 250 м")
        for sector, heights in hits.items():
            lines.append(f"№{sector:02} · {(sector-1)*30:03}° — {_height_ranges(heights)} м")
    blocked = Counter(r["code"] for r in rows if r["status"] == "blocked" and r["code"])
    if blocked:
        code, n = blocked.most_common(1)[0]
        lines.append(f"\nПричина остановки в {n} из {counts['blocked']} случаев — {CAUSES[code]}")
    focus = next((r for r in rows if r["focus"]), None)
    if focus:
        lines.append(f"\n№{focus['sector']:02} · {(focus['sector']-1)*30:03}° · вход {focus['height']} м")
        lines.append(LABEL[focus["status"]])
        if info := detail(focus, prefs):
            lines.append(info)
    return "\n".join(lines)


def matrix_csv(rows, start, prefs):
    stream = StringIO(newline="")
    writer = csv.writer(stream, delimiter=";")
    writer.writerow(["start_utc", "speed_kmh", "sector", "axis_deg", "start_agl_m", "status", "code",
                     "reason", "interval_outer_km", "interval_inner_km", "selected", "focus",
                     "finish_agl_m", "min_agl_m", "max_agl_m", "duration_s", "arrival_utc",
                     "yellow_segments", "yellow_s", "sectors", "interval_code", "detail"])
    for r in rows:
        tr, km = r["track"], r["km"]
        info = [""] * 8
        if tr is not None:
            h, s, sec = tr["height"], tr["sector"], float(tr["elapsed"][-1])
            info = [h[-1], min(h), max(h), round(sec, 3), (start+timedelta(seconds=sec)).isoformat(),
                    int(tr["severity"][1:].sum()), round(np.diff(tr["elapsed"]) @ tr["severity"][1:], 3),
                    " → ".join(f"{k:02}" for k in s[np.r_[True, np.diff(s) != 0]])]
        writer.writerow([start.isoformat(), prefs.speed, r["sector"], (r["sector"]-1)*30, r["height"],
                         LABEL[r["status"]], r["code"], r["reason"], "" if km is None else km+10,
                         "" if km is None else km, int(r["selected"]), int(r["focus"]), *info,
                         interval_code(r), detail(r, prefs)])
    return stream.getvalue().encode("utf-8-sig")
