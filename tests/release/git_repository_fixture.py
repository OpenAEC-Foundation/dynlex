"""Copy an immutable Git history into each release test's private repository."""

from pathlib import Path
import shutil
import subprocess
import tempfile


def git(repository, *arguments):
    subprocess.run(["git", *arguments], cwd=repository, check=True, capture_output=True)


def repository_snapshot(test_class, files):
    temporary = tempfile.TemporaryDirectory(prefix="dynlex-release-snapshot-")
    test_class.addClassCleanup(temporary.cleanup)
    repository = Path(temporary.name)
    for name, contents in files.items():
        target = repository / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(contents)
    git(repository, "init", "--initial-branch=master")
    git(repository, "config", "user.name", "Release test")
    git(repository, "config", "user.email", "release-test@example.invalid")
    git(repository, "add", ".")
    git(repository, "commit", "-m", "Release test baseline")
    return repository


def copy_repository(test, snapshot):
    temporary = tempfile.TemporaryDirectory(prefix="dynlex-release-test-")
    test.addCleanup(temporary.cleanup)
    repository = Path(temporary.name)
    shutil.copytree(snapshot, repository, dirs_exist_ok=True)
    return repository
