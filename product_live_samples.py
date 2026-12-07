"""Export actual common-service products for visual acceptance; no bot credentials.

Only live model input is used. Failed requests are recorded, never replaced by
synthetic data. Keep original PNG/CSV, summaries and machine-readable provenance.
Run in a fresh checkout with requirements.txt installed.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import traceback
from datetime import datetime, timezone
from pathlib import Path

from geocode import GeoPoint
from gfs_core import latest_available_run_for_lead
from messenger.profile_service import build_profile_product, cleanup_product_result


MOSCOW = GeoPoint(55.75, 37.62, "Москва", "acceptance")
TULA = GeoPoint(54.193, 37.617, "Тула", "acceptance")
MOUNTAIN = GeoPoint(43.35, 42.45, "Кавказ, горный контроль", "acceptance")
BBOX = (25.0, 50.0, 50.0, 65.0)


def progress(event):
    print(f"{event.stage}: {event.message}", flush=True)


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def export(out, name, builder):
    result = None
    receipt = {"product": name, "status": "failed", "files": []}
    try:
        print(f"=== {name} ===", flush=True)
        result = builder()
        files = []
        for i, attachment in enumerate(result.attachments):
            src = Path(attachment.path)
            dst = out / f"{name}_{i + 1}{src.suffix}"
            shutil.copyfile(src, dst)
            if dst.stat().st_size == 0:
                raise RuntimeError(f"Empty artifact: {dst.name}")
            entry = {"name": dst.name, "sha256": sha256(dst), "bytes": dst.stat().st_size,
                     "mime": attachment.mime_type}
            if dst.suffix.lower() == ".png":
                from PIL import Image
                with Image.open(dst) as im:
                    entry["dimensions"] = list(im.size)
                    im.verify()
            files.append(entry)
        if not any(f["name"].endswith(".png") for f in files):
            raise RuntimeError("No PNG produced")
        receipt.update(status="ok", files=files, metadata=result.metadata,
                       summary=result.summary, repeat_command=result.repeat_command)
        (out / f"{name}.txt").write_text(result.summary + "\n", encoding="utf-8")
        print(result.summary, flush=True)
    except Exception as exc:
        receipt["error"] = str(exc)
        traceback.print_exc()
    finally:
        if result is not None:
            cleanup_product_result(result)
    (out / f"{name}.json").write_text(json.dumps(receipt, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")
    return receipt["status"] == "ok"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--group", choices=("point", "time", "hazards"), required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    out = args.output
    out.mkdir(parents=True, exist_ok=True)
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    (out / "provenance.json").write_text(json.dumps({
        "git_head": head, "generated_utc": datetime.now(timezone.utc).isoformat(),
        "group": args.group, "input": "live model data only; not observations",
        "source": "NOMADS for GFS-native services; meteogram uses configured GFS provider",
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    run = latest_available_run_for_lead(36)
    print(f"Pinned GFS run {run.date} {run.cycle}Z, +36 available", flush=True)
    if args.group == "point":
        from messenger.aero_service import build_aero_product_result
        from low_altitude_sample import build_low_altitude_sample
        tasks = [
            ("profile", lambda: build_profile_product(MOSCOW, 24, run=run, progress_callback=progress)),
            ("aero", lambda: build_aero_product_result(MOSCOW, 24, run=run, progress_callback=progress)),
            ("low_altitude_research", lambda: build_low_altitude_sample(MOSCOW, run, 24)),
            ("low_altitude_mountain", lambda: build_low_altitude_sample(MOUNTAIN, run, 24)),
        ]
    elif args.group == "time":
        from messenger.cloudgram_service import build_cloudgram_product_result
        from messenger.windgram_service import build_windgram_product_result
        from messenger.meteogram_service import build_meteogram_product_result
        tasks = [
            ("cloudgram_pro", lambda: build_cloudgram_product_result(MOSCOW, 24, 36, 3, mode="pro", run=run, progress_callback=progress)),
            ("windgram", lambda: build_windgram_product_result(MOSCOW, 24, 36, 3, run=run, progress_callback=progress)),
            ("meteogram", lambda: build_meteogram_product_result(MOSCOW, source_id="gfs", days=2, progress_callback=progress)),
        ]
    else:
        from icing_config import IcingRequest
        from messenger.icing_service import build_icing_product_result
        from messenger.map_service import build_map_product_result
        from messenger.route_service import build_route_product_result, build_route_profile_data
        from route_profile_mobile import render_route_page
        from messenger.contracts import CommonProductResult, ProductAttachment
        def icing(product):
            return build_icing_product_result(
                IcingRequest(product=product, lead=24, bbox=BBOX, run=run, point=(MOSCOW.lat, MOSCOW.lon)),
                progress_callback=progress,
            )
        def focus_route():
            data = build_route_profile_data(run, MOSCOW, TULA, 24, mode="pro", spatial_step_km=50)
            path = render_route_page(data, tuple(range(min(5, len(data.waypoints)))), kind="core", top=2000)
            summary = "Исследовательское увеличение 0–2 км; R относится к общему слою 0–4 км"
            return CommonProductResult(product="route_focus_research", summary=summary,
                attachments=[ProductAttachment("image",path,path.name,summary,"image/png")],
                metadata={"experimental": True, "model":"GFS 0.25","run_date":run.date,"run_cycle":run.cycle,
                          "display_domain_gpm":[0,2000],"risk_domain_gpm":[0,4000]})
        tasks = [
            ("route_focus_2km", focus_route),
            ("icing_composite", lambda: icing("composite")),
            ("icing_godske_sum", lambda: icing("godske_sum")),
            ("route_pro", lambda: build_route_product_result(MOSCOW, TULA, 24, mode="pro", spatial_step_km=50, run=run, progress_callback=progress)),
            ("route_simple", lambda: build_route_product_result(MOSCOW, TULA, 24, mode="simple", spatial_step_km=50, run=run, progress_callback=progress)),
            ("map", lambda: build_map_product_result(MOSCOW, 24, 24, mode="single", radius_km=100, basemap="basic", run=run, progress_callback=progress)),
        ]
    states = [export(out, name, builder) for name, builder in tasks]
    print(f"Products successful: {sum(states)}/{len(states)}", flush=True)
    return 0 if all(states) else 1


if __name__ == "__main__":
    raise SystemExit(main())
