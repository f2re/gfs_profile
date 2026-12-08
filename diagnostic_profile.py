from __future__ import annotations

import math
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd

from gfs_core import (
    DEFAULT_PROFILE_LEVELS_HPA,
    GfsProfileError,
    GfsRun,
    ProfileResult,
    ProgressCallback,
    add_derived_parameters,
    extract_profile_from_grib_file,
)
from gfs_subset import download_gfs_subset_to_disk, open_grib_datasets, scalar_from_datasets
from vertical_coordinates import HEIGHT_COLUMN, read_model_surface, screen_native_levels


RD = 287.05
RV = 461.5
G = 9.80665
KAPPA = 0.2854

DIAGNOSTIC_PROFILE_VARIABLES = (
    "TMP",
    "RH",
    "UGRD",
    "VGRD",
    "HGT",
    "CLWMR",
    "ICMR",
    "RWMR",
    "SNMR",
    "GRLE",
    "PRES",
    "DPT",
)
MICROPHYSICS_COLUMNS = {
    "clwmr": "cloud_liquid_mixing_ratio_kgkg",
    "icmr": "cloud_ice_mixing_ratio_kgkg",
    "rwmr": "rain_mixing_ratio_kgkg",
    "snmr": "snow_mixing_ratio_kgkg",
    "grle": "graupel_mixing_ratio_kgkg",
}
LIQUID_COLUMNS = (
    "cloud_liquid_mixing_ratio_kgkg",
    "rain_mixing_ratio_kgkg",
)
ICE_COLUMNS = (
    "cloud_ice_mixing_ratio_kgkg",
    "snow_mixing_ratio_kgkg",
    "graupel_mixing_ratio_kgkg",
)


def pressure_level_tokens(levels_hpa: tuple[int, ...]) -> tuple[str, ...]:
    return tuple(f"lev_{int(level)}_mb" for level in levels_hpa)


def _sat_vapor_pressure_hpa(temperature_c: np.ndarray | float) -> np.ndarray:
    values = np.asarray(temperature_c, dtype=float)
    return 6.112 * np.exp((17.67 * values) / (values + 243.5))


def relative_humidity_from_t_td(temperature_c: float, dewpoint_c: float) -> float:
    es = float(_sat_vapor_pressure_hpa(temperature_c))
    e = float(_sat_vapor_pressure_hpa(dewpoint_c))
    return float(np.clip(100.0 * e / max(es, 1e-6), 0.0, 100.0))


def air_density_kg_m3(pressure_hpa, temperature_k, relative_humidity_pct) -> np.ndarray:
    """Moist-air density from dry-air and water-vapour partial pressures."""

    pressure = np.asarray(pressure_hpa, dtype=float)
    temperature = np.asarray(temperature_k, dtype=float)
    rh = np.clip(np.asarray(relative_humidity_pct, dtype=float), 0.0, 100.0) / 100.0
    temp_c = temperature - 273.15
    vapour_hpa = rh * _sat_vapor_pressure_hpa(temp_c)
    dry_hpa = np.maximum(0.0, pressure - vapour_hpa)
    with np.errstate(divide="ignore", invalid="ignore"):
        density = dry_hpa * 100.0 / (RD * temperature) + vapour_hpa * 100.0 / (RV * temperature)
    return np.where(np.isfinite(density), density, np.nan)


def icing_proxy_score(
    temperature_c: float,
    supercooled_liquid_water_gm3: float | None,
    relative_humidity_pct: float,
    *,
    microphysics_available: bool,
) -> int:
    """Local icing-potential scale, not an operational intensity category.

    With GFS liquid hydrometeors the score is based on supercooled liquid-water
    content. A T/RH-only fallback is capped at 1 because RH alone overestimates
    icing extent.
    """

    temperature = float(temperature_c)
    if not -30.0 <= temperature <= 0.5:
        return 0

    if microphysics_available and supercooled_liquid_water_gm3 is not None:
        water = max(0.0, float(supercooled_liquid_water_gm3))
        if water >= 0.20 and temperature >= -20.0:
            return 3
        if water >= 0.05 and temperature >= -25.0:
            return 2
        if water >= 0.005:
            return 1
        return 0

    if -20.0 <= temperature <= 0.0 and float(relative_humidity_pct) >= 90.0:
        return 1
    return 0


def turbulence_proxy_score(shear_ms_per_km: float, gradient_richardson: float | None) -> int:
    """Conservative CAT proxy using resolved shear and gradient Ri.

    This is not EDR/GTG. High categories require both strong resolved shear and
    dynamically weak stability; coarse GFS layers cannot resolve all turbulence.
    """

    if not math.isfinite(float(shear_ms_per_km)):
        return math.nan
    shear = max(0.0, float(shear_ms_per_km))
    ri = float(gradient_richardson) if gradient_richardson is not None else math.nan
    if shear >= 15.0 and math.isfinite(ri) and ri < 0.25:
        return 3
    if shear >= 15.0 or (shear >= 10.0 and math.isfinite(ri) and ri < 0.5):
        return 2
    if shear >= 6.0 or (shear >= 4.0 and math.isfinite(ri) and ri < 1.0):
        return 1
    return 0


def _thetae_bolton(frame: pd.DataFrame) -> np.ndarray:
    p = frame["pressure_hpa"].to_numpy(dtype=float)
    t = frame["temperature_k"].to_numpy(dtype=float)
    td_c = frame["dewpoint_c"].to_numpy(dtype=float)
    td = td_c + 273.15
    e = _sat_vapor_pressure_hpa(td_c)
    r = 0.622 * e / np.maximum(p - e, 0.1)
    theta = t * np.power(1000.0 / p, KAPPA)
    with np.errstate(divide="ignore", invalid="ignore", over="ignore"):
        tl = 1.0 / (1.0 / np.maximum(td - 56.0, 1.0) + np.log(np.maximum(t / td, 1e-6)) / 800.0) + 56.0
        thetae = theta * np.exp((3376.0 / tl - 2.54) * r * (1.0 + 0.81 * r))
    return np.where(np.isfinite(thetae), thetae, np.nan)


def add_profile_diagnostics(frame: pd.DataFrame) -> pd.DataFrame:
    """Add dimensioned microphysics and transparent proxy scores."""

    out = frame.copy().sort_values("geopotential_height_m").reset_index(drop=True)
    for column in MICROPHYSICS_COLUMNS.values():
        if column not in out:
            out[column] = np.nan

    density = air_density_kg_m3(
        out["pressure_hpa"].to_numpy(dtype=float),
        out["temperature_k"].to_numpy(dtype=float),
        out["relative_humidity_pct"].to_numpy(dtype=float),
    )
    # Missing species are not measured zero. Sums of available species are
    # lower bounds; only complete sets may establish a zero condensate signal.
    species = out[list(MICROPHYSICS_COLUMNS.values())].replace([np.inf, -np.inf], np.nan).clip(lower=0)
    liquid_q = species[list(LIQUID_COLUMNS)].fillna(0.0).sum(axis=1).to_numpy(dtype=float)
    ice_q = species[list(ICE_COLUMNS)].fillna(0.0).sum(axis=1).to_numpy(dtype=float)
    hydrometeor_available = species.notna().any(axis=1).to_numpy(dtype=bool)
    liquid_available = species[list(LIQUID_COLUMNS)].notna().any(axis=1).to_numpy(dtype=bool)
    ice_available = species[list(ICE_COLUMNS)].notna().any(axis=1).to_numpy(dtype=bool)
    hydrometeor_complete = species.notna().all(axis=1).to_numpy(dtype=bool)
    liquid_complete = species[list(LIQUID_COLUMNS)].notna().all(axis=1).to_numpy(dtype=bool)

    temperature = out["temperature_c"].to_numpy(dtype=float)
    slwc = np.where(liquid_available & (temperature <= 0.5), density * liquid_q * 1000.0, np.nan)
    iwc = np.where(ice_available, density * ice_q * 1000.0, np.nan)
    # Warm liquid still contributes to cloud condensate, although it is not
    # supercooled. Preserve available positive mass even in an incomplete set.
    total_condensate = np.where(hydrometeor_available, density * (liquid_q + ice_q) * 1000.0, np.nan)

    out["air_density_kg_m3"] = density
    out["supercooled_liquid_water_content_gm3"] = slwc
    out["ice_water_content_gm3"] = iwc
    out["total_condensate_gm3"] = total_condensate
    out["microphysics_available"] = hydrometeor_available
    out["liquid_microphysics_available"] = liquid_available
    out["microphysics_complete"] = hydrometeor_complete
    out["liquid_microphysics_complete"] = liquid_complete

    spread = temperature - out["dewpoint_c"].to_numpy(dtype=float)
    rh = out["relative_humidity_pct"].to_numpy(dtype=float)
    fallback_cloud = (rh >= 90.0) | ((rh >= 80.0) & (spread <= 2.5))
    thermal_known = np.isfinite(temperature) & np.isfinite(rh)
    condensate_known = np.isfinite(total_condensate)
    cloud_from_mass = condensate_known & (total_condensate >= 0.001)
    full_mass = hydrometeor_complete & condensate_known
    out["cloud_proxy"] = cloud_from_mass | (~full_mass & thermal_known & fallback_cloud)
    out["cloud_proxy_known"] = full_mass | cloud_from_mass | thermal_known
    out["cloud_proxy_source"] = np.where(full_mass, "GFS hydrometeor mixing ratios",
        np.where(cloud_from_mass, "GFS partial hydrometeors; lower bound", "T/RH fallback"))

    icing_scores = []
    icing_sources = []
    for t, w, h, complete in zip(temperature, slwc, rh, liquid_complete):
        if not np.isfinite(t):
            score, source = np.nan, "unavailable: temperature"
        elif not -30.0 <= t <= 0.5:
            score, source = 0, "temperature outside icing range"
        elif complete and np.isfinite(w):
            score = icing_proxy_score(t, w, h, microphysics_available=True)
            source = "GFS SLWC proxy"
        else:
            measured = icing_proxy_score(t, w, h, microphysics_available=True) if np.isfinite(w) else 0
            fallback = icing_proxy_score(t, None, h, microphysics_available=False) if np.isfinite(h) else np.nan
            # A partial positive liquid amount is evidence, a partial zero is
            # not. Do not erase a high measured signal by falling back to RH.
            score = max(measured, fallback) if np.isfinite(fallback) else measured if measured > 0 else np.nan
            source = "partial GFS SLWC + T/RH fallback" if measured > 0 else "T/RH fallback; max score 1"
        icing_scores.append(score)
        icing_sources.append(source)
    out["icing_proxy_score"] = icing_scores
    out["icing_proxy_known"] = np.isfinite(icing_scores)
    out["icing_proxy_source"] = icing_sources

    z = out["geopotential_height_m"].to_numpy(dtype=float)
    u = out["u_wind_ms"].to_numpy(dtype=float)
    v = out["v_wind_ms"].to_numpy(dtype=float)
    theta = out["temperature_k"].to_numpy(dtype=float) * np.power(1000.0 / out["pressure_hpa"].to_numpy(dtype=float), KAPPA)
    if len(out) >= 3 and len(np.unique(z)) >= 3:
        with np.errstate(divide="ignore", invalid="ignore"):
            du_dz = np.gradient(u, z, edge_order=1)
            dv_dz = np.gradient(v, z, edge_order=1)
            dtheta_dz = np.gradient(theta, z, edge_order=1)
            shear_s = np.sqrt(du_dz**2 + dv_dz**2)
            shear_km = shear_s * 1000.0
            denominator = du_dz**2 + dv_dz**2
            ri = np.where(denominator >= 1e-8, (G / np.maximum(theta, 1.0) * dtheta_dz) / denominator, np.nan)
    else:
        shear_km = np.full(len(out), np.nan)
        ri = np.full(len(out), np.nan)
    out["vertical_shear_ms_per_km"] = shear_km
    out["gradient_richardson"] = ri
    out["turbulence_proxy_score"] = [
        turbulence_proxy_score(shear, value if np.isfinite(value) else None)
        for shear, value in zip(shear_km, ri)
    ]
    out["turbulence_proxy_known"] = np.isfinite(out["turbulence_proxy_score"])
    out["thetae_k"] = _thetae_bolton(out)
    if len(out) >= 3 and len(np.unique(z)) >= 3:
        out["thetae_lapse_k_per_km"] = np.gradient(out["thetae_k"].to_numpy(dtype=float), z / 1000.0, edge_order=1)
    else:
        out["thetae_lapse_k_per_km"] = np.nan
    return out.sort_values("pressure_hpa", ascending=False).reset_index(drop=True)


def _microphysics_for_levels(datasets: list[object], levels_hpa: tuple[int, ...]) -> pd.DataFrame:
    rows: list[dict[str, float]] = []
    for level in levels_hpa:
        row: dict[str, float] = {"pressure_hpa": float(level)}
        for short_name, column in MICROPHYSICS_COLUMNS.items():
            value = scalar_from_datasets(
                datasets,
                (short_name,),
                type_of_level=("isobaricInhPa",),
                level=float(level),
                step_types=("instant",),
            )
            row[column] = np.nan if value is None else max(0.0, float(value))
        rows.append(row)
    return pd.DataFrame(rows)


def _surface_row(datasets: list[object], reference=None) -> dict[str, float | str] | None:
    # Terrain is independent of parcel availability and is mandatory.
    try:
        reference = reference or read_model_surface(datasets)
    except ValueError:
        return None
    pressure_pa = reference.pressure_hpa * 100.0
    height_gpm = reference.zg_gpm
    temperature_k = scalar_from_datasets(
        datasets,
        ("t2m", "2t", "t", "tmp"),
        type_of_level=("heightAboveGround",),
        level=2.0,
        step_types=("instant",),
    )
    dewpoint_k = scalar_from_datasets(
        datasets,
        ("d2m", "2d", "dpt", "dewpoint"),
        type_of_level=("heightAboveGround",),
        level=2.0,
        step_types=("instant",),
    )
    rh = scalar_from_datasets(
        datasets,
        ("r2", "2r", "r", "rh"),
        type_of_level=("heightAboveGround",),
        level=2.0,
        step_types=("instant",),
    )
    u = scalar_from_datasets(
        datasets,
        ("u10", "10u", "u", "ugrd"),
        type_of_level=("heightAboveGround",),
        level=10.0,
        step_types=("instant",),
    )
    v = scalar_from_datasets(
        datasets,
        ("v10", "10v", "v", "vgrd"),
        type_of_level=("heightAboveGround",),
        level=10.0,
        step_types=("instant",),
    )
    if temperature_k is None or u is None or v is None or not np.isfinite([temperature_k, u, v]).all():
        # A missing 10 m component is not a calm wind. Use the documented
        # lowest-isobaric parcel fallback instead of inventing a surface row.
        return None
    temperature_c = float(temperature_k) - 273.15
    if dewpoint_k is not None and np.isfinite(dewpoint_k):
        dewpoint_c = float(dewpoint_k) - 273.15
        rh_value = relative_humidity_from_t_td(temperature_c, dewpoint_c)
    elif rh is not None and np.isfinite(rh):
        rh_value = float(np.clip(rh, 1.0, 100.0))
        alpha = math.log(rh_value / 100.0) + 17.625 * temperature_c / (243.04 + temperature_c)
        dewpoint_c = 243.04 * alpha / (17.625 - alpha)
    else:
        return None
    return {
        "pressure_hpa": float(pressure_pa) / 100.0,
        "temperature_k": float(temperature_k),
        "relative_humidity_pct": rh_value,
        "u_wind_ms": float(u),
        "v_wind_ms": float(v),
        HEIGHT_COLUMN: 0.0,
        "geopotential_height_m": float(height_gpm),
        "level_source": "GFS surface/2 m/10 m",
        "dewpoint_c": dewpoint_c,
    }


def build_diagnostic_profile(
    run: GfsRun,
    lead_hour: int,
    lat: float,
    lon: float,
    *,
    levels_hpa: tuple[int, ...] | None = None,
    include_surface_row: bool = False,
    progress_callback: ProgressCallback | None = None,
) -> ProfileResult:
    """Build one GFS point subset with thermodynamics and hydrometeors."""

    selected_levels = tuple(levels_hpa or DEFAULT_PROFILE_LEVELS_HPA)
    level_tokens = [*pressure_level_tokens(selected_levels), "lev_surface"]
    if include_surface_row:
        level_tokens.extend(("lev_2_m_above_ground", "lev_10_m_above_ground"))

    path, grid_lat, grid_lon = download_gfs_subset_to_disk(
        run.date,
        run.cycle,
        lead_hour,
        lat,
        lon,
        DIAGNOSTIC_PROFILE_VARIABLES,
        tuple(level_tokens),
        product_key="diagnostic_profile_surface_terrain_v1" if include_surface_row else "diagnostic_profile_terrain_v1",
        progress_callback=progress_callback,
    )

    frame = extract_profile_from_grib_file(path, progress_callback=progress_callback)
    with tempfile.TemporaryDirectory() as tmp:
        datasets = open_grib_datasets(path, Path(tmp))
        try:
            try:
                reference = read_model_surface(datasets)
            except ValueError as exc:
                raise GfsProfileError(f"Нет пригодных HGT/PRES поверхности GFS: {exc}") from exc
            frame, terrain = screen_native_levels(frame, reference)
            if frame.empty:
                raise GfsProfileError("Нет пригодных изобарических уровней над модельным рельефом")
            microphysics = _microphysics_for_levels(datasets, selected_levels)
            frame = frame.merge(microphysics, on="pressure_hpa", how="left")
            if include_surface_row:
                surface = _surface_row(datasets, reference)
                if surface is not None:
                    row = {column: np.nan for column in frame.columns}
                    row.update(surface)
                    frame = pd.concat([pd.DataFrame([row]), frame], ignore_index=True)
        finally:
            for dataset in datasets:
                dataset.close()

    frame = add_derived_parameters(frame)
    if "level_source" not in frame:
        frame["level_source"] = "GFS isobaric"
    else:
        frame["level_source"] = frame["level_source"].fillna("GFS isobaric")
    frame = add_profile_diagnostics(frame)

    if progress_callback:
        progress_callback({"stage": "done", "message": "Диагностический профиль готов", "rows": len(frame)})
    return ProfileResult(
        run=run,
        lead_hour=lead_hour,
        requested_lat=lat,
        requested_lon=lon,
        grid_lat=grid_lat,
        grid_lon=grid_lon,
        grib_path=path,
        dataframe=frame,
        terrain=terrain,
    )
