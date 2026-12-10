from __future__ import annotations

import tempfile
from pathlib import Path

import numpy as np

from gfs_core import ProfileResult
from plot_style import METEO, add_footer, apply_meteo_rcparams, style_axis
from product_visual_style import GROUND, GROUND_TINT, finite

PRESSURE_TICKS = (1000, 925, 850, 700, 500, 300, 200, 100)
WIND_LEVELS = (1000, 925, 850, 700, 500, 300, 200)
PLOT_PRESSURE_BOTTOM = 1050.0
PLOT_PRESSURE_TOP = 100.0


def _safe_suffix(result: ProfileResult) -> str:
    suffix = f"_{result.run.date}_{result.run.cycle}_f{result.lead_hour:03d}_{result.grid_lat:.3f}_{result.grid_lon:.3f}.png"
    return suffix.replace("-", "m").replace(" ", "_")


def _height_km(row) -> float:
    return float(row.get("geopotential_height_km", float(row["geopotential_height_m"]) / 1000.0))


def _setup_pressure_axis(axis, df) -> None:
    axis.set_yscale("log")
    axis.set_ylim(PLOT_PRESSURE_BOTTOM, PLOT_PRESSURE_TOP)
    axis.set_yticks(PRESSURE_TICKS)
    labels = []
    for level in PRESSURE_TICKS:
        idx = (df["pressure_hpa"] - level).abs().idxmin()
        row = df.loc[idx]
        if abs(float(row["pressure_hpa"]) - level) <= 0.05:
            labels.append(f"{level} / {_height_km(row):.1f}")
        else:
            labels.append(str(level))
    axis.set_yticklabels(labels)
    style_axis(axis)
    axis.tick_params(labelsize=9)


def _mark_ground(axes, result):
    surface = getattr(getattr(result, "terrain", None), "surface", None)
    pressure = getattr(surface, "pressure_hpa", None)
    if not finite(pressure) or not PLOT_PRESSURE_TOP < pressure <= PLOT_PRESSURE_BOTTOM:
        return ""
    for ax in axes:
        ax.axhspan(pressure, PLOT_PRESSURE_BOTTOM, facecolor=GROUND_TINT, lw=0, zorder=1.6)
        ax.axhline(pressure, color=GROUND, linewidth=1.6, zorder=2.1)
    return f"Земля · {pressure:.0f} гПа"


def _nearest_rows(df, levels: tuple[int, ...], tolerance_hpa: float = 35.0):
    rows = []
    for level in levels:
        idx = (df["pressure_hpa"] - level).abs().idxmin()
        row = df.loc[idx]
        if abs(float(row["pressure_hpa"]) - level) <= tolerance_hpa:
            rows.append(row)
    return rows


def _profile_title(result: ProfileResult) -> str:
    data_label = "GFS data" if result.model_label.startswith("GFS") else f"{result.model_label} data"
    return (
        f"{result.location_name + ' · ' if result.location_name else ''}Вертикальный профиль · {result.model_label}\n"
        f"Расчёт {result.run.run_datetime_utc:%d.%m.%Y %H:%M UTC} · +{result.lead_hour} ч от расчёта · "
        f"узел {result.grid_lat:.2f}, {result.grid_lon:.2f}"
    )


def visible_profile(frame):
    """Only plotted pressure levels may determine the displayed scales."""
    pressure = frame["pressure_hpa"]
    return frame.loc[
        np.isfinite(pressure)
        & pressure.between(PLOT_PRESSURE_TOP, PLOT_PRESSURE_BOTTOM)
    ].sort_values("pressure_hpa", ascending=False).copy()


def _wind_max(frame):
    if "wind_speed_ms" not in frame:
        return None
    finite = frame.loc[np.isfinite(frame["wind_speed_ms"])]
    if finite.empty:
        return None
    row = finite.loc[finite["wind_speed_ms"].idxmax()]
    return float(row["wind_speed_ms"]), float(row["pressure_hpa"])


def _diagnostic_text(result: ProfileResult, df) -> str:
    lines = [f"Действителен {result.valid_time_utc:%d.%m.%Y %H:%M UTC}"]
    visible = _wind_max(df)
    full = _wind_max(result.dataframe)
    if visible is not None:
        lines.append(f"Макс. ветер на рисунке {visible[0]:.1f} м/с / {visible[1]:g} гПа")
    else:
        lines.append("Макс. ветер на рисунке: нет данных")
    if full is not None and not PLOT_PRESSURE_TOP <= full[1] <= PLOT_PRESSURE_BOTTOM:
        lines.append(f"Вне рисунка: макс. ветер {full[0]:.1f} м/с / {full[1]:g} гПа")
    return " · ".join(lines)


def write_profile_png(result: ProfileResult) -> Path:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    apply_meteo_rcparams(plt)

    df = visible_profile(result.dataframe)
    if df.empty:
        raise ValueError("Пустой профиль: нечего строить")

    tmp = tempfile.NamedTemporaryFile(prefix="gfs_profile", suffix=_safe_suffix(result), delete=False)
    out_path = Path(tmp.name)
    tmp.close()

    fig = None
    try:
        pressure = df["pressure_hpa"]
        fig, axes = plt.subplots(1, 4, figsize=(14.2, 7.6), sharey=True, facecolor=METEO.figure_bg)
        fig.suptitle(_profile_title(result), fontsize=14, fontweight="bold", color=METEO.axis_text)

        axes[0].plot(df["temperature_c"], pressure, label="T — температура", color=METEO.temperature, linewidth=2.35)
        if "dewpoint_c" in df:
            axes[0].plot(df["dewpoint_c"], pressure, label="Td — точка росы", color=METEO.dewpoint, linewidth=2.15)
        axes[0].axvline(0, linewidth=1.0, color=METEO.freezing, linestyle="--", alpha=0.82)
        axes[0].set_xlabel("T / Td, °C")
        axes[0].set_ylabel("Давление, гПа / высота над морем, км")
        axes[0].set_title("Температура и точка росы")
        axes[0].legend(loc="best", fontsize=8)

        axes[1].plot(df["relative_humidity_pct"], pressure, color=METEO.humidity, linewidth=2.1)
        axes[1].fill_betweenx(pressure, 0, df["relative_humidity_pct"], color=METEO.humidity, alpha=0.18)
        axes[1].set_xlabel("RH, %")
        axes[1].set_title("Относительная влажность")
        axes[1].set_xlim(0, 100)

        axes[2].plot(df["wind_speed_ms"], pressure, color=METEO.wind, linewidth=2.2)
        axes[2].fill_betweenx(pressure, 0, df["wind_speed_ms"], color="#94A3B8", alpha=0.18)
        axes[2].set_xlabel("V, м/с")
        axes[2].set_title("Скорость ветра")
        axes[2].set_xlim(left=0)

        rows = _nearest_rows(df, WIND_LEVELS)
        if rows:
            x = [0.42] * len(rows)
            p = [float(row["pressure_hpa"]) for row in rows]
            u = [float(row["u_wind_ms"]) for row in rows]
            v = [float(row["v_wind_ms"]) for row in rows]
            axes[3].barbs(x, p, u, v, length=6.3, linewidth=0.85, color=METEO.wind)
            for row in rows:
                axes[3].text(
                    0.66,
                    float(row["pressure_hpa"]),
                    f"{_height_km(row):.1f} км MSL  {int(round(float(row['wind_dir_deg']))) % 360:03d}° / {float(row['wind_speed_ms']):.1f}",
                    va="center",
                    fontsize=8,
                    color=METEO.axis_text,
                )
        axes[3].set_xlim(0, 1.55)
        axes[3].set_xticks([])
        axes[3].set_xlabel("Высота · направление / скорость")
        axes[3].set_title("Ветер")
        for axis in axes:
            _setup_pressure_axis(axis, df)
        ground = _mark_ground(axes, result)
        if ground:
            fig.text(.019, .046, ground, fontsize=9.3, color=GROUND, weight="bold",
                     bbox=dict(facecolor=GROUND_TINT, edgecolor=GROUND, pad=2))

        add_footer(fig, _diagnostic_text(result, df), y=0.045, fontsize=10)
        add_footer(fig, "Zg — геопотенциальная высота над уровнем моря · ветер — откуда, ° / м/с", fontsize=9)
        fig.tight_layout(rect=(0, 0.09, 1, 0.92))
        fig.savefig(out_path, dpi=170, bbox_inches="tight")
    except Exception:
        out_path.unlink(missing_ok=True)
        raise
    finally:
        if fig is not None:
            plt.close(fig)
    return out_path
