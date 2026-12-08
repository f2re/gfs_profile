from __future__ import annotations

import hashlib
import importlib.util
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from urllib.request import Request


MODULE_PATH = Path(__file__).resolve().parents[1] / "release" / "publish_gfs.py"
spec = importlib.util.spec_from_file_location("gfs_release_gate", MODULE_PATH)
gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate)
SHA = "a" * 40
REPOSITORY = "f2re/gfs_profile"


def run_fixture():
    return {"id": 100, "event": "push", "head_branch": "main", "head_sha": SHA,
            "status": "completed", "conclusion": "success", "path": gate.TEST_WORKFLOW,
            "repository": {"full_name": REPOSITORY}, "head_repository": {"full_name": REPOSITORY},
            "workflow_id": 42, "run_attempt": 1,
            "html_url": f"https://github.com/{REPOSITORY}/actions/runs/100"}


def job_fixtures():
    return [{"id": index, "run_id": 100, "head_sha": SHA, "name": name,
             "status": "completed", "conclusion": "success", "run_attempt": 1}
            for index, name in enumerate(gate.REQUIRED_JOBS, 1)]


class FakeApi:
    repository = REPOSITORY

    def __init__(self, responses):
        self.responses, self.calls = responses, []

    def request(self, path, **kwargs):
        self.calls.append((path, kwargs))
        value = self.responses[path]
        if isinstance(value, Exception):
            raise value
        return value


class PublishingApi:
    repository = REPOSITORY

    def __init__(self, sha, *, fail_upload=False, advance_main=False):
        self.sha, self.fail_upload, self.advance_main = sha, fail_upload, advance_main
        self.release, self.assets, self.calls, self.main_reads = None, [], [], 0

    def request(self, path, *, method="GET", payload=None):
        self.calls.append((method, path))
        base = path.split("?", 1)[0]
        if base == "actions/runs/100":
            return dict(run_fixture(), head_sha=self.sha)
        if base == "actions/workflows/42":
            return {"id": 42, "path": gate.TEST_WORKFLOW}
        if base == "actions/runs/100/jobs":
            return {"jobs": [dict(job, head_sha=self.sha) for job in job_fixtures()]}
        if base == "git/ref/heads/main":
            self.main_reads += 1
            sha = "b" * 40 if self.advance_main and self.main_reads >= 3 else self.sha
            return {"object": {"type": "commit", "sha": sha}}
        if base.startswith("releases/tags/"):
            raise gate.ApiError(404)
        if base.startswith("git/ref/tags/"):
            if self.release is None or self.release["draft"]:
                raise gate.ApiError(404)
            return {"ref": "refs/" + base.removeprefix("git/ref/"), "object": {"type": "commit", "sha": self.sha}}
        if base == "releases" and method == "GET":
            return []
        if base == "releases" and method == "POST":
            self.release = dict(payload, id=1)
            return self.release.copy()
        if base == "releases/1/assets":
            return self.assets
        if base == "releases/1":
            if method == "PATCH":
                self.release.update(payload)
                self.release.update(published_at="2026-12-08T12:00:00Z", html_url="https://github.com/test/release")
            return self.release.copy()
        raise AssertionError(f"Unexpected API request: {method} {path}")

    def upload(self, release_id, path):
        self.calls.append(("UPLOAD", path.name))
        if self.fail_upload:
            raise gate.GateError("Simulated upload failure")
        self.assets.append({"id": len(self.assets) + 1, "name": path.name, "state": "uploaded",
                            "size": path.stat().st_size, "digest": "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()})


class GfsReleaseGateTests(unittest.TestCase):
    def _repository(self, directory):
        root = Path(directory) / "repo"
        (root / "release").mkdir(parents=True)
        def git(*args):
            return subprocess.check_output(["git", *args], cwd=root, text=True).strip()
        git("init", "-q")
        git("config", "user.name", "Gate test")
        git("config", "user.email", "gate-test@example.invalid")
        (root / "release/GFS_VERSION").write_text("v2026.12.08-gfs.1\n")
        (root / "release/GFS_NOTES.md").write_text("Reviewed release notes\n")
        git("add", "release")
        git("commit", "-qm", "test: create isolated release source")
        return root, git("rev-parse", "HEAD")

    def test_run_must_be_successful_push_from_own_main_and_exact_tests_workflow(self):
        run = run_fixture()
        workflow = {"id": 42, "path": gate.TEST_WORKFLOW}
        gate.validate_run(run, REPOSITORY, 100, SHA, workflow)
        changes = {"event": "pull_request", "head_branch": "feature", "head_sha": "b" * 40,
                   "conclusion": "failure", "status": "in_progress", "path": ".github/workflows/fake.yml",
                   "head_repository": {"full_name": "attacker/fork"},
                   "repository": {"full_name": "attacker/fork"}, "id": 101, "run_attempt": 0}
        for key, value in changes.items():
            with self.subTest(key=key), self.assertRaises(gate.GateError):
                gate.validate_run(dict(run, **{key: value}), REPOSITORY, 100, SHA, workflow)
        with self.assertRaises(gate.GateError):
            gate.validate_run(run, REPOSITORY, 100, SHA, {"id": 41, "path": gate.TEST_WORKFLOW})
        with self.assertRaises(gate.GateError):
            gate.validate_run(run, REPOSITORY, 100, SHA, {"id": 42, "path": ".github/workflows/fake.yml"})

    def test_missing_failed_and_skipped_jobs_block(self):
        with self.assertRaises(gate.GateError):
            gate.validate_jobs(run_fixture(), job_fixtures()[:-1])
        for conclusion in ("failure", "skipped", "cancelled", None):
            jobs = job_fixtures()
            jobs[-1]["conclusion"] = conclusion
            with self.subTest(conclusion=conclusion), self.assertRaises(gate.GateError):
                gate.validate_jobs(run_fixture(), jobs)

    def test_latest_failure_wins_and_failed_job_retry_can_reuse_other_passes(self):
        run = dict(run_fixture(), run_attempt=2)
        jobs = job_fixtures()
        newer = dict(jobs[-1], id=10, run_attempt=2, conclusion="failure")
        with self.assertRaises(gate.GateError):
            gate.validate_jobs(run, jobs + [newer])
        newer["conclusion"] = "success"
        selected = gate.validate_jobs(run, jobs + [newer])
        self.assertEqual(selected["live-gfs-smoke"]["id"], 10)
        self.assertEqual(selected["unittest (3.10)"]["run_attempt"], 1)
        # API representations without attempts must still choose the newer job ID.
        for job in jobs + [newer]:
            job.pop("run_attempt", None)
        newer["conclusion"] = "failure"
        with self.assertRaises(gate.GateError):
            gate.validate_jobs(run, jobs + [newer])

    def test_job_from_other_head_or_run_is_rejected(self):
        for key, value in (("head_sha", "b" * 40), ("run_id", 101), ("run_attempt", 3)):
            jobs = job_fixtures()
            jobs[0][key] = value
            with self.subTest(key=key), self.assertRaises(gate.GateError):
                gate.validate_jobs(run_fixture(), jobs)

    def test_version_is_calendar_shaped_and_allows_leading_zero_sequence(self):
        self.assertEqual(gate.validate_version("v2026.12.08-gfs.01\n"), "v2026.12.08-gfs.01")
        for value in ("v2026.12.08-wn3.rc1", "v2026.2.08-gfs.1", "v2026.02.30-gfs.1",
                      "v2026.12.08-gfs.0", "../v2026.12.08-gfs.1", "v2026.12.08-gfs.1\nother"):
            with self.subTest(value=value), self.assertRaises(gate.GateError):
                gate.validate_version(value)
        with self.assertRaises(gate.GateError):
            gate.full_sha("abcdef1")

    def test_only_http_404_is_missing(self):
        self.assertIsNone(gate.optional_get(FakeApi({"test": gate.ApiError(404)}), "test"))
        for status in (401, 403, 429, 500, 503):
            with self.subTest(status=status), self.assertRaises(gate.ApiError):
                gate.optional_get(FakeApi({"test": gate.ApiError(status)}), "test")
        api = gate.GithubApi(REPOSITORY, "unit-test-placeholder")
        api.opener = Mock()
        api.opener.open.side_effect = HTTPError("https://api.github.com/test", 403, "Forbidden", {}, None)
        with self.assertRaises(gate.ApiError) as error:
            api.request("test")
        self.assertEqual(error.exception.status, 403)

    def test_stale_main_skips_before_reading_release_marker_or_writing(self):
        api = FakeApi({"actions/runs/100": run_fixture(),
                       "actions/workflows/42": {"id": 42, "path": gate.TEST_WORKFLOW},
                       "actions/runs/100/jobs?filter=all&per_page=100&page=1": {"jobs": job_fixtures()},
                       "git/ref/heads/main": {"object": {"type": "commit", "sha": "b" * 40}}})
        with patch.object(gate, "git", side_effect=[SHA, ""]) as git:
            text = gate.publish(Path("unused"), api, 100, SHA)
        self.assertIn("Skipped", text)
        self.assertEqual(git.call_count, 2)
        self.assertTrue(all(kwargs.get("method", "GET") == "GET" for _, kwargs in api.calls))

    def test_existing_release_is_never_overwritten(self):
        self.assertEqual(gate.existing_release_action(None, None, ancestor=False), "create")
        stable = {"draft": False, "prerelease": False, "published_at": "2026-12-08T12:00:00Z"}
        self.assertEqual(gate.existing_release_action(stable, SHA, ancestor=True), "skip")
        for release, tag, ancestor in ((None, SHA, True), ({"draft": True}, None, False),
                                       (stable, None, False), (stable, SHA, False),
                                       (dict(stable, published_at=None), SHA, True),
                                       (dict(stable, prerelease=True), SHA, True)):
            with self.subTest(release=release, tag=tag), self.assertRaises(gate.GateError):
                gate.existing_release_action(release, tag, ancestor=ancestor)

    def test_annotated_tag_is_peeled_to_commit(self):
        tag = "v2026.12.08-gfs.1"
        api = FakeApi({f"git/ref/tags/{tag}": {"ref": f"refs/tags/{tag}", "object": {"type": "tag", "sha": "b" * 40}},
                       f"git/tags/{'b' * 40}": {"object": {"type": "commit", "sha": SHA}}})
        self.assertEqual(gate.resolve_tag(api, tag), SHA)

    def test_asset_verification_rejects_wrong_names_sizes_states_and_hashes(self):
        digest = hashlib.sha256(b"source").hexdigest()
        manifest = {"source.zip": {"size": 6, "sha256": digest}}
        good = {"id": 1, "name": "source.zip", "size": 6, "state": "uploaded", "digest": "sha256:" + digest}
        path = "releases/1/assets?per_page=100&page=1"
        gate.verify_assets(FakeApi({path: [good]}), 1, manifest)
        for key, value in (("name", "foreign.zip"), ("size", 7), ("state", "starter"), ("digest", "sha256:" + "0" * 64)):
            with self.subTest(key=key), self.assertRaises(gate.GateError):
                gate.verify_assets(FakeApi({path: [dict(good, **{key: value})]}), 1, manifest)
        fallback = FakeApi({path: [dict(good, digest=None)]})
        fallback.asset_sha256 = Mock(return_value=digest)
        gate.verify_assets(fallback, 1, manifest)
        fallback.asset_sha256.assert_called_once_with(1, 6)

    def test_asset_redirect_drops_token_and_requires_https(self):
        request = Request("https://api.github.com/test", headers={"Authorization": "Bearer placeholder"})
        handler = gate.DownloadRedirects()
        redirected = handler.redirect_request(request, None, 302, "Found", {}, "https://storage.example/asset")
        self.assertFalse(redirected.has_header("Authorization"))
        with self.assertRaises(gate.GateError):
            handler.redirect_request(request, None, 302, "Found", {}, "http://storage.example/asset")

    def test_source_package_pins_commit_and_checksums_without_untracked_files(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "repo"
            root.mkdir()
            def git(*args):
                return subprocess.check_output(["git", *args], cwd=root, text=True).strip()
            git("init", "-q")
            git("config", "user.name", "Gate test")
            git("config", "user.email", "gate-test@example.invalid")
            (root / "source.txt").write_text("reviewed\n")
            git("add", "source.txt")
            git("commit", "-qm", "test: create isolated source")
            (root / "untracked.txt").write_text("must not ship\n")
            directory = Path(temporary) / "package"
            directory.mkdir()
            run = dict(run_fixture(), head_sha=git("rev-parse", "HEAD"))
            manifest = gate.package_source(root, directory, "v2026.12.08-gfs.1", run,
                                           {item["name"]: item for item in job_fixtures()})
            import zipfile
            with zipfile.ZipFile(directory / "source.zip") as archive:
                self.assertEqual(archive.namelist(), ["source.txt"])
            provenance = json.loads((directory / "PROVENANCE.json").read_text())
            self.assertEqual(provenance["source_commit"], run["head_sha"])
            self.assertEqual(provenance["tested_tree"], git("rev-parse", "HEAD^{tree}"))
            self.assertFalse(provenance["production_deployed"])
            for name, item in manifest.items():
                self.assertEqual(item["sha256"], hashlib.sha256((directory / name).read_bytes()).hexdigest())

    def test_publish_happens_only_after_all_assets_are_verified(self):
        with tempfile.TemporaryDirectory() as temporary:
            root, sha = self._repository(temporary)
            api = PublishingApi(sha)
            message = gate.publish(root, api, 100, sha)
            self.assertIn("Published and verified", message)
            self.assertFalse(api.release["draft"])
            self.assertEqual(len(api.assets), 4)
            publish_index = api.calls.index(("PATCH", "releases/1"))
            upload_indices = [index for index, (method, _) in enumerate(api.calls) if method == "UPLOAD"]
            self.assertLess(max(upload_indices), publish_index)
            self.assertTrue(any("releases/1/assets" in path for method, path in api.calls[max(upload_indices) + 1:publish_index]))

    def test_upload_failure_or_main_advance_preserves_draft_without_publication(self):
        for options in ({"fail_upload": True}, {"advance_main": True}):
            with self.subTest(options=options), tempfile.TemporaryDirectory() as temporary:
                root, sha = self._repository(temporary)
                api = PublishingApi(sha, **options)
                with self.assertRaises(gate.GateError):
                    gate.publish(root, api, 100, sha)
                self.assertTrue(api.release["draft"])
                self.assertFalse(any(method == "PATCH" for method, _ in api.calls))


if __name__ == "__main__":
    unittest.main()
