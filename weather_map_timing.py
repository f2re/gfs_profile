"""First forecast signals at a target, shared by point and route maps.

These are discrete model samples, not object tracking or an advection estimate.
The overview extent never changes the target used for the timing assessment.
"""
from __future__ import annotations

import numpy as np


def region_signal_state(signal, known, region):
    """Positive evidence survives partial coverage; absence requires every target node."""
    signal, known, region = (np.asarray(a, dtype=bool) for a in (signal, known, region))
    if signal.shape != known.shape or known.shape != region.shape:
        raise ValueError("Маски сигнала и области оценки имеют разные размеры")
    if not region.any():
        return None
    if np.any(signal & known & region):
        return True
    return False if np.all(known[region]) else None


def first_signal_timing(times, states, *, unavailable_reasons=None):
    """Describe the first positive sampled time without bridging unknown data."""
    times, states = list(times), list(states)
    if not times or len(times) != len(states):
        raise ValueError("Для каждого срока нужно состояние сигнала")
    if any(b <= a for a, b in zip(times, times[1:])):
        raise ValueError("Сроки оценки должны возрастать")
    if any(value is not None and not isinstance(value, (bool, np.bool_)) for value in states):
        raise ValueError("Состояние сигнала должно быть да, нет или неизвестно")
    states = [None if value is None else bool(value) for value in states]
    reasons = list(unavailable_reasons) if unavailable_reasons is not None else ["missing"]*len(states)
    if len(reasons) != len(states):
        raise ValueError("Для каждого срока нужна причина недоступности оценки")
    first = next((i for i, value in enumerate(states) if value is True), None)
    unknown_before = first is not None and any(value is None for value in states[:first])
    causes = {reasons[i] for i, value in enumerate(states[:first]) if value is None}
    unavailable = ("уровень под землёй" if causes == {"below_ground"} else
                   "есть пропуски и сроки с уровнем под землёй" if "below_ground" in causes else "есть пропуски данных")
    previous = None
    stamp = lambda index: times[index].strftime("%d.%m %H:%M")
    if first == 0:
        status, text = "present_at_start", f"есть в первом кадре · {stamp(0)} UTC"
    elif first is not None and not unknown_before:
        previous = first-1
        status = "between_frames"
        text = f"нет на {stamp(previous)} → есть на {stamp(first)} UTC"
    elif first is not None:
        status = "first_detected"
        text = f"первый доступный сигнал {stamp(first)} UTC; раньше {unavailable}"
    elif all(value is None for value in states) and causes == {"below_ground"}:
        status = "below_ground"
        text = "выбранный уровень под землёй на всех выбранных сроках"
    elif any(value is None for value in states):
        status = "unknown"
        text = "время не определено: " + unavailable
    else:
        status = "not_detected"
        text = "на выбранных сроках сигнал не найден"
    return {"status": status, "text": text, "first_index": first,
            "first_valid_utc": times[first].isoformat() if first is not None else None,
            "previous_valid_utc": times[previous].isoformat() if previous is not None else None,
            "unknown_before": unknown_before, "states": states,
            "unavailable_reasons": [reasons[i] if value is None else None for i, value in enumerate(states)]}


def route_signal_timings(data):
    """Use the existing diagnostic fields and the explicit route assessment corridor."""
    from route_weather_render import layer_arrays

    labels = {"precip": "Осадки ≥0,1 мм/ч", "thunder": "Условия грозы",
              "icing": f"Обледенение · {data.request['level']} гПа",
              "wind": ("Порывы" if data.request.get("wind_field") == "gust" else "Ветер на 10 м")
                      + f" ≥{data.request['wind']:g} м/с"}
    rows = []
    selected = data.request["layer"]
    wanted = tuple(labels) if selected in {"all", "hazards"} else ("precip", "wind") if selected == "clouds" else (selected,)
    for layer in wanted:
        label = labels[layer]
        states, reasons = [], []
        for frame in data.frames:
            values, visible, region, ground, unknown, partial, conflict = layer_arrays(frame, data.request, layer)
            reasons.append("below_ground" if layer == "icing" and region.any() and np.all(ground[region]) else "missing")
            region = region & ~ground
            known = ~np.ma.getmaskarray(visible)
            if layer == "precip":
                signal = values >= .1
            elif layer == "wind":
                signal = values >= data.request["wind"]
            else:
                signal = values > 0
            # The bounded thunder diagnostic already proves both 0 and 1 even
            # with partial inputs. Only unresolved states are NaN. Icing's
            # partial flag does not provide that negative-evidence guarantee.
            if layer == "icing":
                known &= ~partial | signal
            states.append(region_signal_state(signal, known, region))
        rows.append({"id": layer, "label": label,
                     **first_signal_timing([f.valid_time_utc for f in data.frames], states, unavailable_reasons=reasons)})
    return rows


def point_signal_timings(frames):
    """Sample one nearest GFS node, independent of the regional overview radius."""
    from composite_map_meteorology import MAP_ACTIVE_PRECIP_RATE_MMH
    from route_weather_io import thunder_signal

    first = frames[0]
    distances = np.asarray(first["dist"], dtype=float)
    available = np.isfinite(distances) & np.asarray(first["mask"], dtype=bool)
    if not available.any():
        raise ValueError("В области карты нет ближайшего узла GFS")
    node = np.unravel_index(np.argmin(np.where(available, distances, np.inf)), distances.shape)
    samples = {"precip": [], "thunder": [], "visibility": []}
    labels = {"precip": "Осадки ≥0,1 мм/ч", "thunder": "Условия грозы", "visibility": "Видимость <1 км"}
    for frame in frames:
        def field(key):
            raw = frame.get(key)
            if raw is None:
                return np.array([[np.nan]])
            values = np.asarray(raw, dtype=float)
            if values.shape != distances.shape:
                raise ValueError("Поле карты и сетка оценки имеют разные размеры")
            return np.array([[values[node]]])
        rate, visibility = field("precip_rate_mmh"), field("visibility")
        signal, partial = thunder_signal(field("cape"), field("cin"), field("convective_precip"),
            field("convective_cloud"), field("convective_rate_mmh"), rate,
            frame.get("convective_precip_interval_hours"))
        values = {"precip": (rate >= MAP_ACTIVE_PRECIP_RATE_MMH, np.isfinite(rate) & (rate >= 0)),
                  "thunder": (signal > 0, np.isfinite(signal)),
                  "visibility": (visibility < 1, np.isfinite(visibility) & (visibility >= 0))}
        for layer, (positive, known) in values.items():
            samples[layer].append(region_signal_state(positive, known, np.ones((1, 1), dtype=bool)))
    rows = [{"id": layer, "label": labels[layer],
             **first_signal_timing([f["valid_time"] for f in frames], states)}
            for layer, states in samples.items()]
    return {"grid_lat": float(np.asarray(first["lat"])[node]),
            "grid_lon": float(np.asarray(first["lon"])[node]),
            "grid_distance_km": float(distances[node]), "rows": rows}


def timing_summary(rows, title):
    return title + "\n" + "\n".join(f"• {row['label']}: {row['text']}" for row in rows)
