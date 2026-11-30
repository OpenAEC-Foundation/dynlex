#!/usr/bin/env python3
"""A version edit must update generated build files without manual configuration."""

from pathlib import Path
import subprocess
import shutil
import tempfile

ROOT = Path(__file__).resolve().parents[1]
with tempfile.TemporaryDirectory(prefix="dynlex-project-version-") as temporary:
    root = Path(temporary)
    (root / "metadata").mkdir()
    (root / "cmake").mkdir()
    shutil.copyfile(ROOT / "cmake/ProjectVersion.cmake", root / "cmake/ProjectVersion.cmake")
    version = root / "metadata/VERSION"
    version.write_text("2026.45.0\n", encoding="utf-8")
    (root / "CMakeLists.txt").write_text(
        f'''cmake_minimum_required(VERSION 3.21)
include("{(root / 'cmake/ProjectVersion.cmake').as_posix()}")
project(version_test VERSION ${{DYNLEX_VERSION}} LANGUAGES NONE)
file(GENERATE OUTPUT "${{CMAKE_CURRENT_BINARY_DIR}}/version.txt" CONTENT "${{PROJECT_VERSION}}\n")
''',
        encoding="utf-8",
    )
    build = root / "build"
    subprocess.run(
        ["cmake", "-S", str(root), "-B", str(build), "-G", "Ninja"],
        check=True, capture_output=True,
    )
    assert (build / "version.txt").read_text() == "2026.45.0\n"
    version.write_text("2026.48.0\n", encoding="utf-8")
    subprocess.run(["cmake", "--build", str(build)], check=True, capture_output=True)
    assert (build / "version.txt").read_text() == "2026.48.0\n", "Build retained the old project version"
print("Project version edits regenerate build metadata.")
