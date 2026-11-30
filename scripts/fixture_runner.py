"""Execute a fixture partition without restarting the watchdog interpreter."""

import argparse
from dataclasses import dataclass, field
import difflib
import os
from pathlib import Path
import re
import signal
import sys
import time

from diagnostic_expectations import normalize_diagnostics
from test_process_runner import run_command


IS_WINDOWS = os.name == "nt"


def normalize_output(output):
    return output.replace(b"\r", b"")


def fixture_compile_timeout(directory, default):
    option = directory / "compile_timeout_seconds.txt"
    text = option.read_bytes().rstrip(b"\n").removesuffix(b"\r") if option.is_file() else str(default).encode()
    if re.fullmatch(rb"[1-9][0-9]{0,2}", text) is None or int(text) > 300:
        raise ValueError("Invalid compile_timeout_seconds.txt: expected an integer from 1 to 300")
    return int(text)


@dataclass
class FixtureResults:
    passed: int = 0
    failed: int = 0
    output: str = ""
    failures: list[str] = field(default_factory=list)

    def record(self, name, started, success, detail="", extra=""):
        elapsed = int((time.monotonic() - started) * 1000)
        status, color = ("PASS", "\033[0;32m") if success else ("FAIL", "\033[0;31m")
        reason = f"{detail}, " if detail else ""
        line = f"{color}{status}\033[0m {name} ({reason}{elapsed} ms)\n"
        self.output += line
        if extra:
            self.output += extra + "\n"
        if success:
            self.passed += 1
        else:
            self.failed += 1
            self.failures.append(name)
            sys.stderr.write(line)
            sys.stderr.flush()

    def write(self, path):
        fields = [str(self.passed), str(self.failed), "0", self.output.replace("\0", "\\0"), *self.failures]
        path.write_bytes(b"".join(value.encode("utf-8", "surrogateescape") + b"\0" for value in fields))


def run_fixture(project, compiler, directory, output, suite, results):
    name = directory.name
    started = time.monotonic()
    print(f"Testing {name}...", flush=True)

    def finish(success, detail="", extra=""):
        results.record(name, started, success, detail, extra)

    source = directory / "main.dl"
    expected_file = directory / "expected.txt"
    expected_diagnostics_file = directory / "expected_diagnostics.txt"
    if not source.is_file():
        finish(False, "missing main.dl")
        return
    has_diagnostics = expected_diagnostics_file.is_file()
    expected_diagnostics = expected_diagnostics_file.read_text(encoding="utf-8") if has_diagnostics else ""
    try:
        normalized_expected = normalize_diagnostics(expected_diagnostics, project, reject_line_numbers=True)
    except ValueError as error:
        finish(False, "invalid expected diagnostics", f"  {error}")
        return
    try:
        timeout = fixture_compile_timeout(directory, (10 if suite == "required" else 30) * (2 if IS_WINDOWS else 1))
    except ValueError:
        finish(False, "invalid compile_timeout_seconds.txt")
        return
    stack_limit = None
    stack_file = directory / "stack_limit_kb.txt"
    if stack_file.is_file() and not IS_WINDOWS:
        text = stack_file.read_text().rstrip("\n")
        if re.fullmatch(r"[1-9][0-9]*", text) is None:
            finish(False, "invalid stack_limit_kb.txt")
            return
        stack_limit = int(text)
    output.unlink(missing_ok=True)
    command = [compiler, str(source), "-o", str(output)]
    if suite == "required":
        command.append("--no-incremental")
    status, diagnostics = run_command(command, timeout, project, stack_limit_kb=stack_limit)
    diagnostics = diagnostics.decode("utf-8", "surrogateescape").rstrip("\n")
    if status == 124:
        finish(False, "compilation timed out")
        return
    if status == 125:
        finish(False, "compiler terminated abnormally", f"  {diagnostics}" if diagnostics else "")
        return
    if status >= 128:
        finish(False, f"compiler crashed with signal {status - 128}", f"  {diagnostics}" if diagnostics else "")
        return
    runnable = output.is_file() and (IS_WINDOWS or os.access(output, os.X_OK))
    normalized_diagnostics = normalize_diagnostics(diagnostics, project)
    if normalized_diagnostics != normalized_expected:
        label = "diagnostics mismatch" if has_diagnostics else "unexpected diagnostics"
        details = f"  Compiler exit: {status}\n"
        if has_diagnostics:
            details += f"  Expected diagnostics: {expected_diagnostics[:400]}\n"
        finish(False, label, details + f"  Actual diagnostics: {diagnostics[:400]}")
        return
    if status or not runnable:
        if has_diagnostics and not expected_file.is_file():
            finish(True)
        else:
            label = f"compiler exited {status} without runnable output" if not runnable else "compilation failed"
            finish(False, label, f"  {diagnostics}" if diagnostics else "")
        return
    if has_diagnostics and not expected_file.is_file():
        finish(False, "expected compile diagnostics without runnable output, but compilation succeeded")
        return
    metadata = {}
    for parameter, filename in (("arguments_file", "arguments.txt"),
                                ("standard_input_file", "standard_input.txt"),
                                ("standard_input_bytes_file", "standard_input.bytes"),
                                ("working_directory_file", "working_directory.txt"),
                                ("environment_file", "environment.txt")):
        path = directory / filename
        if path.is_file():
            metadata[parameter] = path
    status, actual_output = run_command([str(output)], 5 * (3 if IS_WINDOWS else 1), project, **metadata)
    actual_output = normalize_output(actual_output).rstrip(b"\n")
    output_text = actual_output.decode("utf-8", "surrogateescape")
    if status == 124:
        finish(False, "execution timed out", f"  {output_text}" if output_text else "")
        return
    if status == 125:
        finish(False, "program terminated abnormally", f"  {output_text}" if output_text else "")
        return
    failure_file = directory / "expected_runtime_failure.txt"
    if failure_file.is_file():
        expected_failure = failure_file.read_text().replace("\r", "").replace("\n", "")
        if expected_failure == "abort":
            expected_status = 134 if IS_WINDOWS else 128 + signal.SIGABRT
        elif re.fullmatch(r"exit:[0-9]+", expected_failure):
            expected_status = int(expected_failure[5:])
            if expected_status > 255:
                finish(False, f"invalid exit status: {expected_failure}")
                return
        else:
            finish(False, "invalid expected_runtime_failure.txt")
            return
        if status == expected_status:
            finish(True, "expected runtime failure")
        else:
            finish(False, f"expected runtime failure exit {expected_status}, got {status}",
                   f"  {output_text}" if output_text else "")
        return
    if status:
        finish(False, f"runtime error, exit {status}", f"  {output_text}")
        return
    expected_output = normalize_output(expected_file.read_bytes()).rstrip(b"\n") if expected_file.is_file() else b""
    if actual_output == expected_output:
        finish(True)
    else:
        expected_text = expected_output.decode("utf-8", "surrogateescape")
        difference = list(difflib.unified_diff((expected_text + "\n").splitlines(keepends=True),
                                            (output_text + "\n").splitlines(keepends=True),
                                            fromfile="expected", tofile="actual"))
        finish(False, "output mismatch", "".join(difference[:40]).rstrip("\n"))


def run_partition(project, compiler, tests, outputs, suite, shard, shards):
    if not 0 <= shard < shards:
        raise ValueError(f"Invalid fixture partition {shard}/{shards}")
    if suite not in ("required", "integration"):
        raise ValueError(f"Invalid fixture suite {suite}")
    directories = sorted(path for path in tests.iterdir() if path.is_dir() and not path.name.startswith("."))
    if not directories:
        raise RuntimeError(f"No fixture directories in {tests}")
    outputs.mkdir(parents=True, exist_ok=True)
    output = outputs / ("main.exe" if IS_WINDOWS else "main.out")
    results = FixtureResults()
    for index, directory in enumerate(directories):
        if index % shards == shard:
            run_fixture(project, compiler, directory, output, suite, results)
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    parser.add_argument("compiler")
    parser.add_argument("tests", type=Path)
    parser.add_argument("outputs", type=Path)
    parser.add_argument("suite", choices=("required", "integration"))
    parser.add_argument("shard", type=int)
    parser.add_argument("shards", type=int)
    parser.add_argument("results", type=Path)
    arguments = parser.parse_args()
    results = run_partition(arguments.project, arguments.compiler, arguments.tests, arguments.outputs,
                            arguments.suite, arguments.shard, arguments.shards)
    results.write(arguments.results)


if __name__ == "__main__":
    main()
