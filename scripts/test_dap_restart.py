#!/usr/bin/env python3

import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from natvis_probe import DapClient


def wait_for(predicate):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        if result := predicate():
            return result
        time.sleep(0.01)
    raise AssertionError(f"Timed out waiting for {predicate}")


def children(pid):
    return [int(value) for value in Path(f"/proc/{pid}/task/{pid}/children").read_text().split()]


def program(marker):
    return (
        f'@intrinsic("discard", @intrinsic("call", "libc", "creat", @intrinsic("type", "int", 32), "{marker}", 384))\n'
        '@intrinsic("discard", @intrinsic("call", "libc", "sleep", @intrinsic("type", "int", 32), 60))\n'
    )


def run(compiler, workspace):
    source = workspace / "debug program.dl"
    source.write_text(program("first"))
    launch = {"program": str(source), "cwd": str(workspace)}
    owned_processes = []
    with (workspace / "adapter.log").open("w+") as log:
        process = subprocess.Popen(
            [compiler, "--dap"], cwd=workspace,
            env={**os.environ, "XDG_CACHE_HOME": str(workspace / "cache")},
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log,
        )
        dap = DapClient(process)
        pending_events = []

        def request(command, arguments=None, success=True):
            response, events = dap.wait_response(dap.send(command, arguments))
            assert response["success"] == success, response
            assert all(event.get("event") != "terminated" for event in events), events
            pending_events.extend(events)
            return response

        def wait_for_breakpoint():
            while True:
                event = pending_events.pop(0) if pending_events else dap.read_message()
                assert event.get("event") != "terminated", event
                if event.get("event") == "stopped":
                    assert event["body"]["reason"] == "breakpoint", event
                    return

        def remember(pid):
            owned_processes.append(os.pidfd_open(pid))
            return Path(f"/proc/{pid}")

        try:
            capabilities = request("initialize", {"adapterID": "dynlex"})["body"]
            assert capabilities.get("supportsRestartRequest"), capabilities
            request("launch", launch)
            debugger, = wait_for(lambda: children(process.pid))
            debugger_process = remember(debugger)
            breakpoints = request("setBreakpoints", {"source": {"path": str(source)}, "breakpoints": [{"line": 1}]})
            assert breakpoints["body"]["breakpoints"][0]["verified"], breakpoints
            request("configurationDone")
            wait_for_breakpoint()
            first, = children(debugger)
            first_process = remember(first)
            request("continue", {"threadId": 1})
            wait_for((workspace / "first").exists)

            source.write_text(program("second"))
            request("restart", {"arguments": launch})
            wait_for_breakpoint()
            assert not first_process.exists(), "The old process is still alive after restart"
            assert children(process.pid) == [debugger], "Restart replaced GDB"
            second, = children(debugger)
            second_process = remember(second)
            request("continue", {"threadId": 1})
            wait_for((workspace / "second").exists)

            source.write_text("unmatchable debug restart expression\n")
            failed = request("restart", {"arguments": launch}, success=False)
            assert "Compilation failed" in failed["message"], failed
            assert not second_process.exists(), "Compilation failed without stopping the old process"

            source.write_text(program("third"))
            request("restart", {"arguments": launch})
            wait_for_breakpoint()
            third, = children(debugger)
            third_process = remember(third)
            request("continue", {"threadId": 1})
            wait_for((workspace / "third").exists)

            request("disconnect", {"terminateDebuggee": True})
            assert not third_process.exists(), "Disconnect acknowledged before the program exited"
            assert not debugger_process.exists(), "Disconnect acknowledged before GDB exited"
            assert not list(workspace.glob("*.debug_bin")), "Disconnect left a debug executable behind"
            assert process.wait(timeout=2) == 0
        except Exception:
            log.seek(0)
            print(log.read(), file=sys.stderr)
            raise
        finally:
            for handle in reversed(owned_processes):
                try:
                    signal.pidfd_send_signal(handle, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                os.close(handle)
            if process.poll() is None:
                process.kill()
                process.wait(timeout=2)


if __name__ == "__main__":
    if sys.platform != "linux" or not shutil.which("gdb"):
        print("DAP restart test requires GDB and Linux process inspection")
    else:
        with tempfile.TemporaryDirectory(prefix="dynlex dap restart ") as temporary:
            run(Path(sys.argv[1]).resolve(), Path(temporary))
