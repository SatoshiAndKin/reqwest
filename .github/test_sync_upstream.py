"""Validate the release-selection and merge contract without live writes."""

import runpy
import subprocess
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

SYNC = runpy.run_path(str(Path(__file__).with_name("sync-upstream.py")))


def git(repo, *args):
    return subprocess.check_output(["git", "-C", str(repo), *args], text=True).strip()


def cargo_manifest(repo, version, backend):
    (repo / "Cargo.toml").write_text(
        f'[package]\nversion = "{version}"\n[features]\njson = ["dep:{backend}"]\n'
    )


class UpstreamReleaseTests(unittest.TestCase):
    def test_select_only_mature_stable_patch_releases_in_each_series(self):
        def release(tag, published, *, prerelease=False, draft=False):
            return {
                "tag_name": tag,
                "published_at": published,
                "prerelease": prerelease,
                "draft": draft,
            }

        now = datetime(2026, 12, 10, tzinfo=timezone.utc)
        old = "2026-12-06T00:00:00Z"
        releases = [
            release("v0.12.28", old),
            release("v0.12.29", "2026-12-07T00:00:00Z"),
            release("v0.12.30", "2026-12-07T00:00:01Z"),
            release("v0.13.5", old),
            release("v0.13.6", old),
            release("v0.13.7", old, draft=True),
            release("v0.13.8", old, prerelease=True),
            release("v0.13.9-rc.1", old),
            release("v0.14.0", old),
        ]
        self.assertEqual(SYNC["latest_releases"](releases, now), {"0.12": 29, "0.13": 6})

    def prepare_release(self, case):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            git(repo, "init", "-q", "-b", "fork")
            git(repo, "config", "user.name", "Reqwest fixture")
            git(repo, "config", "user.email", "fixture@example.invalid")
            cargo_manifest(repo, "0.13.5", "sonic-rs")
            (repo / "transport.txt").write_text("shared\n")
            git(repo, "add", ".")
            git(repo, "commit", "-qm", "shared history")
            git(repo, "branch", "upstream")

            (repo / "upstream-release.txt").write_text("0.13.5\n")
            if case == "conflict":
                (repo / "transport.txt").write_text("fork\n")
            git(repo, "add", ".")
            git(repo, "commit", "-qm", "fork changes")
            base = git(repo, "rev-parse", "HEAD")

            git(repo, "switch", "-q", "upstream")
            cargo_manifest(repo, "0.13.6", "serde_json" if case == "backend" else "sonic-rs")
            (repo / "transport.txt").write_text("upstream\n")
            git(repo, "add", ".")
            git(repo, "commit", "-qm", "upstream release")
            upstream = git(repo, "rev-parse", "HEAD")

            git(repo, "switch", "-q", "fork")
            head, reason = SYNC["prepare"](repo, "v0.13.6", upstream)
            self.assertEqual(git(repo, "status", "--porcelain"), "")
            if case == "clean":
                self.assertEqual((head, reason), ("HEAD", None))
                self.assertEqual(git(repo, "show", "-s", "--format=%P").split(), [base, upstream])
                self.assertEqual((repo / "upstream-release.txt").read_text(), "0.13.6\n")
                self.assertEqual((repo / "transport.txt").read_text(), "upstream\n")
                self.assertIn("dep:sonic-rs", (repo / "Cargo.toml").read_text())
            else:
                self.assertEqual(head, upstream)
                self.assertIn("transport.txt" if case == "conflict" else "Sonic JSON", reason)
                self.assertEqual(git(repo, "rev-parse", "HEAD"), base)
                self.assertEqual((repo / "upstream-release.txt").read_text(), "0.13.5\n")

    def test_proposal_merges_upstream_code_and_keeps_sonic(self):
        self.prepare_release("clean")

    def test_conflicting_merge_is_a_draft(self):
        self.prepare_release("conflict")

    def test_sonic_loss_is_a_draft(self):
        self.prepare_release("backend")
