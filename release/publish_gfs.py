#!/usr/bin/env python3
"""Publish only a successful push-to-main tests run, without rerunning CI.

The reviewed workflow reads no pull-request artifacts or caches. It packages the
exact tested Git commit, fills a new draft, verifies every asset, then publishes.
An existing draft/tag is never overwritten or repaired automatically.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from datetime import date
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


TEST_WORKFLOW = ".github/workflows/tests.yml"
REQUIRED_JOBS = ("unittest (3.10)", "unittest (3.11)", "live-gfs-smoke")
VERSION_PATH = "release/GFS_VERSION"
NOTES_PATH = "release/GFS_NOTES.md"
SHA_PATTERN = re.compile(r"[0-9a-f]{40}\Z")
VERSION_PATTERN = re.compile(r"v([0-9]{4})\.([0-9]{2})\.([0-9]{2})-gfs\.([0-9]+)\Z")


class GateError(RuntimeError):
    pass


class ApiError(GateError):
    def __init__(self, status: int):
        self.status = status
        super().__init__(f"GitHub API HTTP {status}")


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class DownloadRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urlsplit(newurl).scheme != "https":
            raise GateError("Release-asset download redirected outside HTTPS")
        redirected = super().redirect_request(req, fp, code, msg, headers, newurl)
        if redirected is not None:
            redirected.remove_header("Authorization")
        return redirected


class GithubApi:
    def __init__(self, repository: str, token: str):
        if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository):
            raise GateError("Invalid repository identity")
        if not token:
            raise GateError("Missing Actions token")
        self.repository = repository
        self.token = token
        self.opener = build_opener(NoRedirects())

    def _headers(self, accept="application/vnd.github+json"):
        return {"Authorization": f"Bearer {self.token}", "Accept": accept,
                "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "gfs-release-gate"}

    def _json(self, url: str, method="GET", data=None, content_type="application/json"):
        headers = self._headers()
        if data is not None:
            headers["Content-Type"] = content_type
        request = Request(url, data=data, headers=headers, method=method)
        try:
            with self.opener.open(request, timeout=60) as response:
                body = response.read()
        except HTTPError as exc:
            raise ApiError(exc.code) from None
        except (URLError, TimeoutError):
            raise GateError("GitHub API transport failed; no automatic retry") from None
        try:
            return json.loads(body)
        except (ValueError, UnicodeError):
            raise GateError("Invalid JSON from GitHub API") from None

    def request(self, path: str, *, method="GET", payload=None):
        data = None if payload is None else json.dumps(payload).encode("utf-8")
        return self._json(f"https://api.github.com/repos/{self.repository}/{path}", method, data)

    def upload(self, release_id: int, path: Path):
        url = (f"https://uploads.github.com/repos/{self.repository}/releases/{release_id}/assets"
               f"?name={quote(path.name, safe='')}")
        return self._json(url, "POST", path.read_bytes(), "application/octet-stream")

    def asset_sha256(self, asset_id: int, expected_size: int) -> str:
        request = Request(f"https://api.github.com/repos/{self.repository}/releases/assets/{asset_id}",
                          headers=self._headers("application/octet-stream"))
        digest, total = hashlib.sha256(), 0
        try:
            with build_opener(DownloadRedirects()).open(request, timeout=60) as response:
                while block := response.read(1024 * 1024):
                    total += len(block)
                    if total > expected_size:
                        raise GateError("Downloaded release asset exceeds expected size")
                    digest.update(block)
        except HTTPError as exc:
            raise ApiError(exc.code) from None
        except (URLError, TimeoutError):
            raise GateError("Release-asset download failed") from None
        if total != expected_size:
            raise GateError("Downloaded release asset has wrong size")
        return digest.hexdigest()


def optional_get(api, path):
    """Only a genuine 404 means missing; permission and server failures block."""
    try:
        return api.request(path)
    except ApiError as exc:
        if exc.status == 404:
            return None
        raise


def full_sha(value) -> str:
    if not isinstance(value, str) or not SHA_PATTERN.fullmatch(value):
        raise GateError("Expected a full lowercase commit SHA")
    return value


def validate_version(text: str) -> str:
    tag = text.strip()
    match = VERSION_PATTERN.fullmatch(tag)
    if match is None:
        raise GateError("GFS_VERSION must be vYYYY.MM.DD-gfs.N")
    try:
        date(*(int(value) for value in match.groups()[:3]))
    except ValueError:
        raise GateError("GFS_VERSION contains an invalid calendar date") from None
    if int(match.group(4)) < 1:
        raise GateError("GFS release sequence must be positive")
    return tag


def validate_run(run: dict, repository: str, run_id: int, expected_sha: str, workflow: dict) -> None:
    full_sha(expected_sha)
    expected = {"id": run_id, "event": "push", "head_branch": "main", "head_sha": expected_sha,
                "status": "completed", "conclusion": "success", "path": TEST_WORKFLOW}
    for key, value in expected.items():
        if run.get(key) != value:
            raise GateError(f"Tests run failed identity/status check: {key}")
    for key in ("repository", "head_repository"):
        if (run.get(key) or {}).get("full_name") != repository:
            raise GateError(f"Tests run belongs to a different {key}")
    if workflow.get("path") != TEST_WORKFLOW or workflow.get("id") != run.get("workflow_id"):
        raise GateError("Tests workflow identity mismatch")
    if not isinstance(run.get("run_attempt"), int) or run["run_attempt"] < 1:
        raise GateError("Tests run attempt is missing")


def validate_jobs(run: dict, jobs: list[dict]) -> dict[str, dict]:
    selected = {}
    for name in REQUIRED_JOBS:
        candidates = [job for job in jobs if job.get("name") == name]
        if not candidates:
            raise GateError(f"Missing required job: {name}")
        for job in candidates:
            if job.get("run_id") != run["id"] or not isinstance(job.get("id"), int):
                raise GateError(f"Job run identity mismatch: {name}")
            if job.get("head_sha") is not None and job["head_sha"] != run["head_sha"]:
                raise GateError(f"Job checkout mismatch: {name}")
            attempt = job.get("run_attempt")
            if attempt is not None and (not isinstance(attempt, int) or not 1 <= attempt <= run["run_attempt"]):
                raise GateError(f"Job attempt mismatch: {name}")
        # Some GitHub API job representations omit run_attempt; increasing job IDs
        # are then the fallback. A newer failed attempt must never expose an older pass.
        with_attempt = all(job.get("run_attempt") is not None for job in candidates)
        latest = max(candidates, key=lambda item: (item["run_attempt"], item["id"]) if with_attempt else (item["id"],))
        if latest.get("status") != "completed" or latest.get("conclusion") != "success":
            raise GateError(f"Required job did not succeed: {name}")
        selected[name] = latest
    return selected


def paginated(api, path: str, key: str | None = None) -> list:
    result = []
    for page in range(1, 101):
        separator = "&" if "?" in path else "?"
        response = api.request(f"{path}{separator}per_page=100&page={page}")
        entries = response.get(key) if key else response
        if not isinstance(entries, list):
            raise GateError("Invalid paginated GitHub response")
        result.extend(entries)
        if len(entries) < 100:
            return result
    raise GateError("GitHub pagination exceeded the bounded release gate")


def resolve_tag(api, tag: str) -> str | None:
    reference = optional_get(api, f"git/ref/tags/{quote(tag, safe='')}")
    if reference is None:
        return None
    if reference.get("ref") != f"refs/tags/{tag}":
        raise GateError("Unexpected tag ref")
    obj, seen = reference.get("object", {}), set()
    for _ in range(8):
        sha = full_sha(obj.get("sha"))
        if obj.get("type") == "commit":
            return sha
        if obj.get("type") != "tag" or sha in seen:
            break
        seen.add(sha)
        obj = api.request(f"git/tags/{sha}").get("object", {})
    raise GateError("Cannot resolve release tag to a commit")


def find_release(api, tag: str) -> dict | None:
    release = optional_get(api, f"releases/tags/{quote(tag, safe='')}")
    if release is not None:
        if release.get("tag_name") != tag:
            raise GateError("Release lookup returned a different tag")
        return release
    # The tag endpoint can omit drafts; listing with contents:write sees them.
    matches = [item for item in paginated(api, "releases") if item.get("tag_name") == tag]
    if len(matches) > 1:
        raise GateError("Multiple releases use this version; manual recovery required")
    return matches[0] if matches else None


def git(root: Path, *args: str) -> str:
    result = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, timeout=60)
    if result.returncode != 0:
        raise GateError(f"Git command failed: {args[0]}")
    return result.stdout.strip()


def main_is_current(api, expected_sha: str) -> bool:
    obj = api.request("git/ref/heads/main").get("object", {})
    if obj.get("type") != "commit":
        raise GateError("Remote main does not resolve to a commit")
    return full_sha(obj.get("sha")) == expected_sha


def is_ancestor(root: Path, ancestor: str, descendant: str) -> bool:
    result = subprocess.run(["git", "merge-base", "--is-ancestor", full_sha(ancestor), full_sha(descendant)],
                            cwd=root, capture_output=True, timeout=60)
    if result.returncode not in (0, 1):
        raise GateError("Unable to verify release-tag ancestry")
    return result.returncode == 0


def existing_release_action(release, tag_sha: str | None, *, ancestor: bool) -> str:
    if release is None and tag_sha is None:
        return "create"
    if release is None:
        raise GateError("Release tag exists without a release; manual recovery required")
    if release.get("draft") is not False:
        raise GateError("Existing draft requires explicit recovery; it will not be overwritten")
    if release.get("prerelease") is not False or not release.get("published_at"):
        raise GateError("Existing release is not a published stable release; manual recovery required")
    if not tag_sha or not ancestor:
        raise GateError("Existing release tag is absent or outside main history")
    return "skip"


def package_source(root: Path, directory: Path, tag: str, run: dict, jobs: dict) -> dict:
    sha = full_sha(run["head_sha"])
    git(root, "archive", "--format=zip", f"--output={directory / 'source.zip'}", sha)
    (directory / "SOURCE_COMMIT").write_text(sha + "\n", encoding="utf-8")
    provenance = {
        "schema_version": 1, "version": tag, "source_commit": sha,
        "tested_tree": git(root, "rev-parse", f"{sha}^{{tree}}"),
        "tests_workflow": TEST_WORKFLOW, "tests_run_id": run["id"], "tests_run_attempt": run["run_attempt"],
        "tests_run_url": run["html_url"],
        "jobs": {name: {"id": job["id"], "run_attempt": job.get("run_attempt"), "conclusion": job["conclusion"]}
                 for name, job in jobs.items()},
        "notes_path": NOTES_PATH, "production_deployed": False,
    }
    (directory / "PROVENANCE.json").write_text(json.dumps(provenance, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    paths = sorted(directory.iterdir())
    sums = "".join(f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.name}\n" for path in paths)
    (directory / "SHA256SUMS").write_text(sums, encoding="utf-8")
    return {path.name: {"size": path.stat().st_size, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
            for path in sorted(directory.iterdir())}


def verify_assets(api, release_id: int, manifest: dict) -> None:
    assets = paginated(api, f"releases/{release_id}/assets")
    if len(assets) != len(manifest) or {item.get("name") for item in assets} != set(manifest):
        raise GateError("Release assets do not exactly match the package")
    for asset in assets:
        expected = manifest[asset["name"]]
        if asset.get("state") != "uploaded" or asset.get("size") != expected["size"]:
            raise GateError(f"Incomplete release asset: {asset['name']}")
        digest = asset.get("digest")
        if digest is None:
            actual = api.asset_sha256(int(asset["id"]), expected["size"])
        elif isinstance(digest, str) and digest.startswith("sha256:"):
            actual = digest.removeprefix("sha256:")
        else:
            raise GateError(f"Unsupported release asset digest: {asset['name']}")
        if actual != expected["sha256"]:
            raise GateError(f"Release asset hash mismatch: {asset['name']}")


def publish(root: Path, api, run_id: int, expected_sha: str) -> str:
    run = api.request(f"actions/runs/{run_id}")
    workflow = api.request(f"actions/workflows/{run.get('workflow_id')}")
    validate_run(run, api.repository, run_id, expected_sha, workflow)
    jobs = validate_jobs(run, paginated(api, f"actions/runs/{run_id}/jobs?filter=all", "jobs"))
    if git(root, "rev-parse", "HEAD") != expected_sha or git(root, "status", "--porcelain", "--untracked-files=no"):
        raise GateError("Checkout differs from the tested commit")
    if not main_is_current(api, expected_sha):
        return "Skipped: main advanced beyond this tested commit"
    tag = validate_version(git(root, "show", f"{expected_sha}:{VERSION_PATH}"))
    notes = git(root, "show", f"{expected_sha}:{NOTES_PATH}")
    if not notes:
        raise GateError("Release notes are empty")
    release, tag_sha = find_release(api, tag), resolve_tag(api, tag)
    action = existing_release_action(release, tag_sha, ancestor=bool(tag_sha and is_ancestor(root, tag_sha, expected_sha)))
    if action == "skip":
        return f"Skipped: {tag} is already published from main history"
    with tempfile.TemporaryDirectory(prefix="gfs-release-") as temporary:
        directory = Path(temporary)
        manifest = package_source(root, directory, tag, run, jobs)
        if not main_is_current(api, expected_sha):
            return "Skipped: main advanced while packaging"
        draft = api.request("releases", method="POST", payload={
            "tag_name": tag, "target_commitish": expected_sha, "name": f"GFS · {tag}",
            "body": notes, "draft": True, "prerelease": False,
        })
        if draft.get("draft") is not True or draft.get("tag_name") != tag or draft.get("target_commitish") != expected_sha:
            raise GateError("Created draft does not match the tested target; inspect drafts before retry")
        release_id = int(draft["id"])
        for name in manifest:
            api.upload(release_id, directory / name)
        verify_assets(api, release_id, manifest)
        if not main_is_current(api, expected_sha):
            raise GateError("main advanced; completed draft preserved for explicit recovery")
        current_draft = api.request(f"releases/{release_id}")
        if (current_draft.get("draft") is not True or current_draft.get("tag_name") != tag
                or current_draft.get("target_commitish") != expected_sha or current_draft.get("body") != notes):
            raise GateError("Draft changed while preparing assets; publication refused")
        if resolve_tag(api, tag) not in (None, expected_sha):
            raise GateError("Release tag changed while filling draft")
        api.request(f"releases/{release_id}", method="PATCH", payload={"draft": False, "prerelease": False, "make_latest": "true"})
        published = api.request(f"releases/{release_id}")
        if (published.get("draft") is not False or published.get("prerelease") is not False
                or published.get("tag_name") != tag or not published.get("published_at")):
            raise GateError("Publication did not return a published stable release")
        if resolve_tag(api, tag) != expected_sha:
            raise GateError("Published tag does not resolve to the tested commit")
        verify_assets(api, release_id, manifest)
        return f"Published and verified: {published['html_url']} · {expected_sha}"


def main() -> int:
    try:
        repository = os.environ["GITHUB_REPOSITORY"]
        expected_sha = full_sha(os.environ["GFS_TEST_HEAD_SHA"])
        run_id = int(os.environ["GFS_TEST_RUN_ID"])
        api = GithubApi(repository, os.environ.get("GH_TOKEN", ""))
        print(publish(Path(__file__).resolve().parent.parent, api, run_id, expected_sha))
        return 0
    except (GateError, KeyError, ValueError, subprocess.TimeoutExpired) as exc:
        print(f"Release not confirmed: {exc}. No overwrite; inspect draft/tag state before retry.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
