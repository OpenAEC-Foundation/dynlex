#!/usr/bin/env python3
"""Exercise the Windows process runtime against deterministic Win32 transitions."""

import os
from pathlib import Path
import subprocess
import sys
import tempfile

from native_abi import configure_native_compiler


def main():
    if os.name != "nt":
        print("Windows process lifecycle requires a Windows host")
        return 0
    project = Path(__file__).resolve().parents[1]
    compiler = Path(sys.argv[1]).resolve()
    runtime = project / "src/runtime"
    with tempfile.TemporaryDirectory(prefix="dynlex-process-lifecycle-") as temporary:
        executable = Path(temporary) / "lifecycle.exe"
        subprocess.run([
            configure_native_compiler(compiler, "C"), "-std=c11", "-Wall", "-Wextra", "-Werror",
            "-D_WIN32_WINNT=0x0A00", "-DWINVER=0x0A00", "-I", str(runtime),
            str(project / "tests/runtime/process_windows_lifecycle.c"),
            *(str(runtime / name) for name in (
                "processRuntime.c", "runtimeError.c", "windowsEnvironment.c")),
            "-o", str(executable),
        ], cwd=project, check=True)
        subprocess.run([str(executable)], cwd=project, check=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
