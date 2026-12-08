from __future__ import annotations

import html
import math
import tempfile
from pathlib import Path

import pandas as pd

from gfs_core import DEFAULT_PROFILE_LEVELS_HPA, ProfileResult
from forecast_presentation import forecast_run_label, forecast_valid_label

PROFILE_LEVELS_HPA = DEFAULT_PROFILE_LEVELS_HPA
ISOTHERM_TARGETS_C = (0.0, -10.0, -20.0)
PROFILE_CSV_COLUMNS = (
    "p_hPa",
    "Zg_m_MSL",
    "T_C",
    "Td_C",
    "RH_pct",
    "wind_from_deg",
    "wind_speed_ms",
)


def _nearest_level_row(df: pd.DataFrame, pressure_hpa: int) -> pd.Series | None:
    if df.empty or "pressure_hpa" not in df:
        return None
    idx = (df["pressure_hpa"] - pressure_hpa).abs().idxmin()
    row = df.loc[idx]
    if abs(float(row["pressure_hpa"]) - pressure_hpa) > 35:
        return None
    return row


def _fmt_float(value: float | None, digits: int = 1) -> str:
    if value is None:
        return "н/д"
    return f"{value:.{digits}f}"


def _fmt_signed(value: float | None, width: int = 5) -> str:
    if value is None:
        return "  н/д"
    return f"{value:+{width}.1f}"


def _height_km(row: pd.Series) -> float:
    if "geopotential_height_km" in row:
        return float(row["geopotential_height_km"])
    return float(row["geopotential_height_m"]) / 1000.0


def _fmt_level_compact(row: pd.Series) -> str:
    pressure = int(round(float(row["pressure_hpa"])))
    temp = float(row["temperature_c"])
    dewpoint = float(row["dewpoint_c"]) if "dewpoint_c" in row else None
    humidity = int(round(float(row["relative_humidity_pct"])))
    wind_dir = int(round(float(row["wind_dir_deg"]))) % 360
    wind_speed = float(row["wind_speed_ms"])
    height_km = _height_km(row)
    return (
        f"{pressure:>4} {height_km:>4.1f} "
        f"{_fmt_signed(temp)}/{_fmt_signed(dewpoint)} "
        f"{humidity:>3} {wind_dir:03d}/{wind_speed:>4.1f}"
    )


def _isotherm_height_m(df: pd.DataFrame, target_c: float) -> float | None:
    if df.empty or "temperature_c" not in df or "geopotential_height_m" not in df:
        return None

    prof = df.sort_values("geopotential_height_m")[["temperature_c", "geopotential_height_m"]].dropna()
    if prof.empty:
        return None

    temps = prof["temperature_c"].to_numpy(dtype=float)
    heights = prof["geopotential_height_m"].to_numpy(dtype=float)

    for i in range(len(temps) - 1):
        t0, t1 = temps[i], temps[i + 1]
        h0, h1 = heights[i], heights[i + 1]
        if math.isclose(t0, target_c, abs_tol=0.05):
            return float(h0)
        if (t0 >= target_c >= t1) or (t0 <= target_c <= t1):
            if math.isclose(t0, t1, abs_tol=1e-9):
                return float(h0)
            ratio = (target_c - t0) / (t1 - t0)
            return float(h0 + ratio * (h1 - h0))

    if math.isclose(temps[-1], target_c, abs_tol=0.05):
        return float(heights[-1])
    return None


def _format_isotherms(result: ProfileResult) -> str:
    values = []
    for target in ISOTHERM_TARGETS_C:
        height_m = _isotherm_height_m(result.dataframe, target)
        values.append("н/д" if height_m is None else f"{height_m / 1000.0:.1f}")
    return f"❄ 0/-10/-20°C: {'/'.join(values)} км MSL"


def _compact_table(result: ProfileResult) -> str:
    df = result.dataframe
    rows = ["pгПа Zgкм T/Td°C     RH  Ветер°/мс", "---- ---- ----------- --- ----------"]
    seen_pressures: set[int] = set()
    for level in PROFILE_LEVELS_HPA:
        row = _nearest_level_row(df, level)
        if row is None:
            continue
        pressure = int(round(float(row["pressure_hpa"])))
        if pressure in seen_pressures:
            continue
        seen_pressures.add(pressure)
        rows.append(_fmt_level_compact(row))
    return "\n".join(rows)


def format_profile_summary(result: ProfileResult, *, point_label: str | None = None) -> str:
    df = result.dataframe
    model = "GFS" if result.model_label.startswith("GFS") else result.model_label
    point = f"{html.escape(point_label)} · " if point_label else ""

    lines = [
        f"🌦 <b>{html.escape(result.model_label)}</b> • профиль",
        html.escape(forecast_run_label(result.run, model=model)),
        f"🕓 {forecast_valid_label(result.valid_time_utc)} · +{result.lead_hour} ч от расчёта",
        f"📍 Точка: {point}{result.requested_lat:.3f}, {result.requested_lon:.3f}",
        f"Узел {html.escape(model)}: {result.grid_lat:.3f}, {result.grid_lon:.3f}",
        f"<pre>{html.escape(_compact_table(result))}</pre>",
        "T/Td — температура/точка росы; RH — влажность, %.",
    ]

    if not df.empty:
        max_wind_row = df.loc[df["wind_speed_ms"].idxmax()]
        max_wind = float(max_wind_row["wind_speed_ms"])
        max_wind_level = int(round(float(max_wind_row["pressure_hpa"])))
        max_wind_height_km = _height_km(max_wind_row)
        lines.extend(
            [
                _format_isotherms(result),
                f"🌬 макс.: {max_wind:.1f} м/с на {max_wind_level} гПа ({max_wind_height_km:.1f} км MSL)",
                f"📄 уровней: {len(df)}",
            ]
        )

    terrain = getattr(result, "terrain", None)
    if terrain is not None:
        lines.append(f"Рельеф модели: {terrain.surface.zg_gpm:.0f} гп.м · давление у земли {terrain.surface.pressure_hpa:.1f} гПа · исключено уровней: {len(terrain.excluded_below_ground)}")
    data_label = "GFS data" if result.model_label.startswith("GFS") else f"{result.model_label} data"
    lines.append("Zg MSL — геопотенциальная высота над уровнем моря.")
    lines.append(f"{data_label} · ветер: откуда, °/м/с")
    return "\n".join(lines)


def _profile_csv_dataframe(result: ProfileResult) -> pd.DataFrame:
    df = result.dataframe
    source_columns = (
        "pressure_hpa",
        "geopotential_height_m",
        "temperature_c",
        "dewpoint_c",
        "relative_humidity_pct",
        "wind_dir_deg",
        "wind_speed_ms",
    )
    missing = [column for column in source_columns if column not in df.columns]
    if missing:
        raise ValueError(f"Профиль не содержит полей для CSV: {', '.join(missing)}")

    export = df.loc[:, source_columns].rename(
        columns={
            "pressure_hpa": "p_hPa",
            "geopotential_height_m": "Zg_m_MSL",
            "temperature_c": "T_C",
            "dewpoint_c": "Td_C",
            "relative_humidity_pct": "RH_pct",
            "wind_dir_deg": "wind_from_deg",
            "wind_speed_ms": "wind_speed_ms",
        }
    ).copy()
    export["p_hPa"] = export["p_hPa"].round().astype("Int64")
    export["Zg_m_MSL"] = export["Zg_m_MSL"].round().astype("Int64")
    export["T_C"] = export["T_C"].round(1)
    export["Td_C"] = export["Td_C"].round(1)
    export["RH_pct"] = export["RH_pct"].round(1)
    export["wind_from_deg"] = (export["wind_from_deg"].round() % 360).astype("Int64")
    export["wind_speed_ms"] = export["wind_speed_ms"].round(1)
    export = export.loc[:, PROFILE_CSV_COLUMNS].copy()
    terrain = getattr(result, "terrain", None)
    if terrain is not None:
        export["height_above_model_surface_gpm"] = df["height_above_model_surface_gpm"].round(1)
        export["surface_zg_gpm"] = terrain.surface.zg_gpm
        export["surface_pressure_hpa"] = terrain.surface.pressure_hpa
    return export


def write_profile_csv(result: ProfileResult) -> Path:
    safe_grid = f"{result.grid_lat:.3f}_{result.grid_lon:.3f}".replace("-", "m")
    prefix = f"gfs_profile_{result.run.date}_{result.run.cycle}Z_f{result.lead_hour:03d}_{safe_grid}_"
    out = tempfile.NamedTemporaryFile(prefix=prefix, suffix=".csv", delete=False)
    out_path = Path(out.name)
    out.close()
    try:
        _profile_csv_dataframe(result).to_csv(out_path, index=False, encoding="utf-8-sig")
    except Exception:
        out_path.unlink(missing_ok=True)
        raise
    return out_path
