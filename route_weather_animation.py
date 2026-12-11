"""Route forecast exports with fixed-frame MP4/GIF and a local HTML player."""
from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import time
import zipfile
from pathlib import Path

from PIL import Image

from gfs_core import CACHE_DIR, GfsProfileError
from icing_io import check_cancel
from map_animation import _ffmpeg_command, _validate_mp4, _write_concat_list
from route_weather_html import write_route_weather_html
from route_weather_render import LAYERS, LAYER_NAMES, _validate, render_route_weather_frame, render_route_weather_overview


def _emit(callback, stage, message, **payload):
    if callback:
        callback({"stage": stage, "message": message, **payload})


def encode_route_frames(paths, destination, *, cancel_event=None, duration_ms=850):
    """Encode actual frames, preserving pauses. GIF is used when ffmpeg is absent."""
    check_cancel(cancel_event)
    if not paths:
        raise GfsProfileError("Нет кадров для карты маршрута")
    executable = shutil.which("ffmpeg")
    target = Path(destination).with_suffix(".mp4" if executable else ".gif")
    if executable:
        with tempfile.TemporaryDirectory(prefix="route_encode_") as directory:
            listing = Path(directory)/"frames.txt"
            _write_concat_list([Path(p) for p in paths], listing, duration_ms/1000)
            command = _ffmpeg_command(executable, listing, target, fps=8, crf=20)
            process = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
            try:
                started = time.monotonic()
                while process.poll() is None:
                    check_cancel(cancel_event)
                    if time.monotonic()-started > 180:
                        raise GfsProfileError("Кодирование карты превысило 3 минуты")
                    if cancel_event is not None:
                        cancel_event.wait(.1)
                    else:
                        time.sleep(.1)
                _, err = process.communicate()
                if process.returncode:
                    raise GfsProfileError("Не удалось создать видео карты маршрута. " + (err or "")[-240:])
                _validate_mp4(target)
            except BaseException:
                if process.poll() is None:
                    process.kill()
                    process.communicate()
                target.unlink(missing_ok=True)
                raise
        return target, "video/mp4"
    images = []
    try:
        for path in paths:
            check_cancel(cancel_event)
            with Image.open(path) as original:
                images.append(original.convert("P", palette=Image.Palette.ADAPTIVE, colors=192))
        images[0].save(target, save_all=True, append_images=images[1:], duration=duration_ms,
                       loop=0, disposal=2, optimize=False)
    except BaseException:
        target.unlink(missing_ok=True)
        raise
    finally:
        for image in images:
            image.close()
    return target, "image/gif"


def _manifest(data, layers, image_files):
    from weather_map_timing import route_signal_timings
    provenance = []
    for frame in data.frames:
        metadata = {key: value for key, value in frame.metadata.items() if not hasattr(value, "shape")}
        metadata["mask_counts"] = {key: int(value.sum()) for key, value in frame.metadata.items()
                                   if hasattr(value, "shape") and value.dtype.kind == "b"}
        provenance.append({"lead": frame.lead_hour, **metadata})
    return {"product": "route_map", "model": "GFS 0.25", "source": "NOMADS GRIB Filter",
            "run_utc": data.run.run_datetime_utc.isoformat(), "request": data.request,
            "origin": {"name": data.origin.label, "lat": data.origin.lat, "lon": data.origin.lon},
            "destination": {"name": data.destination.label, "lat": data.destination.lat, "lon": data.destination.lon},
            "bbox_w_e_s_n": list(data.bbox), "layers": list(layers),
            "leads": [f.lead_hour for f in data.frames],
            "valid_times_utc": [f.valid_time_utc.isoformat() for f in data.frames],
            "frames": {layer: [Path(p).name for p in paths] for layer, paths in image_files.items()},
            "provenance": provenance, "signal_timing_in_corridor": route_signal_timings(data),
            "movement": "successive model fields on a fixed grid; no advection or object tracking",
            "icing_level_hpa": data.request["level"], "wind_threshold_ms": data.request["wind"]}


def write_route_weather_outputs(data, output_dir=None, progress_callback=None, cancel_event=None):
    from route_weather_export import export_route_weather_csv
    frames = _validate(data)
    layers = LAYERS if data.request["layer"] == "all" else (data.request["layer"],)
    if any(layer not in LAYER_NAMES for layer in layers):
        raise GfsProfileError("Неизвестный слой карты маршрута")
    check_cancel(cancel_event)
    parent = Path(output_dir) if output_dir is not None else CACHE_DIR/"route_maps"
    parent.mkdir(parents=True, exist_ok=True)
    directory = Path(tempfile.mkdtemp(prefix=f"route_{data.run.date}_{data.run.cycle}_", dir=parent))
    outputs = []
    try:
        images = {}
        html_images = {}
        animations = {}
        total = len(layers)*len(frames)
        for layer in layers:
            images[layer] = []
            html_images[layer] = []
            for index, frame in enumerate(frames):
                check_cancel(cancel_event)
                number = sum(map(len, images.values()))+1
                _emit(progress_callback, "render", f"{LAYER_NAMES[layer]} · кадр {index+1}/{len(frames)}",
                      current=number, total=total, lead_hour=frame.lead_hour)
                target = directory/f"{layer}_f{frame.lead_hour:03d}.png"
                map_target = directory/f"{layer}_map_f{frame.lead_hour:03d}.png"
                render_route_weather_frame(data, frame, layer, target, previous=frames[index-1] if index else None,
                                           index=index, pixel_size=1120, map_path=map_target)
                images[layer].append(target)
                html_images[layer].append(map_target)
            if data.request["mode"] == "animation" and len(frames) > 1:
                _emit(progress_callback, "encode", "Создаю анимацию · " + LAYER_NAMES[layer])
                animations[layer] = encode_route_frames(images[layer], directory/f"{layer}.mp4", cancel_event=cancel_event)
        check_cancel(cancel_event)
        manifest = directory/"manifest.json"
        manifest.write_text(json.dumps(_manifest(data, layers, images), ensure_ascii=False, indent=2), encoding="utf-8")
        html = write_route_weather_html(data, images, directory/"route_player.html", map_images_by_layer=html_images)
        csv = export_route_weather_csv(data, directory/"route_weather.csv")
        first = images[layers[0]][0] if len(layers) == 1 else render_route_weather_overview(data, directory/"route_overview.png")
        outputs.append(("image", first, "image/png"))
        if len(layers) == 1:
            if animations:
                path, mime = animations[layers[0]]
                outputs.append(("animation", path, mime))
            outputs.extend((("file", csv, "text/csv"), ("file", html, "text/html")))
        else:
            archive = directory/"route_weather.zip"
            with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
                for path in (manifest, html, csv, first, *(p for paths in images.values() for p in paths),
                             *(p for p, _ in animations.values())):
                    check_cancel(cancel_event)
                    bundle.write(path, path.name)
            outputs.extend((("file", csv, "text/csv"), ("file", html, "text/html"), ("file", archive, "application/zip")))
        check_cancel(cancel_event)
        retained = {path for _, path, _ in outputs}
        # HTML and ZIP already embed the frames. Keep only the attachment paths
        # in this renderer-owned directory; the service removes its empty parent
        # after delivery, without touching the caller's output directory.
        for path in directory.iterdir():
            if path not in retained:
                path.unlink()
        return outputs
    except BaseException:
        shutil.rmtree(directory, ignore_errors=True)
        raise
