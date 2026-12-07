from __future__ import annotations

"""Display-only resampling for the route profile.

The objective risk and all exported values remain on the source GFS grid. This
module creates a separate display grid used only by the PNG renderer.
"""

from dataclasses import dataclass
import math

import numpy as np
from scipy.interpolate import PchipInterpolator
from scipy.ndimage import gaussian_filter, label

from route_profile import RouteProfileData


@dataclass(frozen=True)
class RouteDisplayGrid:
    x_km: np.ndarray
    pressure_hpa: np.ndarray
    temperature_c: np.ndarray
    humidity_pct: np.ndarray
    wind_speed_ms: np.ndarray
    u_wind_ms: np.ndarray
    v_wind_ms: np.ndarray
    along_track_wind_ms: np.ndarray
    cloud_intensity: np.ndarray
    icing_intensity: np.ndarray
    turbulence_intensity: np.ndarray

    @property
    def cloud_mask(self) -> np.ndarray:
        return self.cloud_intensity >= 0.40

    @property
    def icing_mask(self) -> np.ndarray:
        return self.icing_intensity >= 0.48

    @property
    def turbulence_mask(self) -> np.ndarray:
        return self.turbulence_intensity >= 0.52


def _interpolate_rows(values: np.ndarray, src: np.ndarray, dst: np.ndarray, *, method: str) -> np.ndarray:
    src = np.asarray(src, dtype=float)
    dst = np.asarray(dst, dtype=float)
    array = np.asarray(values, dtype=float)
    result = np.full((array.shape[0], dst.size), np.nan, dtype=float)
    order = np.argsort(src)
    src_sorted = src[order]

    for row_index, row in enumerate(array):
        row_sorted = row[order]
        valid = np.isfinite(src_sorted) & np.isfinite(row_sorted)
        count = int(np.sum(valid))
        if count == 0:
            continue
        if count == 1:
            result[row_index, :] = float(row_sorted[valid][0])
            continue
        x_valid = src_sorted[valid]
        y_valid = row_sorted[valid]
        if method == "linear":
            interpolated = np.interp(dst, x_valid, y_valid)
        else:
            interpolator = PchipInterpolator(x_valid, y_valid, extrapolate=False)
            interpolated = np.asarray(interpolator(dst), dtype=float)
            interpolated[dst < x_valid[0]] = y_valid[0]
            interpolated[dst > x_valid[-1]] = y_valid[-1]
        result[row_index, :] = interpolated
    return result


def _resample_field(
    values: np.ndarray,
    x_source: np.ndarray,
    x_target: np.ndarray,
    pressure_source: np.ndarray,
    pressure_target: np.ndarray,
    *,
    method: str = "pchip",
) -> np.ndarray:
    horizontal = _interpolate_rows(np.asarray(values, dtype=float), x_source, x_target, method=method)
    vertical = _interpolate_rows(horizontal.T, pressure_source, pressure_target, method=method).T
    return vertical


def _smooth_nan(values: np.ndarray, sigma: tuple[float, float]) -> np.ndarray:
    array = np.asarray(values, dtype=float)
    valid = np.isfinite(array)
    if not valid.any():
        return np.full_like(array, np.nan, dtype=float)
    numerator = gaussian_filter(np.where(valid, array, 0.0), sigma=sigma, mode="nearest")
    denominator = gaussian_filter(valid.astype(float), sigma=sigma, mode="nearest")
    return np.divide(numerator, denominator, out=np.full_like(array, np.nan), where=denominator > 1e-5)


def _remove_small_components(mask: np.ndarray, minimum_pixels: int) -> np.ndarray:
    values = np.asarray(mask, dtype=bool)
    labels, count = label(values, structure=np.ones((3, 3), dtype=int))
    result = np.zeros_like(values, dtype=bool)
    for component in range(1, count + 1):
        selected = labels == component
        if int(np.sum(selected)) >= int(minimum_pixels):
            result |= selected
    return result


def _clean_probability(
    values: np.ndarray,
    *,
    sigma: tuple[float, float],
    support_threshold: float,
    minimum_pixels: int,
) -> np.ndarray:
    """Smooth without morphological closing that bridges unrelated zones."""

    smoothed = np.clip(np.nan_to_num(_smooth_nan(values, sigma), nan=0.0), 0.0, 1.0)
    support = _remove_small_components(smoothed >= support_threshold, minimum_pixels)
    # Keep a narrow antialiased fringe around retained components, but never
    # invent a bridge between disconnected source regions.
    fringe = gaussian_filter(support.astype(float), sigma=(0.35, 0.65), mode="nearest")
    return np.where(fringe >= 0.08, smoothed, 0.0)


def _forward_bearing_deg(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dl = math.radians(lon2 - lon1)
    y = math.sin(dl) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return (math.degrees(math.atan2(y, x)) + 360.0) % 360.0


def route_bearings_deg(data: RouteProfileData) -> np.ndarray:
    points = tuple(data.waypoints)
    if len(points) <= 1:
        return np.zeros(len(points), dtype=float)
    segment = np.asarray(
        [
            _forward_bearing_deg(
                points[index].lat,
                points[index].lon,
                points[index + 1].lat,
                points[index + 1].lon,
            )
            for index in range(len(points) - 1)
        ],
        dtype=float,
    )
    bearings = np.empty(len(points), dtype=float)
    bearings[0] = segment[0]
    bearings[-1] = segment[-1]
    if len(points) > 2:
        left = np.radians(segment[:-1])
        right = np.radians(segment[1:])
        bearings[1:-1] = np.degrees(
            np.arctan2(np.sin(left) + np.sin(right), np.cos(left) + np.cos(right))
        ) % 360.0
    return bearings


def _display_shape(data: RouteProfileData, mode: str) -> tuple[int, int]:
    distance = max(1.0, float(data.total_distance_km))
    if mode == "simple":
        x_count = int(np.clip(math.ceil(distance / 6.0) + 1, 150, 420))
        pressure_count = 91
    else:
        x_count = max(
            len(data.waypoints),
            int(np.clip(math.ceil(distance / 10.0) + 1, 120, 360)),
        )
        pressure_count = 73
    return x_count, pressure_count


def build_route_display_grid(data: RouteProfileData, mode: str | None = None) -> RouteDisplayGrid:
    mode_name = (mode or data.mode).strip().lower()
    if mode_name not in {"simple", "pro"}:
        raise ValueError("mode must be simple or pro")

    x_source = np.asarray([point.distance_km for point in data.waypoints], dtype=float)
    pressure_source = np.asarray(data.levels_hpa, dtype=float)
    x_count, pressure_count = _display_shape(data, mode_name)
    x_target = np.linspace(0.0, max(1.0, float(data.total_distance_km)), x_count)
    pressure_target = np.linspace(float(np.max(pressure_source)), float(np.min(pressure_source)), pressure_count)

    # Never turn a removed native level into a drawable value. A dense
    # display cell is supported only by valid adjacent native coordinates.
    native_support = np.isfinite(data.height_m)
    def support(valid):
        coverage = _resample_field(valid.astype(float), x_source, x_target,
                                   pressure_source, pressure_target, method="linear")
        return coverage >= 1.0 - 1e-9

    masks = {}
    def resample(name, values, method="pchip"):
        values = np.asarray(values, dtype=float)
        valid = native_support & np.isfinite(values)
        masks[name] = support(valid)
        field = _resample_field(np.where(valid, values, np.nan), x_source, x_target,
                                pressure_source, pressure_target, method=method)
        return np.where(masks[name], field, np.nan)

    fields = {
        "temperature": resample("temperature", data.temperature_c),
        "humidity": resample("humidity", data.humidity_pct),
        "wind": resample("wind", data.wind_speed_ms),
        "u": resample("u", data.u_wind_ms),
        "v": resample("v", data.v_wind_ms),
        "cloud_source": resample("cloud_source", data.cloud_mask.astype(float), "linear"),
        "icing_source": resample("icing_source", np.asarray(data.icing_score, dtype=float) / 3.0, "linear"),
        "turbulence_source": resample("turbulence_source", np.asarray(data.turbulence_score, dtype=float) / 3.0, "linear"),
    }

    bearings = np.radians(route_bearings_deg(data))
    along_source = data.u_wind_ms * np.sin(bearings)[None, :] + data.v_wind_ms * np.cos(bearings)[None, :]
    fields["along"] = resample("along", along_source)

    if mode_name == "simple":
        scalar_sigma = (0.65, 1.35)
        wind_sigma = (0.45, 0.95)
        probability_sigma = (0.65, 1.45)
        minimum_pixels = 10
    else:
        scalar_sigma = (0.30, 0.65)
        wind_sigma = (0.25, 0.55)
        probability_sigma = (0.35, 0.70)
        minimum_pixels = 3

    temperature = _smooth_nan(fields["temperature"], scalar_sigma)
    humidity = np.clip(_smooth_nan(fields["humidity"], scalar_sigma), 0.0, 100.0)
    wind_speed = np.maximum(0.0, _smooth_nan(fields["wind"], wind_sigma))
    u_wind = _smooth_nan(fields["u"], wind_sigma)
    v_wind = _smooth_nan(fields["v"], wind_sigma)
    along_wind = _smooth_nan(fields["along"], wind_sigma)

    rh_cloud = np.clip((humidity - 78.0) / 18.0, 0.0, 1.0)
    cloud_seed = np.maximum(fields["cloud_source"] * 0.90, rh_cloud * 0.76)
    cloud_intensity = _clean_probability(cloud_seed, sigma=probability_sigma, support_threshold=0.22, minimum_pixels=minimum_pixels)
    icing_intensity = _clean_probability(fields["icing_source"], sigma=probability_sigma, support_threshold=0.18, minimum_pixels=minimum_pixels)
    turbulence_intensity = _clean_probability(fields["turbulence_source"], sigma=probability_sigma, support_threshold=0.18, minimum_pixels=minimum_pixels)

    # Smoothing may spread values into holes; enforce support a second time.
    temperature = np.where(masks["temperature"], temperature, np.nan)
    humidity = np.where(masks["humidity"], humidity, np.nan)
    wind_speed = np.where(masks["wind"], wind_speed, np.nan)
    u_wind = np.where(masks["u"], u_wind, np.nan)
    v_wind = np.where(masks["v"], v_wind, np.nan)
    along_wind = np.where(masks["along"], along_wind, np.nan)
    cloud_intensity = np.where(masks["cloud_source"] & masks["humidity"], cloud_intensity, np.nan)
    icing_intensity = np.where(masks["icing_source"], icing_intensity, np.nan)
    turbulence_intensity = np.where(masks["turbulence_source"], turbulence_intensity, np.nan)

    return RouteDisplayGrid(
        x_km=x_target,
        pressure_hpa=pressure_target,
        temperature_c=temperature,
        humidity_pct=humidity,
        wind_speed_ms=wind_speed,
        u_wind_ms=u_wind,
        v_wind_ms=v_wind,
        along_track_wind_ms=along_wind,
        cloud_intensity=cloud_intensity,
        icing_intensity=icing_intensity,
        turbulence_intensity=turbulence_intensity,
    )
