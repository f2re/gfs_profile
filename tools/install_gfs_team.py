#!/usr/bin/env python3
"""Install the reviewed, byte-identical gfs-team v1 overlay on the rework branch."""
import argparse
import hashlib
import io
from pathlib import Path, PurePosixPath
import subprocess
import sys
import zipfile

ARCHIVE_SHA256 = "57d3cc8b94879272b1db70ac53629155cbd7e211a934a1871338a4b1204429dd"
BRANCH = "feat/agent-product-rework"
PREFIX = "gfs_profile_agent_system_v1/overlay/"


def git(root, *args):
    return subprocess.check_output(["git", "-C", str(root), *args], text=True).strip()


def plan(root, archive):
    root = root.resolve(strict=True)
    if Path(git(root, "rev-parse", "--show-toplevel")).resolve() != root:
        raise ValueError("Specify the Git repository root")
    if git(root, "branch", "--show-current") != BRANCH:
        raise ValueError(f"Expected branch {BRANCH}; no production changes allowed")
    if not (root / "AGENTS.md").is_file() or not (root / "gfs_core.py").is_file():
        raise ValueError("Not a gfs_profile checkout")
    raw = archive.read_bytes()
    if hashlib.sha256(raw).hexdigest() != ARCHIVE_SHA256:
        raise ValueError("Archive SHA-256 mismatch; inspect the new package separately")
    actions = []
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        for item in z.infolist():
            if item.is_dir() or not item.filename.startswith(PREFIX):
                continue
            rel = PurePosixPath(item.filename[len(PREFIX):])
            if not rel.parts or rel.is_absolute() or any(p in ("..", ".git") for p in rel.parts):
                raise ValueError(f"Unsafe member: {rel}")
            dst = root.joinpath(*rel.parts)
            content = z.read(item)
            parents = [root.joinpath(*rel.parts[:i]) for i in range(1, len(rel.parts))]
            if any(p.is_symlink() or (p.exists() and not p.is_dir()) for p in parents) or dst.is_symlink() or (dst.exists() and not dst.is_file()):
                action = "CONFLICT"
            elif dst.exists():
                action = "SKIP" if dst.read_bytes() == content else "CONFLICT"
            else:
                action = "ADD"
            actions.append((action, dst, content))
    if len(actions) != 56 or len({dst for _, dst, _ in actions}) != 56:
        raise ValueError("Unexpected overlay membership")
    return root, actions


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)
    try:
        root, actions = plan(args.root, args.archive)
        for action, dst, _ in actions:
            print(f"{action:8} {dst.relative_to(root)}")
        counts = {key: sum(action == key for action, _, _ in actions) for key in ("ADD", "SKIP", "CONFLICT")}
        print(counts)
        if counts["CONFLICT"]:
            raise ValueError("Conflicts found; no files written")
        if args.apply:
            for action, dst, content in actions:
                if action == "ADD":
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    with dst.open("xb") as handle:
                        handle.write(content)
            print("Applied overlay only; inspect git status. Agent runtime is still unverified.")
        else:
            print("Dry-run; no changes")
        return 0
    except (OSError, ValueError, subprocess.CalledProcessError, zipfile.BadZipFile) as exc:
        print(f"BLOCKED: {exc}. If a write failed, inspect partial additions before retrying.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
