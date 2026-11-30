#!/usr/bin/env python3
"""Run process, workspace and native ABI contracts on each CI platform."""

import os
from pathlib import Path
import sys
import tempfile

from fixture_runner import FixtureResults, run_fixture
from test_process_runner import run_command


def main():
    project = Path(__file__).resolve().parents[1]
    compiler = Path(sys.argv[1]).resolve()
    results = FixtureResults()
    with tempfile.TemporaryDirectory(prefix="dynlex-platform-libraries-") as temporary:
        output = Path(temporary) / ("case.exe" if os.name == "nt" else "case.out")
        for name in ("json_rpc_transport_strict", "workspace_edit_uri"):
            before = len(results.output)
            run_fixture(project, str(compiler), project / "tests/integration" / name, output, "integration", results)
            print(results.output[before:], end="", flush=True)
    failed = results.failed
    for script, seconds, arguments in (
        ("test_native_abi_tools.py", 10, []),
        ("test_process_windows_lifecycle.py", 20, [str(compiler)]),
        ("test_native_pointer_calls.py", 20, [str(compiler)]),
        ("test_native_atomics.py", 30, [str(compiler)]),
        ("test_json_integer64.py", 30, [str(compiler)]),
        ("test_mersenne_twister64.py", 30, [str(compiler)]),
        ("test_normal_distribution.py", 30, [str(compiler)]),
    ):
        print(f"Testing platform library contract {script}...", flush=True)
        status, _ = run_command([sys.executable, "-B", str(project / "scripts" / script), *arguments],
                                seconds * (3 if os.name == "nt" else 1), project, stream_output=True)
        if status:
            print(f"FAIL {script}: exit {status}", flush=True)
            failed += 1
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
