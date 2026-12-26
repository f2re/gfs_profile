"""Cloudgram row definitions and presentation shared by both image sizes."""
from __future__ import annotations

from ceiling_status import surface_ceiling
from cloudgram_plot import _cloud_band_color
from forecast_presentation import surface_phenomenon_label
from product_visual_style import (
    MISSING, RISK_TINTS, ceiling_height_text, ceiling_tint, finite, interval_text, visibility_text,
    precip_amount_text, visibility_tint,
)
from route_data_quality import surface_data_quality, convection_data_quality

MOBILE_MAX_COLUMNS = 6
RENDER_VERSION = "cloudgram_mobile_ru_v3"
# Instant GFS UPP CLDRAD uses pressure layers. Standard-atmosphere kilometres
# are orientation labels only, never a local cloud base or top.
CLOUD_LAYERS = (
    ("high", "Верхний", "выше 8,1 км", "<350 гПа"),
    ("mid", "Средний", "3,7–8,1 км", "350–<642 гПа"),
    ("low", "Нижний", "до 3,7 км", "≥642 гПа"),
)


def mobile_rows(data, simple=False):
    intervals = [interval_text(c.precip_interval_hours) if c.precip_source == "accumulation" else "—"
                 for c in data.cells]
    common = len(set(intervals)) == 1 and intervals[0] != "—"
    rows = [("hazard", "Риск 0–4"), ("phen", "Явления"), ("vis", "Видимость, км"),
            ("ceiling", "Потолок, м"), ("precip", "Осадки, мм" + ("\nза " + intervals[0] + " ч" if common else ""))]
    if not common:
        rows.append(("interval", "Период, ч"))
    rows.extend([("cb", "Конвекция"), ("total", "Общая")])
    rows.extend([("layers", "Ярусы")] if simple else [(k, label) for k, label, *_ in CLOUD_LAYERS])
    return rows


def mobile_cell(key, cell, simple=False):
    if key in ("total", "high", "mid", "low"):
        value = getattr(cell, key + "_cloud_pct", None)
        if not finite(value):
            return MISSING, "—"
        text = f"{value:.0f}"
        averages = dict(getattr(cell, "cloud_averages", ()))
        if key in averages:
            hours = interval_text(averages[key])
            text += "\nср. " + (hours + " ч" if hours != "—" else "н/д")
        return _cloud_band_color(value), text
    if key == "interval":
        label = interval_text(cell.precip_interval_hours)
        if label == "—":
            return MISSING, label
        return "#FFFFFF", ("≈" if cell.precip_source == "instant_rate_estimate" else "") + label
    if key in {"hazard", "cb"}:
        is_risk = key == "hazard"
        quality = surface_data_quality(cell) if is_risk else convection_data_quality(cell)
        if not quality["available"]:
            return MISSING, "н/д"
        n = int(cell.hazard_score if is_risk else cell.cb_score)
        return RISK_TINTS[n] if is_risk else "#FFFFFF", str(n) + ("" if quality["complete"] else "*")
    if key == "precip":
        text = precip_amount_text(cell.precip_mm)
        if cell.precip_source == "instant_rate_estimate" and text != "—":
            text = "≈" + text
        return (MISSING if text == "—" else "#FFFFFF"), text
    if key == "vis":
        return visibility_tint(cell.visibility_km), visibility_text(cell.visibility_km, cap=True)
    if key == "ceiling":
        ceiling = surface_ceiling(cell)
        value = ceiling.agl_m
        text = "нет" if ceiling.status == "absent" else "—"
        if ceiling.status == "present" and finite(value):
            text = ceiling_height_text(value)
        return ceiling_tint(value, ceiling.status), text
    if key == "phen":
        return "#FFFFFF", surface_phenomenon_label(cell, compact=True)
    raise ValueError(f"Unknown cloudgram row {key!r}")


def render_mobile_cloudgram(data, *, simple=False):
    if not 1 <= len(data.cells) <= MOBILE_MAX_COLUMNS:
        raise ValueError("Short cloudgram requires 1–6 leads")
    from cloudgram_render import render_cloudgram
    return render_cloudgram(data, simple=simple)
