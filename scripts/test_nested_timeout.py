#!/usr/bin/env python3
"""The suite watchdog must terminate children in nested timeout sessions."""

import ast
import ctypes
import inspect
import os
from pathlib import Path
import signal
import shutil
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
from test_process_runner import kill_posix_tree


def check_exited_process_group():
    """Darwin rejects killpg after all members have already become zombies."""
    program = inspect.getsource(kill_posix_tree)
    helper = next(node for node in ast.parse(program).body
                  if isinstance(node, ast.FunctionDef) and node.name == 'kill_posix_tree')
    alive = {100, 101, 102}
    signalled = set()
    model_signal = SimpleNamespace(SIGSTOP='stop', SIGKILL='kill')

    def kill(pid, action):
        assert pid in {100, 101, 102}, 'watchdog signalled an unrelated process'
        if action == model_signal.SIGKILL:
            signalled.add(pid)
            alive.discard(pid)

    def killpg(pid, action):
        assert pid == 100
        if not alive & {100, 101}:
            raise PermissionError('Darwin process group contains only zombies')

    namespace = {
        'os': SimpleNamespace(kill=kill, killpg=killpg), 'signal': model_signal,
        'subprocess': SimpleNamespace(run=lambda *args, **kwargs: SimpleNamespace(
            stdout='100 10 100\n101 100 100\n102 101 102\n300 1 300\n')),
    }
    exec(compile(ast.Module(body=[helper], type_ignores=[]), '<watchdog>', 'exec'), namespace)
    namespace['kill_posix_tree'](100)
    assert signalled == {100, 101, 102}, 'watchdog left a discovered child alive'


def running(pid):
    if os.name == "nt":
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.argtypes = [ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
        kernel.OpenProcess.restype = ctypes.c_void_p
        kernel.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
        kernel.CloseHandle.argtypes = [ctypes.c_void_p]
        handle = kernel.OpenProcess(0x1000, False, pid)
        if not handle:
            if ctypes.get_last_error() == 87:  # ERROR_INVALID_PARAMETER: PID no longer exists.
                return False
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            status = ctypes.c_ulong()
            if not kernel.GetExitCodeProcess(handle, ctypes.byref(status)):
                raise ctypes.WinError(ctypes.get_last_error())
            return status.value == 259  # STILL_ACTIVE
        finally:
            kernel.CloseHandle(handle)
    status = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True, check=False)
    return bool(status.stdout.strip()) and not status.stdout.lstrip().startswith("Z")


def main():
    project = Path(__file__).resolve().parents[1]
    source = (project / "scripts" / "test.sh").read_text(encoding="utf-8")
    check_exited_process_group()
    wrapper = "run_with_timeout() {" + source.split("run_with_timeout() {", 1)[1].split('\nif [[ "$run_only"', 1)[0]
    shell = os.environ.get("DYNLEX_TEST_BASH", "bash")
    with tempfile.TemporaryDirectory(prefix="dynlex-nested-timeout-") as temporary:
        root = Path(temporary)
        direct = root / "direct.sh"
        direct.write_text('PROJECT_DIR=$1\n' + wrapper +
                          '\nrun_with_timeout 5 --isolate-temporaries true "$2" "$3" "$4" "$5"\n',
                          encoding="utf-8", newline="\n")
        artifact_writer = root / "create_artifact.py"
        create_artifact = ("import sys,tempfile\nfrom pathlib import Path\n"
                           "root=Path(tempfile.mkdtemp())\n"
                           "(root/'artifact').write_bytes(b'child artifact')\n"
                           "Path(sys.argv[1]).write_text(str(root))\n"
                           "raise SystemExit(int(sys.argv[2]))\n")
        artifact_writer.write_text(create_artifact, encoding="utf-8")
        for exit_code in (0, 7):
            record = root / f"normal-{exit_code}.temporary"
            result = subprocess.run(
                [shell, direct.as_posix(), project.as_posix(), sys.executable,
                 artifact_writer.as_posix(), record.as_posix(), str(exit_code)],
                capture_output=True, text=True, timeout=10,
            )
            assert result.returncode == exit_code, (result.returncode, result.stdout, result.stderr)
            assert not result.stderr, result.stderr
            assert not Path(record.read_text()).exists(), "completed child left temporary files behind"
        child = root / "child.py"
        pid_file = root / "child.pid"
        parallel_pid_file = root / "parallel.pid"
        orphan_pid_file = root / "orphan.pid"
        child.write_text(
            "import os,sys,tempfile,time\n"
            "from pathlib import Path\n"
            "temporary = Path(tempfile.mkdtemp(prefix='dynlex-timeout-child-'))\n"
            "(temporary / 'artifact').write_bytes(b'child artifact')\n"
            "Path(sys.argv[1] + '.temporary').write_text(str(temporary))\n"
            "Path(sys.argv[1]).write_text(str(os.getpid()))\n"
            "time.sleep(60)\n", encoding="utf-8",
        )
        (root / "orphan.py").write_text(
            "import subprocess,sys\n"
            "subprocess.Popen([sys.executable, sys.argv[1], sys.argv[2]])\n",
            encoding="utf-8",
        )
        script = root / "nested.sh"
        script.write_text('PROJECT_DIR=$2\n' + wrapper + '''
if [[ "$1" == inner ]]; then
    run_with_timeout 30 "$3" "$4/child.py" "$4/child.pid" &
    run_with_timeout 30 "$3" "$4/child.py" "$4/parallel.pid" &
    if [[ "$6" == windows ]]; then
        "$3" "$4/orphan.py" "$4/child.py" "$4/orphan.pid" || exit
    fi
    wait
else
    run_with_timeout "$6" --isolate-temporaries true "$5" "$0" inner "$2" "$3" "$4" "$5" "$7"
fi
''', encoding="utf-8", newline="\n")
        pid_files = [pid_file, parallel_pid_file]
        if os.name == "nt":
            # The job keeps descendants even after their direct parent exits.
            pid_files.append(orphan_pid_file)
        try:
            started = time.monotonic()
            result = subprocess.run(
                [shell, script.as_posix(), "outer", project.as_posix(), sys.executable, root.as_posix(), shell,
                 "3" if os.name == "nt" else "1", "windows" if os.name == "nt" else "posix"],
                capture_output=True, text=True, timeout=10,
            )
            assert all(path.exists() for path in pid_files), "nested children never started"
            pids = [int(path.read_text()) for path in pid_files]
            assert result.returncode == 124, (result.returncode, result.stdout, result.stderr)
            assert time.monotonic() - started < 10, "watchdog did not return promptly"
            assert all(not running(pid) for pid in pids), "outer timeout left a nested timed process running"
            assert all(not Path(path.read_text()).exists() for path in root.glob('*.temporary')), \
                "outer timeout left child temporary files behind"
        finally:
            for path in pid_files:
                if path.exists():
                    pid = int(path.read_text())
                    if running(pid):
                        if os.name == "nt":
                            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], check=True,
                                           stdout=subprocess.DEVNULL)
                        else:
                            os.kill(pid, signal.SIGKILL)
            for path in root.glob('*.temporary'):
                temporary_path = Path(path.read_text())
                if temporary_path.exists():
                    shutil.rmtree(temporary_path)


if __name__ == "__main__":
    main()
