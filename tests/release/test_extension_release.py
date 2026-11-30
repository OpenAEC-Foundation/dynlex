#!/usr/bin/env python3
"""Verify extension publication consumes the immutable native release tag."""

import os
from pathlib import Path
import subprocess
import unittest

from git_repository_fixture import copy_repository, git, repository_snapshot


PROJECT = Path(__file__).resolve().parents[2]


class ExtensionReleaseRefTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        names = ("scripts/verify-extension-release.sh", "scripts/update-version.mjs", "metadata/VERSION",
                 "vscode-extension/package.json", "vscode-extension/package-lock.json",
                 "tools/wgsl-translator/Cargo.toml", "tools/wgsl-translator/Cargo.lock")
        cls.snapshot = repository_snapshot(cls, {name: (PROJECT / name).read_bytes() for name in names})
        git(cls.snapshot, "tag", "v2026.49.0")

    def setUp(self):
        self.root = copy_repository(self, self.snapshot)
        binary_directory = self.root / "bin"
        binary_directory.mkdir()
        gh = binary_directory / "gh"
        gh.write_text('#!/bin/sh\nprintf "%s\\n" "$MOCK_RELEASE_STATE"\nexit "${MOCK_RELEASE_EXIT:-0}"\n', newline="\n")
        gh.chmod(0o755)
        self.environment = {**os.environ, "PATH": str(binary_directory) + os.pathsep + os.environ["PATH"],
                            "GITHUB_REF": "refs/heads/master", "REQUESTED_VERSION": "2026.49.0",
                            "GITHUB_REPOSITORY": "OpenAEC-Foundation/dynlex",
                            "MOCK_RELEASE_STATE": "v2026.49.0\tfalse\ttrue"}

    def git(self, *arguments):
        git(self.root, *arguments)

    def verify(self, accepted, message=""):
        result = subprocess.run([os.environ.get("DYNLEX_TEST_BASH", "bash"),
                                 str(self.root / "scripts/verify-extension-release.sh")],
                                cwd=self.root, env=self.environment, capture_output=True, text=True)
        self.assertEqual(result.returncode == 0, accepted, result.stdout + result.stderr)
        self.assertIn(message, result.stdout + result.stderr)

    def test_published_tag_is_accepted(self):
        self.verify(True, "Verified extension source")

    def test_new_master_commits_do_not_replace_the_tag_source(self):
        self.git("commit", "--allow-empty", "-m", "Next feature")
        self.verify(False, "does not match release tag")
        self.git("checkout", "--detach", "v2026.49.0")
        self.verify(True)

    def test_native_release_must_be_published_and_immutable(self):
        for state in ("v2026.49.0\ttrue\tfalse", "v2026.49.0\tfalse\tfalse", "v2026.48.2\tfalse\ttrue"):
            with self.subTest(state=state):
                self.environment["MOCK_RELEASE_STATE"] = state
                self.verify(False, "published immutable native release")

    def test_version_mismatch_is_rejected(self):
        self.environment["REQUESTED_VERSION"] = "2026.49.1"
        self.verify(False, "does not match")

    def test_dispatch_still_requires_the_approved_master_environment(self):
        self.environment["GITHUB_REF"] = "refs/heads/feature"
        self.verify(False, "must run from master")

    def test_missing_native_release_fails(self):
        self.environment["MOCK_RELEASE_EXIT"] = "1"
        self.verify(False)


if __name__ == "__main__":
    unittest.main()
