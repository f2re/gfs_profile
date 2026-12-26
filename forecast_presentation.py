"""Shared human-readable weather and forecast context; no meteorological calculations.

Internal weather codes and CSV fields remain stable. Russian labels belong to
this presentation boundary so images and every messenger use the same meaning.
"""
from __future__ import annotations

import math
from dataclasses import fields, is_dataclass, replace
from datetime import datetime, timedelta, timezone


_PHENOMENA = {
    "RA": "дождь", "R": "дождь",
    "SN": "снег", "S": "снег",
    "RASN": "дождь со снегом", "R/S": "дождь со снегом", "S/R": "дождь со снегом",
    "FZRA": "переохлаждённый дождь", "FZ": "переохлаждённый дождь",
    "IP": "ледяная крупа",
    "UP": "осадки неуточнённого вида",
    "TSRA": "гроза с дождём", "TSSN": "гроза со снегом", "TS": "гроза",
    # This project's FG diagnosis only tests VIS < 1 km. It does not establish fog.
    "FG": "видимость <1 км", "BR": "дымка",
}
_COMPACT = {
    "дождь со снегом": "дождь\nсо снегом",
    "переохлаждённый дождь": "переохла-\nждённый\nдождь",
    "ледяная крупа": "ледяная\nкрупа",
    "осадки неуточнённого вида": "осадки\nвид не\nуточнён",
    "гроза с дождём": "гроза\nс дождём",
    "гроза со снегом": "гроза\nсо снегом",
    "видимость <1 км": "видно\n<1 км",
    "нет сигнала": "нет\nсигнала",
    "нет данных": "нет\nданных",
    "не распознано": "не\nраспознано",
}


def phenomenon_label(code: str | None, *, compact: bool = False) -> str:
    """Translate a diagnostic code without inventing an observed phenomenon.

    A dash means the classifier did not produce a signal, not that conditions
    are safe or that every input is available. ``None`` means unavailable.
    """
    if code is None:
        label = "нет данных"
    else:
        key = str(code).strip().upper()
        if key in {"", "—", "-"}:
            label = "нет сигнала"
        elif key in _PHENOMENA:
            label = _PHENOMENA[key]
        elif "/" in key and all(part in _PHENOMENA for part in key.split("/")):
            label = ", ".join(dict.fromkeys(_PHENOMENA[part] for part in key.split("/")))
        else:
            label = "не распознано"
    if not compact:
        return label
    if label in _COMPACT:
        return _COMPACT[label]
    if ", " in label:
        return "\n".join(_COMPACT.get(part, part) for part in label.split(", "))
    return label


def _finite(value) -> bool:
    try:
        return value is not None and math.isfinite(float(value))
    except (TypeError, ValueError):
        return False


def surface_phenomenon_label(cell, *, compact: bool = False) -> str:
    """Do not render wholly missing weather inputs as a known absent signal."""
    code = getattr(cell, "phenomena", None)
    if code in {None, "", "—", "-"} and not any(
        _finite(getattr(cell, key, None))
        for key in ("precip_mm", "precip_rate_mmh", "visibility_km")
    ):
        code = None
    label = phenomenon_label(code, compact=compact)
    if getattr(cell, "precip_source", "accumulation") == "instant_rate_estimate" and code not in {None, "", "—", "-", "FG"}:
        label = "≈ " + label
    return label


_FIELD_LABELS = {
    "low_cloud": "нижняя облачность", "mid_cloud": "средняя облачность",
    "high_cloud": "верхняя облачность", "total_cloud": "общая облачность",
    "convective_cloud": "конвективная облачность", "precip": "осадки",
    "visibility": "видимость", "cape_180_0": "энергия конвекции",
    "cin_180_0": "подавление конвекции", "ceiling_agl": "облачный потолок",
}


def missing_fields_label(values) -> str:
    return ", ".join(dict.fromkeys(_FIELD_LABELS.get(value, "дополнительные поля") for value in values))


def utc_datetime(value: datetime) -> datetime:
    """UTC-valued product fields may be naive in older fixtures/clients."""
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def run_datetime(run) -> datetime:
    value = getattr(run, "run_datetime_utc", None)
    if value is None:
        value = datetime.strptime(f"{run.date}{run.cycle}", "%Y%m%d%H")
    return utc_datetime(value)


def forecast_run_label(run, *, model: str = "GFS") -> str:
    return f"Расчёт {model}: {run_datetime(run):%d.%m.%Y %H:%M} UTC"


def forecast_valid_label(value: datetime) -> str:
    return f"Прогноз на {utc_datetime(value):%d.%m.%Y %H:%M} UTC"


def forecast_valid_range_label(start: datetime, end: datetime) -> str:
    start, end = utc_datetime(start), utc_datetime(end)
    if start == end:
        return forecast_valid_label(start)
    return f"Прогноз: {start:%d.%m.%Y %H:%M} — {end:%d.%m.%Y %H:%M} UTC"


def lead_range_label(first: int, last: int | None = None, *, step: int | None = None) -> str:
    last = first if last is None else last
    lead = f"+{int(first)}" if int(first) == int(last) else f"+{int(first)}…+{int(last)}"
    text = f"{lead} ч от расчёта GFS"
    if step is not None and int(step) > 0 and int(first) != int(last):
        text += f" · шаг {int(step)} ч"
    return text


def route_eta(data, waypoint=None) -> datetime:
    """Unrounded planned time; the selected GFS lead is a separate value."""
    elapsed = data.duration_hours if waypoint is None else waypoint.elapsed_hours
    return run_datetime(data.run) + timedelta(hours=float(data.departure_lead) + float(elapsed))


def with_location_name(data, label: str | None):
    """Attach a display name to current product dataclasses; support older clients."""
    if is_dataclass(data) and any(field.name == "location_name" for field in fields(data)):
        return replace(data, location_name=str(label or ""))
    return data


FORECAST_READING_HELP = (
    "Как читать прогноз\n"
    "«Расчёт GFS» — начало цикла модели. +24 ч отсчитывается от него, а не от отправки команды. "
    "«Прогноз на» — дата и час условий. Время UTC; для Москвы прибавьте 3 часа.\n"
    "«Точка» — ваш запрос, «узел GFS» — ячейка модели. Ветер в градусах указан откуда дует; "
    "стрелка показывает куда. Осадки — за указанный интервал до срока, а не обязательно за шаг картинки. "
    "Знак ≈ означает оценку суммы по мгновенной интенсивности.\n"
    "На маршруте прибытие рассчитано по расстоянию и заданной скорости; данные берутся на ближайший "
    "доступный срок GFS. Баллы риска — диагностика модели, не вероятность. «Нет сигнала» не означает "
    "отсутствие всех явлений. «Нет данных» означает пропуск.\n"
    "Облачность каждого яруса дана отдельно. Ярусы могут перекрываться. "
    "Потолок отсчитывают от земли. Если потолка нет, облака всё равно возможны. "
    "На разрезе маршрута ромб отмечает признак облачности, квадрат — обледенение, круг — болтанку. "
    "На метеограмме порог красного ромба подписан у графика."
)
