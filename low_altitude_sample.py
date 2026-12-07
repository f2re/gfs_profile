"""Research-only compact low-altitude profile; not registered as a bot product.

Uses native GFS isobaric levels relative to the *model* surface geopotential.
No synthetic surface wind, extrapolation, interpolated diagnostics or risk score.
"""
from __future__ import annotations

import tempfile
from pathlib import Path

import numpy as np
import pandas as pd

from messenger.contracts import CommonProductResult, ProductAttachment
from plot_style import METEO, apply_meteo_rcparams, style_axis

TOP_M = 4000.0
LEVELS = (1000, 975, 950, 925, 900, 850, 800, 750, 700, 650, 600, 550, 500)
SURFACE_SOURCE = "GFS surface/2 m/10 m"


def lower_profile(frame: pd.DataFrame, top_m: float = TOP_M):
    """Return strict above-terrain native levels and the terrain reference.

    Zg difference is a geopotential-height coordinate relative to model terrain,
    not a terrain clearance from a digital elevation model.
    """
    if "level_source" not in frame:
        raise ValueError("Missing model surface provenance")
    surface = frame.loc[frame["level_source"] == SURFACE_SOURCE]
    if len(surface) != 1:
        raise ValueError("Exactly one model surface reference is required")
    zs = float(surface.iloc[0]["geopotential_height_m"])
    ps = float(surface.iloc[0]["pressure_hpa"])
    if not np.isfinite([zs, ps]).all() or not 0 < ps <= 1100:
        raise ValueError("Invalid model surface reference")
    rows = frame.loc[frame["level_source"] == "GFS isobaric"].copy()
    rows["height_above_model_surface_gpm"] = rows["geopotential_height_m"] - zs
    h = rows["height_above_model_surface_gpm"]
    p = rows["pressure_hpa"]
    rows = rows.loc[np.isfinite(h) & np.isfinite(p) & (h >= 0) & (h <= top_m) &
                    (p > 0) & (p <= ps)].sort_values("height_above_model_surface_gpm")
    if len(rows) < 2:
        raise ValueError("Insufficient valid above-terrain isobaric levels")
    return rows, zs, ps


def render_lower_profile(result, rows, zs, ps, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.ticker import MultipleLocator, MaxNLocator

    apply_meteo_rcparams(plt)
    z = rows["height_above_model_surface_gpm"].to_numpy(dtype=float)
    fig, axes = plt.subplots(
        1, 4, figsize=(9.6, 10.2), sharey=True,
        gridspec_kw={"width_ratios": [1.35, .85, 1.0, 1.0]},
        facecolor=METEO.figure_bg,
    )
    fig.subplots_adjust(left=.115, right=.975, top=.81, bottom=.13, wspace=.23)
    try:
        fig.text(.055, .965, "Нижняя атмосфера", fontsize=24, fontweight="bold",
                 color=METEO.axis_text, va="top")
        fig.text(.055, .920, "0–4000 м над модельным рельефом · GFS 0.25°",
                 fontsize=12.5, color=METEO.axis_text, va="top")
        fig.text(.055, .889, f"Run {result.run.date} {result.run.cycle}Z  ·  +{result.lead_hour} ч  →  {result.valid_time_utc:%d.%m %H:%M} UTC",
                 fontsize=11, color=METEO.axis_text, va="top")
        fig.text(.055, .861, f"Узел {result.grid_lat:.2f}°, {result.grid_lon:.2f}°  ·  Zg поверхности {zs:.0f} гп.м  ·  Ps {ps:.1f} гПа",
                 fontsize=10.5, color=METEO.axis_text, va="top")

        for ax in axes:
            style_axis(ax)
            ax.set_ylim(0, TOP_M)
            ax.yaxis.set_major_locator(MultipleLocator(500))
            # Coverage is explicit; no profile is filled below/above the native samples.
            if z[0] > 0:
                ax.axhspan(0, z[0], color="#AAB6C1", alpha=.25, zorder=0)
            if z[-1] < TOP_M:
                ax.axhspan(z[-1], TOP_M, color="#AAB6C1", alpha=.25, zorder=0)
            ax.tick_params(labelsize=10)

        ax = axes[0]
        ax.plot(rows["temperature_c"], z, "o-", ms=3.5, lw=2, color=METEO.temperature, label="T")
        ax.plot(rows["dewpoint_c"], z, "o-", ms=3.2, lw=1.8, color=METEO.dewpoint, label="Td")
        ax.axvline(0, color=METEO.freezing, lw=1, ls="--")
        ax.set_title("T / Td, °C", fontsize=13, fontweight="bold")
        ax.set_ylabel("Zg над рельефом, гп.м", fontsize=11)
        ax.xaxis.set_major_locator(MaxNLocator(4))
        ax.legend(loc="upper left", fontsize=10)

        ax = axes[1]
        rh = rows["relative_humidity_pct"].to_numpy(dtype=float)
        ax.plot(rh, z, "o-", ms=3.2, lw=2, color=METEO.humidity)
        ax.fill_betweenx(z, 0, rh, alpha=.16, color=METEO.humidity)
        ax.set_xlim(0, 100)
        ax.set_xticks([0, 50, 100])
        ax.set_title("RH, %", fontsize=13, fontweight="bold")

        ax = axes[2]
        speed = rows["wind_speed_ms"].to_numpy(dtype=float)
        ax.plot(speed, z, "o-", ms=3.2, lw=2, color=METEO.wind)
        ax.set_xlim(left=0)
        ax.xaxis.set_major_locator(MaxNLocator(4))
        ax.set_title("V, м/с", fontsize=13, fontweight="bold")

        ax = axes[3]
        ax.set_title("dd° / V", fontsize=13, fontweight="bold")
        ax.set_xlim(0, 1)
        ax.set_xticks([])
        # Select labels by displayed height spacing; objective curves retain every row.
        last = -1000.0
        for _, row in rows.iterrows():
            height = float(row["height_above_model_surface_gpm"])
            direction, velocity = float(row["wind_dir_deg"]), float(row["wind_speed_ms"])
            if height - last < 270 or not np.isfinite([direction, velocity]).all():
                continue
            ax.text(.50, height, f"{round(direction)%360:03d}° / {velocity:.1f}",
                    ha="center", va="center", fontsize=10, color=METEO.axis_text)
            last = height

        finite_speed = speed[np.isfinite(speed)]
        max_text = f"{max(finite_speed):.1f} м/с" if finite_speed.size else "нет данных"
        fig.text(.055, .088, f"Vmax в показанных узлах: {max_text}  ·  {len(rows)} уровней",
                 fontsize=12, fontweight="bold", color=METEO.axis_text)
        fig.text(.055, .057, "Серое: вне доступных изобарических узлов. Ветер — откуда.",
                 fontsize=9.5, color=METEO.axis_text)
        fig.text(.055, .034, "GFS data · Zg − Zg поверхности · исследовательский вариант",
                 fontsize=9.5, color=METEO.axis_text)
        fig.savefig(path, dpi=160, facecolor=METEO.figure_bg)
    finally:
        plt.close(fig)


def build_low_altitude_sample(point, run, lead=24):
    from diagnostic_profile import build_diagnostic_profile

    result = build_diagnostic_profile(run, lead, point.lat, point.lon,
                                      levels_hpa=LEVELS, include_surface_row=True)
    rows, zs, ps = lower_profile(result.dataframe)
    paths = []
    try:
        for suffix in (".png", ".csv"):
            handle = tempfile.NamedTemporaryFile(prefix="gfs_low_altitude_sample_", suffix=suffix, delete=False)
            paths.append(Path(handle.name))
            handle.close()
        png, csv = paths
        render_lower_profile(result, rows, zs, ps, png)
        columns = ["pressure_hpa", "geopotential_height_m", "height_above_model_surface_gpm",
                   "temperature_c", "dewpoint_c", "relative_humidity_pct",
                   "u_wind_ms", "v_wind_ms", "wind_dir_deg", "wind_speed_ms"]
        rows[columns].to_csv(csv, index=False, encoding="utf-8-sig")
        metadata = {
            "model": "GFS 0.25", "data_kind": "model", "source": "NOMADS GRIB Filter",
            "product": "low_altitude_research_sample", "experimental": True,
            "run_date": run.date, "run_cycle": run.cycle, "lead": lead,
            "valid_utc": result.valid_time_utc.isoformat(),
            "requested_lat": point.lat, "requested_lon": point.lon,
            "grid_lat": result.grid_lat, "grid_lon": result.grid_lon,
            "surface_zg_gpm": zs, "surface_pressure_hpa": ps,
            "height_coordinate": "Zg - model surface Zg; geopotential metres",
            "native_levels": rows["pressure_hpa"].tolist(),
            "coverage_gpm": [float(rows["height_above_model_surface_gpm"].min()),
                             float(rows["height_above_model_surface_gpm"].max())],
            "surface_wind_not_used": True, "no_extrapolation": True,
        }
        summary = (f"Нижняя атмосфера · 0–4000 гп.м над модельным рельефом\n"
                   f"GFS {run.date} {run.cycle}Z · +{lead} · {result.valid_time_utc:%d.%m %H:%M} UTC\n"
                   f"Рельеф Zg {zs:.0f} гп.м, Ps {ps:.1f} гПа, {len(rows)} уровней\n"
                   f"Исследовательский вариант · GFS data")
        return CommonProductResult(
            product="low_altitude_research_sample", summary=summary, metadata=metadata,
            attachments=[ProductAttachment("image", png, png.name, summary, "image/png"),
                         ProductAttachment("file", csv, csv.name, "Нативные уровни", "text/csv")],
        )
    except Exception:
        for path in paths:
            path.unlink(missing_ok=True)
        raise
