"""One route-weather request and product for all messenger transports."""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from gfs_core import GfsRun
from forecast_presentation import forecast_run_label, forecast_valid_range_label
from .contracts import CommonProductResult, ProductAttachment, ProgressEvent

# Append new modes: the first six indices are persisted in existing callbacks.
LAYERS = {"clouds": "☁️ Облачность", "precip": "🌧 Осадки", "icing": "❄️ Обледенение",
          "thunder": "⛈ Условия грозы", "wind": "💨 Сильный ветер", "all": "🗂 Все пять слоёв",
          "hazards": "🌦 Осадки и АЯ"}


def normalize_route_map_params(params=None):
    from route_weather_config import normalize_route_map_params as normalize
    return normalize(params)


@dataclass(frozen=True)
class RouteMapInput:
    origin_query: str
    destination_query: str
    params: dict[str, Any]
    run: GfsRun | None = None


def parse_route_map_input(text: str) -> RouteMapInput:
    raw = str(text or "").strip()
    params, run, seen = {}, None, set()
    allowed = {"from", "to", "step", "corridor", "context", "level", "wind", "wind_field", "mode", "layer", "run"}
    for match in list(re.finditer(r"\b([a-z_]+)=([^\s]+)", raw, re.I))[::-1]:
        key, value = match.group(1).lower(), match.group(2)
        if key not in allowed:
            raise ValueError(f"Неизвестный параметр {key}")
        if key in seen:
            raise ValueError(f"Параметр {key} указан несколько раз")
        seen.add(key)
        if key == "run":
            found = re.fullmatch(r"(\d{8})[/-](00|06|12|18)", value)
            if not found:
                raise ValueError("Цикл задаётся как run=20261210/00")
            run = GfsRun(*found.groups())
            try:
                run.run_datetime_utc
            except ValueError as exc:
                raise ValueError("Проверьте дату расчёта в run=ГГГГММДД/ЧЧ") from exc
        else:
            params[key] = value
        raw = raw[:match.start()] + raw[match.end():]
    lead = re.search(r"(?:^|\s)\+(\d{1,3})(?=\s|$)", raw)
    if lead:
        if any(key in params for key in ("from", "to")):
            raise ValueError("Выберите один срок +24 или диапазон from=24 to=48")
        params.update({"from": int(lead.group(1)), "to": int(lead.group(1)), "mode": "single"})
        raw = raw[:lead.start()] + raw[lead.end():]
        if re.search(r"(?:^|\s)\+\d+(?=\s|$)", raw):
            raise ValueError("Укажите один срок +24 или диапазон from=24 to=48")
    parts = [p.strip() for p in re.split(r"\s*(?:->|→|=>|\|)\s*", raw)]
    if len(parts) != 2 or not all(parts):
        raise ValueError("Введите начало и конец через →, например Москва → Тула")
    return RouteMapInput(parts[0], parts[1], normalize_route_map_params(params), run)


def route_map_repeat_command(origin, destination, params, run=None):
    p = normalize_route_map_params(params)
    timing = f"from={p['from']} to={p['to']} step={p['step']}"
    request = (f"/route_map {origin.lat:.4f} {origin.lon:.4f} -> {destination.lat:.4f} {destination.lon:.4f} "
               f"{timing} layer={p['layer']} mode={p['mode']} corridor={p['corridor']} context={p['context']} "
               f"level={p['level']} wind={p['wind']:g} wind_field={p['wind_field']}")
    return request + (f" run={run.date}/{run.cycle}" if run else "")


def _cleanup_paths(paths):
    """Remove exported files and only empty private render directories."""
    parents = set()
    for path in paths:
        path = Path(path)
        parents.add(path.parent)
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
    for parent in parents:
        if parent.name.startswith("route_"):
            try:
                parent.rmdir()
            except OSError:
                pass


def cleanup_route_map_result(result):
    _cleanup_paths(attachment.path for attachment in result.attachments)


def build_route_map_product_result(origin, destination, params=None, run=None, *, progress_callback=None,
                                   cancel_event=None, data_builder=None, renderer=None):
    if data_builder is None:
        from route_weather import build_route_weather
        data_builder = build_route_weather
    if renderer is None:
        from route_weather_render import write_route_weather_outputs
        renderer = write_route_weather_outputs
    p = normalize_route_map_params(params)
    def emit(event):
        if progress_callback:
            if isinstance(event, ProgressEvent):
                progress_callback(event)
            else:
                progress_callback(ProgressEvent(str(event.get("stage", "progress")), str(event.get("message", "")),
                    current=event.get("current", event.get("index")), total=event.get("total"), data=dict(event)))
    data = data_builder(origin, destination, p, run=run, progress_callback=emit, cancel_event=cancel_event)
    outputs = []
    try:
        outputs = renderer(data, progress_callback=emit, cancel_event=cancel_event)
        if cancel_event is not None and cancel_event.is_set():
            raise ValueError("Расчёт карты остановлен")
        frames = data.frames
        title = LAYERS[p["layer"]]
        count_label = "Один срок" if len(frames) == 1 else f"{len(frames)} кадров · шаг до {p['step']} ч"
        summary = (f"🗺️ Погода по маршруту · {title}\n{origin.label} → {destination.label}\n"
                   f"{forecast_run_label(data.run)}\n"
                   f"{forecast_valid_range_label(frames[0].valid_time_utc, frames[-1].valid_time_utc)}\n"
                   f"{count_label} · маршрут {data.distance_km:.0f} км\n"
                   f"Охват карты — {p['context']} км вокруг маршрута\n"
                   f"Коридор оценки — по {p['corridor']} км с каждой стороны\n")
        if p["layer"] in {"icing", "all", "hazards"}:
            summary += f"Обледенение на уровне {p['level']} гПа\n"
        if p["layer"] in {"wind", "all", "hazards"}:
            field = "Порывы у земли" if p["wind_field"] == "gust" else "Ветер на 10 м"
            summary += f"{field} от {p['wind']:g} м/с\n"
        from weather_map_timing import route_signal_timings, timing_summary
        timing = route_signal_timings(data)
        summary += timing_summary(timing, "Первый сигнал в коридоре по срокам прогноза:")
        summary += "\nСравниваются кадры; время уточняется в пределах шага прогноза.\nGFS 0,25° • модель, не наблюдение"
        attachments = [ProductAttachment(kind, Path(path), Path(path).name,
                       f"{title} · {origin.label} → {destination.label}", mime) for kind, path, mime in outputs]
        return CommonProductResult("route_map", summary, attachments,
            {"model": "GFS 0.25", "source": "NOMADS GRIB Filter", "run_date": data.run.date,
             "run_cycle": data.run.cycle, "request": dict(data.request), "frame_count": len(frames),
             "bbox": list(data.bbox), "distance_km": float(data.distance_km), "signal_timing": timing},
            route_map_repeat_command(origin, destination, p, data.run))
    except BaseException:
        _cleanup_paths(path for _, path, _ in outputs)
        raise
