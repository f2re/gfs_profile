"""One regional icing calculation and export service for every messenger."""
from __future__ import annotations

import csv
import os
import tempfile
import threading
import time
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from typing import Callable

import numpy as np

from gfs_core import CACHE_DIR, CACHE_TTL_SECONDS
from forecast_time import forecast_time_lines
from icing_config import (ICING_PRODUCTS, METHOD_VERSION, IcingRequest,
                          icing_repeat_command, validate_icing_request)
from icing_io import check_cancel, load_icing_input
from icing_meteorology import AGREEMENT_LABELS, PRODUCT_UNITS, compute_icing_fields, select_icing_field
from icing_render import render_icing_png
from icing_presentation import (
    DISPLAY_UNITS, PRODUCT_HINTS, SOURCE_LABEL, SOURCE_URL,
    icing_profile_missing, water_profile_missing,
)

from .contracts import CommonProductResult, ProductAttachment, ProgressEvent


def _emit(callback, stage, message, **data):
    if callback:
        callback(ProgressEvent(stage, message, data=data))


def _coverage(fields: dict, request: IcingRequest) -> tuple[np.ndarray, np.ndarray]:
    if request.product == "composite":
        return fields["composite_has_coverage"], fields["composite_profile_missing"]
    if request.product.startswith("godske_"):
        return fields["cloud_godske_has_coverage"], icing_profile_missing(fields, request.product)
    if request.product == "agreement":
        covered = fields["agreement_has_coverage"]
        return covered, ~covered
    if request.product == "slw_level":
        k = list(fields["pressure_hpa"]).index(request.level_hpa)
        valid = fields["cloud_liquid_valid_above_ground"][k]
        return valid, np.zeros_like(valid, dtype=bool)
    if request.product in ("slw_max", "slw_height"):
        valid = fields["cloud_liquid_valid_above_ground"].any(axis=0)
        return valid, fields["cloud_profile_missing"]
    return fields["cloud_liquid_has_coverage"], fields["cloud_profile_missing"]


def write_icing_csv(path: Path, fields: dict, lat: np.ndarray, lon: np.ndarray,
                    request: IcingRequest, *, cancel_event=None) -> None:
    """One product per CSV, with explicit units, time, domain and censoring flags."""
    values = select_icing_field(fields, request.product, request.level_hpa)
    known, missing = _coverage(fields, request)
    valid_time = request.run.run_datetime_utc + timedelta(hours=request.lead)
    run_text = request.run.run_datetime_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
    valid_text = valid_time.strftime("%Y-%m-%dT%H:%M:%SZ")
    units = PRODUCT_UNITS[request.product]
    bbox_text = ",".join(f"{v:g}" for v in request.bbox)
    godske = request.product.startswith("godske_")
    def number(value):
        return format(float(value), ".9g") if np.isfinite(value) else ""
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(("latitude_deg", "longitude_deg", "value", "unit", "product",
                         "run_utc", "lead_h", "valid_utc", "model", "method_version",
                         "level_hpa", "pressure_range_hpa", "bbox_w_e_s_n", "contour_step_gpm",
                         "data_coverage", "interior_missing", "column_lower_open", "column_upper_open",
                         "first_base_open", "first_top_open", "godske_layer_count", "category_label"))
        for index, (iy, ix) in enumerate(np.ndindex(values.shape)):
            if index % 1024 == 0:
                check_cancel(cancel_event)
            writer.writerow((number(lat[iy, ix]), number(lon[iy, ix]), number(values[iy, ix]),
                             units, request.product, run_text, request.lead, valid_text, "GFS 0.25",
                             METHOD_VERSION, request.level_hpa if request.product == "slw_level" else "",
                             "1000..300", bbox_text, request.contour_step if godske else "",
                             int(known[iy, ix]), int(missing[iy, ix]),
                             int(fields["cloud_godske_lower_open"][iy, ix]) if godske else "",
                             int(fields["cloud_godske_upper_open"][iy, ix]) if godske else "",
                             int(fields["cloud_godske_base_first_open"][iy, ix]) if godske else "",
                             int(fields["cloud_godske_top_first_open"][iy, ix]) if godske else "",
                             number(fields["cloud_godske_n_layers"][iy, ix]) if godske else "",
                             AGREEMENT_LABELS[int(values[iy, ix])] if request.product == "agreement" and np.isfinite(values[iy, ix]) else ""))
    check_cancel(cancel_event)


def _output_path(directory: Path, request: IcingRequest, suffix: str) -> Path:
    prefix = f"icing_{request.product}_{request.run.date}_{request.run.cycle}_f{request.lead:03d}_"
    fd, name = tempfile.mkstemp(dir=directory, prefix=prefix, suffix=suffix)
    os.close(fd)
    return Path(name)


def _clean_outputs(directory: Path) -> None:
    cutoff = time.time() - max(3600, CACHE_TTL_SECONDS)
    for suffix in ("png", "csv"):
        for path in directory.glob(f"icing_*.{suffix}"):
            try:
                if path.stat().st_mtime < cutoff:
                    path.unlink(missing_ok=True)
            except OSError:
                pass


def build_icing_product_result(
    request: IcingRequest, *,
    progress_callback: Callable[[ProgressEvent], None] | None = None,
    cancel_event: threading.Event | None = None,
    input_loader: Callable | None = None,
    calculator: Callable | None = None,
    renderer: Callable | None = None,
    include_icing_research: bool = False,
) -> CommonProductResult:
    """Blocking worker: immutable raw cache, unique delivery files, no platform I/O."""
    request = validate_icing_request(request)
    if include_icing_research and request.point is None:
        raise ValueError("PILOT-006: explicit point required for research CSV")
    check_cancel(cancel_event)
    _emit(progress_callback, "check", f"1/5 Проверяю f{request.lead:03d}.idx и поля GFS")
    def progress(payload):
        data = {key: value for key, value in payload.items() if key not in ("stage", "message")}
        _emit(progress_callback, payload.get("stage", "download"), payload.get("message", "Загружаю GFS"), **data)
    inputs = (input_loader or load_icing_input)(request, progress_callback=progress, cancel_event=cancel_event)
    if include_icing_research and (inputs.lead != request.lead or
            (request.run is not None and inputs.run != request.run)):
        raise ValueError("PILOT-006: map input run or lead mismatch")
    request = replace(request, run=inputs.run)
    check_cancel(cancel_event)
    _emit(progress_callback, "calculate", "3/5 Совмещаю облачность, воду и условия обледенения по высоте",
          run_date=inputs.run.date, run_cycle=inputs.run.cycle)
    fields = (calculator or compute_icing_fields)(**inputs.fields)
    check_cancel(cancel_event)
    directory = CACHE_DIR / "icing"
    directory.mkdir(parents=True, exist_ok=True)
    _clean_outputs(directory)
    paths: list[Path] = []
    try:
        png = _output_path(directory, request, ".png")
        paths.append(png)
        _emit(progress_callback, "render", "4/5 Строю карту")
        (renderer or render_icing_png)(fields, inputs.lat, inputs.lon, request.product,
            run=inputs.run, lead=request.lead, bbox=request.bbox, level_hpa=request.level_hpa,
            contour_step=request.contour_step, point=request.point, output_path=png)
        check_cancel(cancel_event)
        _emit(progress_callback, "export", "5/5 Подготавливаю карту и пояснение")
        valid_time = inputs.run.run_datetime_utc + timedelta(hours=request.lead)
        values = select_icing_field(fields, request.product, request.level_hpa)
        known, missing = _coverage(fields, request)
        incomplete = (icing_profile_missing(fields, request.product)
                      if request.product != "slw_level" else np.zeros_like(known))
        if request.product == "slw_level":
            level_index = list(fields["pressure_hpa"]).index(request.level_hpa)
            conflict = fields["cloud_input_conflict_level"][level_index]
        else:
            conflict = fields["cloud_input_conflict"]
        title = ICING_PRODUCTS[request.product]
        time_line = forecast_time_lines(inputs.run, request.lead)
        west, east, south, north = request.bbox
        details = (f"{request.level_hpa} гПа" if request.product == "slw_level" else "1000–300 гПа, доступная часть профиля")
        summary = (f"{title}\n{time_line}\n"
                   f"Район: {west:g}…{east:g}° долготы; {south:g}…{north:g}° с.ш.\n"
                   f"{details} · {DISPLAY_UNITS[request.product]}\n"
                   f"{PRODUCT_HINTS[request.product]}\n"
                   f"{SOURCE_LABEL} · NOMADS")
        if request.point is not None:
            summary += f"\nОтмеченный пункт: {request.point[0]:g}°, {request.point[1]:g}°."
        if not np.isfinite(values).any():
            if request.product in {"slw_max", "slw_height"} and np.any(known) and not np.any(incomplete & known) and not np.any(fields["cloud_max_slwc_gm3"] > 0):
                summary += "\nВ доступных данных переохлаждённая облачная вода не выявлена."
            elif request.product in {"godske_base", "godske_top"} and np.any(known):
                if np.any(fields["cloud_godske_n_layers"] > 0):
                    summary += "\nГраница слоя не определяется по доступным уровням."
                else:
                    summary += "\nВ доступных данных облачные слои с жидкой водой и условиями по Годске не выявлены."
            else:
                summary += "\nНедостаточно данных для этой карты; пояснение — в «Как читать карту»."
        if np.any(incomplete):
            summary += "\nЕсть неполные данные по высоте: доступные значения отмечены штриховкой, неопределённые — серым."
        if np.any(conflict):
            summary += "\nШтриховка «Вода без облачности модели»: на одном уровне есть холодная жидкая вода при нулевой облачной доле."
        metadata = {
            "product": "icing", "icing_product": request.product, "model": "GFS 0.25",
            "source": "NOAA/NCEP NOMADS GRIB Filter", "source_url": SOURCE_URL,
            "data_kind": "model",
            "run_date": inputs.run.date, "run_cycle": inputs.run.cycle, "lead": request.lead,
            "valid_time_utc": valid_time.isoformat(), "bbox": list(request.bbox),
            "requested_point": list(request.point) if request.point is not None else None,
            "level_hpa": request.level_hpa, "contour_step": request.contour_step,
            "contour_step_dam": request.contour_step / 10,
            "method_version": METHOD_VERSION, "units": DISPLAY_UNITS[request.product],
            "raw_units": PRODUCT_UNITS[request.product],
            "pressure_levels_hpa": [int(x) for x in fields["pressure_hpa"]],
            "grid_shape": list(inputs.lat.shape), "covered_nodes": int(np.count_nonzero(known)),
            "nodes_with_internal_gaps": int(np.count_nonzero(missing)),
            "nodes_with_incomplete_profile": int(np.count_nonzero(incomplete)),
            "nodes_with_incomplete_water_profile": int(np.count_nonzero(water_profile_missing(fields))),
            "nodes_with_cloud_water_conflict": int(np.count_nonzero(conflict)),
            "nodes_with_ice_only_cloud": int(np.count_nonzero(fields["cloud_ice_only_present"])),
            "nodes_with_cold_rain": int(np.count_nonzero(fields["cold_rain_present"])),
            "nodes_with_missing_ice_phase": int(np.count_nonzero(fields["ice_profile_missing"])),
            "nodes_with_missing_rain_phase": int(np.count_nonzero(fields["rain_profile_missing"])),
            "finite_value_nodes": int(np.isfinite(values).sum()),
            "no_surface_extrapolation": True, "meteorological_skill_validated": False,
            "cloud_mask": "T < 0 degC; TCDC_level > 0%; LWC >= 0.001 g/m3; same vertical interval",
            "composite_scale": "index 0..100, not probability" if request.product == "composite" else None,
            "source_files": [path.name for path in inputs.paths],
        }
        research_attachments = []
        if include_icing_research:
            from icing_research import RESEARCH_METHOD, map_point_column, write_research_csv
            column = map_point_column(inputs, request.point)
            research_path = _output_path(directory, request, ".csv")
            paths.append(research_path)
            write_research_csv(research_path, column.rows)
            metadata["icing_research"] = {"method": RESEARCH_METHOD, "rows": len(column.rows), "operational": False}
            research_attachments.append(ProductAttachment("file", research_path, research_path.name,
                "PILOT-006 · исследовательские поля", "text/csv"))
        check_cancel(cancel_event)
        return CommonProductResult(
            product="icing", summary=summary,
            attachments=[ProductAttachment("image", png, png.name, title, "image/png"), *research_attachments],
            metadata=metadata, repeat_command=icing_repeat_command(request),
        )
    except BaseException:
        for path in paths:
            path.unlink(missing_ok=True)
        raise
