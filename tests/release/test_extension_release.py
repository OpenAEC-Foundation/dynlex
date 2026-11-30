#!/usr/bin/env python3
"""Verify extension publication consumes the immutable native release tag."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


PROJECT = Path(__file__).resolve().parents[2]


class ExtensionReleaseRefTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="dynlex-extension-release-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        for name in ("scripts/verify-extension-release.sh", "scripts/update-version.mjs", "metadata/VERSION",
                     "vscode-extension/package.json", "vscode-extension/package-lock.json",
                     "tools/wgsl-translator/Cargo.toml", "tools/wgsl-translator/Cargo.lock"):
            target = self.root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(PROJECT / name, target)
        self.git("init", "--initial-branch=master")
        self.git("config", "user.name", "Release test")
        self.git("config", "user.email", "release-test@example.invalid")
        self.git("add", ".")
        self.git("commit", "-m", "Release")
        self.git("tag", "v2026.49.0")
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
        subprocess.run(["git", *arguments], cwd=self.root, capture_output=True, check=True)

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
