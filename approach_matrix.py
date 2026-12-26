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
    "temp": ("Т", "Низкая температура"),
    "icing": ("Лёд", "Обледенение"), "turbulence": ("Блт", "Болтанка"),
    "cb": ("Cb", "Кучево-дождевые облака"), "thunder": ("Г", "Гроза"),
    "showers": ("Лв", "Ливень"),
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
    if prefs is None or code not in ("head", "cross", "temp"):
        return name
    low, high = getattr(prefs, code)
    unit = "°C" if code == "temp" else "м/с"
    if row["status"] == "yellow":
        limit = f"{low:g}…{high:g}"
    else:
        limit = f"> {high:g}" if code in ("head", "cross") else f"< {low:g}"
    return f"{name} {limit.replace('.', ',')} {unit}"


def sector_direction(sector):
    """Cardinal/intercardinal bearing of the entry point as seen from the centre."""
    return ("С", "ССВ", "ВСВ", "В", "ВЮВ", "ЮЮВ", "Ю", "ЮЮЗ", "ЗЮЗ", "З", "ЗСЗ", "ССЗ")[sector-1]


def _num(value, digits=1):
    text = f"{value:.{digits}f}".rstrip("0").rstrip(".")
    if value and float(text) == 0:
        text = f"{value:.3g}"
    return text.replace(".", ",")


def evidence_lines(row, prefs=None):
    """Value, governing threshold and location from the same sampled transition."""
    code, sample = interval_code(row), row.get("sample", {})
    if row["status"] == "clear":
        return "", ""
    if row["status"] == "unknown":
        return cause_text(row, prefs), ""
    if code == "finish" and prefs and prefs.finish:
        return f"В центре требуется {prefs.finish} м", "До центра не хватает шагов по 250 м"
    if not sample or not prefs:
        return cause_text(row, prefs), ""
    value = sample["value"]
    h = sample.get("height")
    level = f"{h:.0f} м" if h is not None else "Весь столб"
    if code in ("head", "cross", "temp"):
        low, high = getattr(prefs, code)
        unit = "°C" if code == "temp" else "м/с"
        warn = row["status"] == "yellow"
        bound = low if code == "temp" else high
        threshold = f"диапазон {_num(low, 3)}…{_num(high, 3)}" if warn else f"порог {_num(bound, 3)}"
        shown = _num(value, 2)
        if not warn and float(shown.replace(",", ".")) == bound:
            shown = ("< " if code == "temp" else "> ") + _num(bound, 3)
        name = "Температура" if code == "temp" else CODES[code][1]
        quality = "В диапазоне" if warn else "Ниже порога" if code == "temp" else "Выше порога"
        where = f"{quality} · {level}"
        if sample.get("direction") is not None:
            where += f" · ветер от {round(sample['direction'])%360:03}° · {_num(sample['speed'])} м/с"
        return f"{name} {shown} {unit} · {threshold} {unit}", where
    if code == "turbulence":
        layer = f"{10 if h == 250 else h-250}–{h} м"
        shear = sample.get("shear_ms_km")
        extra = f" · сдвиг {_num(shear)} м/с на км" if shear is not None else ""
        return f"Болтанка · индекс {value:g} из 3 · порог 2", f"Слой {layer}{extra}"
    if code == "icing":
        extra = f" · {_num(sample['temp_c'])} °C" if "temp_c" in sample else ""
        return f"Обледенение · SFIP {_num(value)} из 100 · порог > 0", f"В облаке · {level}{extra}"
    if code == "bounds":
        return f"Высота {_num(value, 2)} м · границы 250–5000 м", "Выход за пределы слоя над рельефом"
    if code == "vertical":
        name, limit = ("Набор", prefs.climb) if value > 0 else ("Снижение", prefs.descent)
        return f"{name} {_num(abs(value), 2)} м/с · предел {_num(limit, 3)} м/с", f"Требуемая скорость выше заданной · с {level}"
    if code == "showers":
        return f"Ливень · {_num(value, 2)} мм/ч · порог 0,1 мм/ч", "Конвективные осадки · весь столб"
    if code in ("cb", "thunder"):
        name, threshold = ("Кучево-дождевые облака", 2) if code == "cb" else ("Гроза", 3)
        extra = (f"облачность {_num(sample['conv_cloud_pct'])} %" if code == "cb" and "conv_cloud_pct" in sample
                 else f"осадки {_num(sample['precip_mmh'])} мм/ч" if "precip_mmh" in sample else "конвекция")
        return f"{name} · балл {value:g} · порог {threshold}", f"Весь столб · {extra}"
    return cause_text(row, prefs), ""


def _sample_for(code, records):
    # The most frequent cause can affect many attempted edges. Report its most
    # pronounced sample and retain the accompanying direction/height unchanged.
    choices = [r[code] for r in records if code in r]
    def score(sample):
        v = sample["value"]
        if code == "temp":
            return -v
        if code == "bounds":
            return max(250-v, v-5000)
        return abs(v)
    return max(choices, key=score, default={})


def detail(row, prefs=None):
    km = row["km"]
    cause = " · ".join(filter(None, evidence_lines(row, prefs)))
    if km is None:
        return cause
    label = {"yellow": "Первый жёлтый участок", "blocked": "Остановка",
             "unknown": "Участок"}[row["status"]]
    if row.get("attempts") and row.get("sample"):
        code = interval_code(row)
        extent = "Минимум" if code == "temp" else "Максимум"
        if code in ("bounds", "vertical"):
            extent = "Наибольшее отклонение" if code == "bounds" else "Максимум по модулю"
        cause = f"{cause} · {extent} по критерию. Срабатываний {row['affected']} из {row['attempts']} переходов"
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
    row = _row(origin, "blocked", code, reason, km)
    row["sample"] = _sample_for(code, report.get("evidence", {}).get(origin, ()))
    row["affected"] = int(np.count_nonzero(masks & BITS[code]))
    row["attempts"] = len(masks)
    return row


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
        records = [{} for _ in masks]
        if _verify(track, lookup, fields, times, prefs, corrections, causes=masks, evidence=records) is not None:
            retry.add(origin)
            continue
        yellow = np.flatnonzero(track["severity"][1:] == 1)
        if len(yellow):
            code, reason = _reasons(masks[yellow])
            km = int(track["km"][yellow[0]+1])
            results[origin] = _row(origin, "yellow", code, reason, km, track)
            first = _reasons(masks[yellow[:1]])[0]
            results[origin]["first_code"] = first
            results[origin]["sample"] = records[yellow[0]].get(first, {})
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


def rank_directions(rows):
    """Count starting heights, keeping unassessed cases separate from failed ones."""
    counts = {}
    examples = {}
    for row in rows:
        sector = int(row["sector"])
        counts.setdefault(sector, Counter())[row["status"]] += 1
        if row["selected"]:
            examples[sector] = int(row["height"])
    result = [dict(sector=s, height=examples[s], clear=c["clear"],
                   total=c["clear"] + c["yellow"], unknown=c["unknown"])
              for s, c in counts.items() if s in examples]
    return sorted(result, key=lambda item: (-item["clear"], -item["total"], item["sector"]))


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
        lines.append("\nВысоты входа · без срабатываний / всего до центра")
        for entry in rank_directions(rows):
            sector = entry["sector"]
            if sector not in hits:
                continue
            lines.append(f"№{sector:02} · {sector_direction(sector)} {(sector-1)*30:03}° — "
                         f"{_height_ranges(hits[sector])} м · {entry['clear']}/{entry['total']}")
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
                     "yellow_segments", "yellow_s", "sectors", "interval_code", "detail",
                     "entry_direction", "interval_value", "sample_agl_m", "wind_from_deg",
                     "wind_ms", "affected_transitions", "checked_transitions"])
    for r in rows:
        tr, km = r["track"], r["km"]
        info = [""] * 8
        if tr is not None:
            h, s, sec = tr["height"], tr["sector"], float(tr["elapsed"][-1])
            info = [h[-1], min(h), max(h), round(sec, 3), (start+timedelta(seconds=sec)).isoformat(),
                    int(tr["severity"][1:].sum()), round(np.diff(tr["elapsed"]) @ tr["severity"][1:], 3),
                    " → ".join(f"{k:02}" for k in s[np.r_[True, np.diff(s) != 0]])]
        sample = r.get("sample", {})
        writer.writerow([start.isoformat(), prefs.speed, r["sector"], (r["sector"]-1)*30, r["height"],
                         LABEL[r["status"]], r["code"], r["reason"], "" if km is None else km+10,
                         "" if km is None else km, int(r["selected"]), int(r["focus"]), *info,
                         interval_code(r), detail(r, prefs), sector_direction(r["sector"]),
                         *(sample.get(k, "") for k in ("value", "height", "direction", "speed")),
                         r.get("affected", ""), r.get("attempts", "")])
    return stream.getvalue().encode("utf-8-sig")
