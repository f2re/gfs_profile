"""Run the real policy wiring in a cold interpreter, without live GFS or bots."""
from __future__ import annotations

import subprocess
import sys
import textwrap
import unittest
from pathlib import Path


class RouteServiceColdImportTests(unittest.TestCase):
    def test_common_service_resolves_current_policy_and_renderer(self):
        code = textwrap.dedent("""
            from dataclasses import dataclass
            from unittest.mock import patch

            import messenger.route_service as service
            import route_profile_contract as contract
            import route_profile_vertical_policy as policy

            @dataclass
            class Data:
                levels_hpa: tuple = (1000, 900)
                icing_score: object = "legacy icing"
                turbulence_score: object = "legacy turbulence"
                cloud_mask: object = "legacy cloud"

            fields = ("diagnostic icing", "diagnostic CAT", "diagnostic cloud")
            with (
                patch.object(contract, "_original_build_route_profile_data", side_effect=lambda *a, **k: Data()) as raw,
                patch.object(policy, "_diagnostic_arrays", return_value=fields) as diagnose,
                patch.object(contract, "recompute_objective_risk", side_effect=lambda data: data),
            ):
                for mode in ("simple", "pro"):
                    data = service.build_route_profile_data(None, None, None, 24, mode=mode)
                    assert (data.icing_score, data.turbulence_score, data.cloud_mask) == fields, mode
                assert raw.call_count == diagnose.call_count == 2
                assert policy._INSTALLED
                assert contract.surface_risk is policy.surface_risk
                assert contract.vertical_risk_for_point is policy.vertical_risk_for_point

            import route_profile_rendering as rendering
            marker = object()
            with patch.object(rendering, "write_route_profile_png", return_value=marker) as renderer:
                assert service.write_route_profile_png(data) is marker
                renderer.assert_called_once_with(data)
        """)
        result = subprocess.run(
            [sys.executable, "-c", code],
            cwd=Path(__file__).resolve().parents[1],
            capture_output=True,
            text=True,
            timeout=90,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
