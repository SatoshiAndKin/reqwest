#!/usr/bin/env python3
"""Prepare reviewed upstream releases on the two Sonic branches."""

import argparse
import json
import re
import subprocess
import tomllib
from datetime import datetime, timedelta, timezone
import tempfile
from pathlib import Path

UPSTREAM = "seanmonstar/reqwest"
BRANCHES = {"0.12": "release/0.12.28", "0.13": "release/0.13.5"}


def run(*args, cwd=None):
    return subprocess.check_output(args, cwd=cwd, text=True).strip()


def latest_releases(releases, now):
    versions = {}
    for release in releases:
        tag = release["tag_name"]
        if release["draft"] or release["prerelease"] or not re.fullmatch(r"v0\.(12|13)\.[0-9]+", tag):
            continue
        if datetime.fromisoformat(release["published_at"]) > now - timedelta(days=3):
            continue
        series, patch = tag[1:].rsplit(".", 1)
        versions[series] = max(versions.get(series, -1), int(patch))
    return versions


def prepare(worktree, tag, commit):
    """Return the commit to propose and the reason for a draft, if any."""
    merge = subprocess.run(["git", "merge", "--no-ff", "--no-commit", commit], cwd=worktree)
    if merge.returncode:
        conflicts = run("git", "diff", "--name-only", "--diff-filter=U", cwd=worktree)
        if not conflicts:
            merge.check_returncode()
        run("git", "merge", "--abort", cwd=worktree)
        return commit, f"Merge the upstream tag and resolve conflicts in:\n\n{conflicts}"

    manifest = tomllib.loads((worktree / "Cargo.toml").read_text())
    features = manifest.get("features", {}).get("json", [])
    if (
        manifest["package"]["version"] != tag[1:]
        or "dep:sonic-rs" not in features
        or "dep:serde_json" in features
    ):
        run("git", "merge", "--abort", cwd=worktree)
        return commit, "Review the upstream version and restore the Sonic JSON feature before merging."

    marker = worktree / "upstream-release.txt"
    marker.write_text(tag[1:] + "\n")
    run("git", "add", marker.name, cwd=worktree)
    run("git", "diff", "--cached", "--check", cwd=worktree)
    run("git", "commit", "-m", f"Merge upstream Reqwest {tag} into the Sonic fork", cwd=worktree)
    return "HEAD", None


def sync(series, patch, apply):
    base = BRANCHES[series]
    ref = f"origin/{base}"
    version = run("git", "show", f"{ref}:upstream-release.txt")
    current, number = version.rsplit(".", 1)
    if current != series:
        raise ValueError(f"Unexpected release marker {version} on {base}")
    if patch <= int(number):
        print(f"{base} is current at {version}")
        return

    tag = f"v{series}.{patch}"
    branch = f"sync/reqwest-{tag}"
    previous = run(
        "gh", "pr", "list", "--state", "all", "--base", base,
        "--head", branch, "--json", "url",
    )
    if json.loads(previous):
        print(f"Already proposed {tag} on {base}: {previous}")
        return

    run("git", "fetch", "--no-tags", f"https://github.com/{UPSTREAM}.git", f"refs/tags/{tag}")
    commit = run("git", "rev-parse", "FETCH_HEAD^{commit}")
    with tempfile.TemporaryDirectory() as tmp:
        worktree = Path(tmp) / "release"
        run("git", "worktree", "add", "--detach", worktree, ref)
        try:
            head, reason = prepare(worktree, tag, commit)
            print(f"{base}: {version} -> {tag} ({reason or 'clean merge'})")
            if not apply:
                return
            run("git", "push", "origin", f"{head}:refs/heads/{branch}", cwd=worktree)
            body = f"Upstream release https://github.com/{UPSTREAM}/releases/tag/{tag}\n\n"
            body += reason or (
                "Review the merged code and validate Sonic JSON for async, blocking and browser clients."
            )
            args = [
                "gh", "pr", "create", "--base", base, "--head", branch,
                "--title", f"Sync Reqwest {tag}", "--body", body,
            ]
            if reason:
                args.append("--draft")
            print(run(*args))
        finally:
            run("git", "worktree", "remove", "--force", worktree)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    releases = json.loads(
        run("gh", "api", "--paginate", "--slurp", f"repos/{UPSTREAM}/releases?per_page=100")
    )
    versions = latest_releases((release for page in releases for release in page), datetime.now(timezone.utc))
    for series in BRANCHES:
        sync(series, versions[series], args.apply)


if __name__ == "__main__":
    main()
