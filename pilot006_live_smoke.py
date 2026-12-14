"""Real NOAA subset smoke; only executed by the live CI job, not offline tests."""
from datetime import timedelta
from types import SimpleNamespace

import numpy as np

from icing_config import ICING_LEVELS_HPA
from icing_io import load_icing_input
from icing_research import column_from_input, point_request, route_columns


def run_pilot006_smoke(*profiles):
    for profile in profiles:
        run, lead = profile.run, profile.lead_hour
        lat, lon = profile.grid_lat, profile.grid_lon
        wide = load_icing_input(point_request(run, lead, lat, lon, width=.5))
        map_col = column_from_input(wide, lat, lon)
        point = SimpleNamespace(index=0, grid_lat=lat, grid_lon=lon, lead_hour=lead,
                                valid_time_utc=run.run_datetime_utc + timedelta(hours=lead))
        route = SimpleNamespace(run=run, waypoints=[point])
        route_col, = route_columns(route)
        if route_col.key != map_col.key:
            raise RuntimeError("PILOT-006: mismatched map/route key")
        for map_row, route_row in zip(map_col.rows, route_col.rows):
            for key, value in map_row.items():
                if key == "source_files":  # different subset cache receipts are expected
                    continue
                other = route_row[key]
                if isinstance(value, float) and isinstance(other, float):
                    if not np.isclose(value, other, rtol=1e-8, atol=1e-10):
                        raise RuntimeError(f"PILOT-006: {lead=} {map_row['pressure_hpa']=} {key}: {value} != {other}")
                elif value != other:
                    raise RuntimeError(f"PILOT-006: {lead=} {key}: {value} != {other}")
        if not any(row["terrain_status"] == "present" and row["sfip_index_0_100"] != "" for row in map_col.rows):
            raise RuntimeError("PILOT-006: no valid research SFIP nodes")
        print(f"PILOT-006: +{lead} {lat},{lon}: {len(map_col.rows)} native rows; map/route tile parity PASS")
