"""Verify the installed v1 overlay, not execution of LLM agents."""
from __future__ import annotations

import hashlib
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEAM = ROOT / "docs" / "agents" / "gfs-team"


def blob_hash(path):
    data = path.read_bytes()
    return hashlib.sha1(b"blob " + str(len(data)).encode("ascii") + b"\0" + data).hexdigest()


class AgentTeamInstallationTests(unittest.TestCase):
    def test_v1_overlay_is_complete_and_byte_identical(self):
        manifest = (ROOT / "docs" / "agent-work" / "gfs-team-v1.blobs").read_text(encoding="utf-8")
        entries = [line.split(" ", 1) for line in manifest.splitlines()]
        self.assertEqual(len(entries), 56)
        self.assertEqual(len({path for _, path in entries}), 56)
        for sha, rel in entries:
            with self.subTest(path=rel):
                path = ROOT / rel
                self.assertTrue(path.is_file())
                self.assertEqual(blob_hash(path), sha)

    def test_contract_and_evaluation_requirements_are_consistent(self):
        spec = json.loads((TEAM / "system-spec.json").read_text(encoding="utf-8"))
        cases = json.loads((TEAM / "evaluation" / "cases.json").read_text(encoding="utf-8"))
        self.assertEqual(spec["schema_version"], 2)
        self.assertEqual(spec["evaluations"], cases)
        requirements = {item["id"] for item in spec["requirements"]}
        self.assertEqual(len(requirements), 14)
        self.assertEqual({rid for case in cases for rid in case["criteria"]}, requirements)
        self.assertEqual(len(cases), 16)
        self.assertEqual(len(spec["roles"]), 5)
        for role in spec["roles"]:
            self.assertTrue((TEAM / role["prompt_file"]).is_file())
        for task in (ROOT / "docs" / "agent-work").glob("*/task.json"):
            with self.subTest(task=task):
                contract = json.loads(task.read_text(encoding="utf-8"))
                schema = json.loads((TEAM / "contracts" / "task.schema.json").read_text(encoding="utf-8"))
                self.assertEqual(set(contract), set(schema["required"]))
                self.assertTrue(set(contract["requirements"]) <= requirements)
                self.assertTrue(contract["owner_gate"] if contract["risk"] == "critical" else True)


if __name__ == "__main__":
    unittest.main()
