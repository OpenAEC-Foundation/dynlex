"""Shared child execution and watchdogs for compiler test processes."""

from contextlib import ExitStack
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile

from process_error_mode import unattended_child_processes


def kill_posix_tree(pid):
    # Stop every discovered descendant before killing parents that could orphan it.
    tracked = set()
    try:
        try:
            os.killpg(pid, signal.SIGSTOP)
        except ProcessLookupError:
            pass
        while True:
            snapshot = subprocess.run(["ps", "-axo", "pid=,ppid=,pgid="],
                                      capture_output=True, text=True, check=True)
            rows = [tuple(map(int, row.split())) for row in snapshot.stdout.splitlines()]
            descendants = tracked | {pid} | {child for child, _, group in rows if group == pid}
            while True:
                children = {child for child, parent, _ in rows if parent in descendants}
                if children <= descendants:
                    break
                descendants.update(children)
            newly_found = descendants - tracked
            if not newly_found:
                break
            for child in newly_found:
                try:
                    os.kill(child, signal.SIGSTOP)
                except ProcessLookupError:
                    pass
            tracked.update(newly_found)
    finally:
        # Darwin rejects a second group kill once its members are only zombies.
        for child in tracked:
            try:
                os.kill(child, signal.SIGKILL)
            except ProcessLookupError:
                pass


def prepare_command(command, project, arguments_file, standard_input_file,
                    standard_input_bytes_file, working_directory_file, environment_file):
    command = list(command)
    if arguments_file is not None:
        data = arguments_file.read_bytes()
        lines = data.split(b"\n") if data else []
        if lines and not lines[-1]:
            lines.pop()
        for index, line in enumerate(lines, start=1):
            line = line.removesuffix(b"\r")
            if b"\0" in line:
                raise ValueError(f"NUL byte in argument metadata line {index}")
            try:
                command.append(line.decode("utf-8"))
            except UnicodeDecodeError as error:
                raise ValueError(f"Invalid UTF-8 in argument metadata line {index}: {error}") from error
    standard_input = standard_input_file.read_bytes() if standard_input_file is not None else None
    if standard_input_bytes_file is not None:
        if standard_input is not None:
            raise ValueError("Only one standard-input metadata file may be used")
        data = bytearray()
        for token in standard_input_bytes_file.read_text(encoding="ascii").split():
            fields = token.split("*")
            if len(fields) > 2 or len(fields[0]) != 2:
                raise ValueError(f"Invalid standard-input byte token: {token}")
            try:
                value = int(fields[0], 16)
                count = int(fields[1], 10) if len(fields) == 2 else 1
            except ValueError as error:
                raise ValueError(f"Invalid standard-input byte token: {token}") from error
            if count < 1:
                raise ValueError(f"Invalid standard-input byte count: {token}")
            data.extend(bytes([value]) * count)
        standard_input = bytes(data)
    working_directory = None
    if working_directory_file is not None:
        try:
            text = working_directory_file.read_text(encoding="utf-8").rstrip("\r\n")
        except UnicodeDecodeError as error:
            raise ValueError(f"Invalid UTF-8 in working-directory metadata: {error}") from error
        if not text or any(character in text for character in ("\n", "\r", "\0")):
            raise ValueError("Working-directory metadata must contain one non-empty path")
        working_directory = Path(text)
        if not working_directory.is_absolute():
            working_directory = project / working_directory
        if not working_directory.is_dir():
            raise ValueError(f"Test working directory does not exist: {working_directory}")
    environment = None
    if environment_file is not None:
        try:
            lines = environment_file.read_text(encoding="utf-8").splitlines()
        except UnicodeDecodeError as error:
            raise ValueError(f"Invalid UTF-8 in environment metadata: {error}") from error
        environment = os.environ.copy()
        configured_names = set()
        for index, line in enumerate(lines, start=1):
            if "\0" in line:
                raise ValueError(f"NUL byte in environment metadata line {index}")
            name, separator, value = line.partition("=")
            if not separator or re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name) is None:
                raise ValueError(f"Invalid environment metadata line {index}")
            if name in configured_names:
                raise ValueError(f"Duplicate environment variable {name} on line {index}")
            configured_names.add(name)
            environment[name] = value
    return command, standard_input, working_directory, environment


def run_command(command, timeout, project, *, arguments_file=None, standard_input_file=None,
                standard_input_bytes_file=None, working_directory_file=None, environment_file=None,
                stack_limit_kb=None, isolate_temporaries=False, stream_output=False):
    try:
        command, standard_input, working_directory, environment = prepare_command(
            command, project, arguments_file, standard_input_file, standard_input_bytes_file,
            working_directory_file, environment_file)
    except ValueError as error:
        return 125, f"{error}\n".encode("utf-8")
    with ExitStack() as cleanup:
        if isolate_temporaries:
            temporary = cleanup.enter_context(tempfile.TemporaryDirectory(prefix="dynlex-test-suite-"))
            if environment is None:
                environment = os.environ.copy()
            environment.update({name: Path(temporary).as_posix() for name in ("TMPDIR", "TMP", "TEMP")})
        options = {"stdin": subprocess.PIPE, "stdout": None if stream_output else subprocess.PIPE,
                   "stderr": subprocess.STDOUT}
        if working_directory is not None:
            options["cwd"] = working_directory
        if environment is not None:
            options["env"] = environment
        if stack_limit_kb is not None:
            import resource
            limit = stack_limit_kb * 1024
            options["preexec_fn"] = lambda: resource.setrlimit(resource.RLIMIT_STACK, (limit, limit))
        with unattended_child_processes():
            if os.name == "nt":
                from windows_test_job import WindowsTestJob
                job = WindowsTestJob()
                cleanup.callback(job.close)
                process = job.start(command, **options)
            else:
                process = subprocess.Popen(command, start_new_session=True, **options)
        try:
            output, _ = process.communicate(input=standard_input, timeout=timeout)
        except subprocess.TimeoutExpired:
            if os.name == "nt":
                job.terminate()
            else:
                kill_posix_tree(process.pid)
            try:
                output, _ = process.communicate(timeout=5)
            except subprocess.TimeoutExpired as error:
                if process.poll() is None:
                    process.kill()
                if not stream_output:
                    process.stdout.close()
                process.wait(timeout=5)
                return 125, (error.output or b"") + b"Timed-out process tree did not release its output pipes\n"
            return 124, output or b""
        output = output or b""
        if process.returncode < 0:
            signal_number = -process.returncode
            if signal_number <= 127:
                return 128 + signal_number, output
            return 125, output + f"Process terminated by signal {signal_number}\n".encode()
        if process.returncode > 255:
            status = process.returncode & 0xFFFFFFFF
            if status == 0xC0000409:
                return 134, output
            return 125, output + f"Process terminated with Windows status 0x{status:08X}\n".encode()
        return process.returncode, output


def main():
    seconds, arguments, standard_input, input_bytes, working_directory, environment, project, isolate, stream = sys.argv[1:10]
    status, output = run_command(
        sys.argv[10:], int(seconds), Path(project),
        arguments_file=Path(arguments) if arguments else None,
        standard_input_file=Path(standard_input) if standard_input else None,
        standard_input_bytes_file=Path(input_bytes) if input_bytes else None,
        working_directory_file=Path(working_directory) if working_directory else None,
        environment_file=Path(environment) if environment else None,
        isolate_temporaries=isolate == "true", stream_output=stream == "true")
    if output:
        sys.stdout.buffer.write(output)
        sys.stdout.buffer.flush()
    return status


if __name__ == "__main__":
    raise SystemExit(main())
