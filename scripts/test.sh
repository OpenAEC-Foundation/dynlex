#!/bin/bash
set -uo pipefail
# Fixtures, compiler diagnostics and generated shell source use UTF-8 everywhere.
export PYTHONUTF8=1

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PROJECT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
suite=required
run_only=false
suite_worker=false
build_args=()
for arg in "$@"; do
    case "$arg" in
    --integration) suite=integration ;;
    --compiler-regressions) suite=compiler-regressions ;;
    --run-only) run_only=true ;;
    --suite-worker) run_only=true; suite_worker=true ;;
    *) build_args+=("$arg") ;;
    esac
done
TESTS_DIR="$PROJECT_DIR/tests/$suite"
source "$SCRIPT_DIR/test_fixture_options.sh"

is_windows=false
execution_timeout_scale=1
case "$(uname -s | tr '[:upper:]' '[:lower:]')" in
    *mingw*|*msys*|*cygwin*)
        is_windows=true
        # Process and on-demand tool startup is substantially slower and more variable under Git Bash.
        execution_timeout_scale=3
        ;;
esac

if ! DYNLEX_TEST_BASH="$(command -v bash)" || [[ ! -f "$DYNLEX_TEST_BASH" ]]; then
    echo "The test suite requires Bash." >&2
    exit 1
fi
if [[ "$is_windows" == "true" ]]; then
    if ! command -v cygpath >/dev/null 2>&1; then
        echo "The Windows test suite requires Git Bash's cygpath." >&2
        exit 1
    fi
    DYNLEX_TEST_BASH="$(cygpath -w "$DYNLEX_TEST_BASH")"
fi
export DYNLEX_TEST_BASH

COMPILER="$PROJECT_DIR/build/dynlex"
if [[ "$is_windows" == "true" ]]; then
    COMPILER+=".exe"
fi

# Colors
RED=$'\033[0;31m'
GREEN=$'\033[0;32m'
YELLOW=$'\033[0;33m'
NC=$'\033[0m'

passed=0
failed=0
skipped=0
failures=()
test_output=""

# Known failing tests — these don't count as unexpected failures
KNOWN_FAILURES=""

now_ms() {
    local timestamp="${EPOCHREALTIME:-}"
    if [[ -n "$timestamp" ]]; then
        local fraction="${timestamp#*.}"
        printf -v "$1" '%d' "$(( ${timestamp%.*} * 1000 + 10#${fraction:0:3} ))"
    else
        # The macOS system Bash has SECONDS but no EPOCHREALTIME.
        printf -v "$1" '%d' "$((SECONDS * 1000))"
    fi
}

elapsed_ms_since() {
    local finish_ms
    now_ms finish_ms
    printf -v "$2" '%d' "$((finish_ms - $1))"
}

append_test_output() {
    test_output+="$1"$'\n'
}

append_test_result() {
    local status="$1"
    local color="$2"
    local test_name="$3"
    local detail="${4:-}"
    local elapsed_ms="${5:-}"
    local line="${color}${status}${NC} $test_name"

    if [[ -n "$detail" ]]; then
        line+=" ($detail"
        if [[ -n "$elapsed_ms" ]]; then
            line+=", ${elapsed_ms} ms"
        fi
        line+=")"
    elif [[ -n "$elapsed_ms" ]]; then
        line+=" (${elapsed_ms} ms)"
    fi

    append_test_output "$line"
    if [[ "$status" == "FAIL" ]]; then
        printf '%s\n' "$line" >&2
    fi
}

normalize_output() {
    local text="${1//$'\r'/}"
    printf '%s' "$text"
}

normalize_diagnostics() {
    [[ -n "$1" ]] || return 0
    local reject_line_numbers="${2:-false}"
    local arguments=("$PROJECT_DIR")
    if [[ "$reject_line_numbers" == "true" ]]; then
        arguments+=("--reject-line-numbers")
    fi
    printf "%s" "$1" | python3 -B "$SCRIPT_DIR/diagnostic_expectations.py" "${arguments[@]}"
}

render_output_difference() {
    diff -u \
        --label expected \
        --label actual \
        <(printf "%s\n" "$1") \
        <(printf "%s\n" "$2") | head -n 40 || true
}

run_with_timeout() {
    local seconds="$1"
    shift
    local arguments_file=""
    local standard_input_file=""
    local standard_input_bytes_file=""
    local working_directory_file=""
    local environment_file=""
    local isolate_temporaries=false
    local stream_output=false
    while [[ "${1:-}" == --* ]]; do
        if [[ "$1" == --stream-output ]]; then
            stream_output=true
            shift
            continue
        fi
        if [[ $# -lt 2 ]]; then
            echo "run_with_timeout: ${1:-option} requires a path" >&2
            return 125
        fi
        case "$1" in
        --arguments-file) arguments_file="$2" ;;
        --standard-input-bytes-file) standard_input_bytes_file="$2" ;;
        --standard-input-file) standard_input_file="$2" ;;
        --working-directory-file) working_directory_file="$2" ;;
        --environment-file) environment_file="$2" ;;
        --isolate-temporaries) isolate_temporaries="$2" ;;
        *)
            echo "run_with_timeout: unknown option $1" >&2
            return 125
            ;;
        esac
        shift 2
    done
    python3 - "$seconds" "$arguments_file" "$standard_input_file" "$standard_input_bytes_file" "$working_directory_file" "$environment_file" "$PROJECT_DIR" "$isolate_temporaries" "$stream_output" "$@" <<'PY'
import atexit
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile

timeout_seconds = int(sys.argv[1])
arguments_file = sys.argv[2]
standard_input_file = sys.argv[3]
standard_input_bytes_file = sys.argv[4]
working_directory_file = sys.argv[5]
environment_file = sys.argv[6]
project_directory = Path(sys.argv[7])
isolate_temporaries = sys.argv[8] == "true"
stream_output = sys.argv[9] == "true"
cmd = sys.argv[10:]
if arguments_file:
    data = Path(arguments_file).read_bytes()
    argument_lines = [] if not data else data.split(b"\n")
    if argument_lines and argument_lines[-1] == b"":
        argument_lines.pop()
    for index, line in enumerate(argument_lines, start=1):
        if line.endswith(b"\r"):
            line = line[:-1]
        if b"\0" in line:
            sys.stderr.write(f"NUL byte in argument metadata line {index}\n")
            sys.exit(125)
        try:
            cmd.append(line.decode("utf-8"))
        except UnicodeDecodeError as error:
            sys.stderr.write(f"Invalid UTF-8 in argument metadata line {index}: {error}\n")
            sys.exit(125)
standard_input = None
if standard_input_file:
    standard_input = Path(standard_input_file).read_bytes()
if standard_input_bytes_file:
    if standard_input is not None:
        sys.stderr.write("Only one standard-input metadata file may be used\n")
        sys.exit(125)
    standard_input = bytearray()
    for token in Path(standard_input_bytes_file).read_text(encoding="ascii").split():
        fields = token.split("*")
        if len(fields) > 2 or len(fields[0]) != 2:
            sys.stderr.write(f"Invalid standard-input byte token: {token}\n")
            sys.exit(125)
        try:
            value = int(fields[0], 16)
            count = int(fields[1], 10) if len(fields) == 2 else 1
        except ValueError:
            sys.stderr.write(f"Invalid standard-input byte token: {token}\n")
            sys.exit(125)
        if count < 1:
            sys.stderr.write(f"Invalid standard-input byte count: {token}\n")
            sys.exit(125)
        standard_input.extend(bytes([value]) * count)
    standard_input = bytes(standard_input)

working_directory = None
if working_directory_file:
    try:
        working_directory_text = Path(working_directory_file).read_text(encoding="utf-8")
    except UnicodeDecodeError as error:
        sys.stderr.write(f"Invalid UTF-8 in working-directory metadata: {error}\n")
        sys.exit(125)
    working_directory_text = working_directory_text.rstrip("\r\n")
    if not working_directory_text or "\n" in working_directory_text or "\r" in working_directory_text or "\0" in working_directory_text:
        sys.stderr.write("Working-directory metadata must contain one non-empty path\n")
        sys.exit(125)
    working_directory = Path(working_directory_text)
    if not working_directory.is_absolute():
        working_directory = project_directory / working_directory
    if not working_directory.is_dir():
        sys.stderr.write(f"Test working directory does not exist: {working_directory}\n")
        sys.exit(125)

process_environment = None
if environment_file:
    try:
        environment_lines = Path(environment_file).read_text(encoding="utf-8").splitlines()
    except UnicodeDecodeError as error:
        sys.stderr.write(f"Invalid UTF-8 in environment metadata: {error}\n")
        sys.exit(125)
    process_environment = os.environ.copy()
    configured_names = set()
    for index, line in enumerate(environment_lines, start=1):
        if "\0" in line:
            sys.stderr.write(f"NUL byte in environment metadata line {index}\n")
            sys.exit(125)
        name, separator, value = line.partition("=")
        if not separator or re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name) is None:
            sys.stderr.write(f"Invalid environment metadata line {index}\n")
            sys.exit(125)
        if name in configured_names:
            sys.stderr.write(f"Duplicate environment variable {name} on line {index}\n")
            sys.exit(125)
        configured_names.add(name)
        process_environment[name] = value

if isolate_temporaries:
    temporary_root = tempfile.TemporaryDirectory(prefix="dynlex-test-suite-")
    atexit.register(temporary_root.cleanup)
    if process_environment is None:
        process_environment = os.environ.copy()
    temporary_path = Path(temporary_root.name).as_posix()
    process_environment.update({name: temporary_path for name in ("TMPDIR", "TMP", "TEMP")})

popen_options = {
    "stdout": None if stream_output else subprocess.PIPE,
    # The suite compares combined output. Capture one pipe rather than replaying
    # two streams in an order determined by this Python process's buffering.
    "stderr": subprocess.STDOUT,
}
if standard_input is not None:
    popen_options["stdin"] = subprocess.PIPE
if working_directory is not None:
    popen_options["cwd"] = working_directory
if process_environment is not None:
    popen_options["env"] = process_environment
sys.path.insert(0, str(project_directory / "scripts"))
from process_error_mode import unattended_child_processes
with unattended_child_processes():
    if os.name == "nt":
        from windows_test_job import WindowsTestJob
        job = WindowsTestJob()
        atexit.register(job.close)
        process = job.start(cmd, **popen_options)
    else:
        process = subprocess.Popen(cmd, start_new_session=True, **popen_options)

def kill_posix_tree(pid):
    # Nested watchdogs create separate sessions. Freeze the tree before killing
    # parents so their descendants cannot fork or be reparented during discovery.
    tracked = set()
    try:
        try:
            os.killpg(pid, signal.SIGSTOP)
        except ProcessLookupError:
            pass
        while True:
            snapshot = subprocess.run(
                ["ps", "-axo", "pid=,ppid=,pgid="],
                capture_output=True, text=True, check=True,
            )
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
        # Every discovered process is stopped, so it cannot fork during cleanup.
        # Signal each PID once; Darwin rejects a second group kill when only
        # zombies remain in that group.
        for child in tracked:
            try:
                os.kill(child, signal.SIGKILL)
            except ProcessLookupError:
                pass

try:
    output, _ = process.communicate(input=standard_input, timeout=timeout_seconds)
except subprocess.TimeoutExpired:
    termination_error = b""
    if os.name == "nt":
        job.terminate()
    else:
        kill_posix_tree(process.pid)

    try:
        output, _ = process.communicate(timeout=5)
    except subprocess.TimeoutExpired as cleanup_timeout:
        if process.poll() is None:
            process.kill()
        if not stream_output:
            process.stdout.close()
        process.wait(timeout=5)
        output = cleanup_timeout.output or b""
        termination_error += b"Timed-out process tree did not release its output pipes\n"

    if output:
        sys.stdout.buffer.write(output)
        sys.stdout.buffer.flush()
    if termination_error:
        sys.stderr.buffer.write(termination_error)
        sys.exit(125)
    sys.exit(124)

if output:
    sys.stdout.buffer.write(output)
    sys.stdout.buffer.flush()
if process.returncode < 0:
    signal_number = -process.returncode
    if signal_number <= 127:
        sys.exit(128 + signal_number)
    sys.stderr.write(f"Process terminated by signal {signal_number}\n")
    sys.exit(125)
if process.returncode > 255:
    status = process.returncode & 0xFFFFFFFF
    if status == 0xC0000409:
        sys.exit(134)
    sys.stderr.write(f"Process terminated with Windows status 0x{status:08X}\n")
    sys.exit(125)
sys.exit(process.returncode)
PY
}

if [[ "$run_only" != "true" ]]; then
    printf '%s\n' "${YELLOW}Building compiler...${NC}"
    "$SCRIPT_DIR/build.sh" --test-tools "${build_args[@]+"${build_args[@]}"}"
    build_exit=$?
    if [[ $build_exit -ne 0 ]]; then
        printf '%s\n' "${RED}Build failed.${NC}"
        exit $build_exit
    fi
    printf '%s\n' "${GREEN}Compiler build complete.${NC}"
fi

if [[ "$suite" == required && "$suite_worker" != true ]]; then
    run_with_timeout 120 --isolate-temporaries true --stream-output "$DYNLEX_TEST_BASH" "$SCRIPT_DIR/test.sh" --suite-worker
    suite_exit=$?
    if [[ $suite_exit -eq 124 ]]; then
        printf '%s\n' "${RED}Required tests exceeded the 120-second budget.${NC}"
    fi
    exit "$suite_exit"
fi

if ! (cd "$PROJECT_DIR" && python3 -B "$SCRIPT_DIR/check_no_elf_binaries.py"); then
    exit 1
fi
if ! TEST_OUTPUT_DIR="$(mktemp -d "${TMPDIR:-/tmp}/dynlex-${suite}-tests.XXXXXX")"; then
    echo "Failed to create the test output directory." >&2
    exit 1
fi

cleanup_test_output() {
    rm -rf -- "$TEST_OUTPUT_DIR"
}
trap cleanup_test_output EXIT

now_ms total_start_ms

run_fixture_tests() {
local fixture_shard=${1:-0} fixture_shards=${2:-1} fixture_index=0
local TEST_OUTPUT_DIR="$TEST_OUTPUT_DIR/fixtures-$fixture_shard"
mkdir -p "$TEST_OUTPUT_DIR" || return
for test_dir in "$TESTS_DIR"/*/; do
    fixture_index=$((fixture_index + 1))
    [[ $(((fixture_index - 1) % fixture_shards)) == "$fixture_shard" ]] || continue
    now_ms test_start_ms
    test_dir="${test_dir%/}"
    test_name="${test_dir##*/}"
    echo "Testing $test_name..."
    source_file="$test_dir/main.dl"
    expected_file="$test_dir/expected.txt"
    output_binary="$TEST_OUTPUT_DIR/main.out"
    stack_limit_file="$test_dir/stack_limit_kb.txt"
    arguments_file="$test_dir/arguments.txt"
    standard_input_file="$test_dir/standard_input.txt"
    standard_input_bytes_file="$test_dir/standard_input.bytes"
    working_directory_file="$test_dir/working_directory.txt"
    environment_file="$test_dir/environment.txt"
    expected_runtime_failure_file="$test_dir/expected_runtime_failure.txt"
    if [[ "$is_windows" == "true" ]]; then
        output_binary="$TEST_OUTPUT_DIR/main.exe"
    fi

    if [[ ! -f "$source_file" ]]; then
        elapsed_ms_since "$test_start_ms" test_elapsed_ms
        append_test_result "FAIL" "$RED" "$test_name" "missing main.dl" "$test_elapsed_ms"
        ((failed++))
        failures+=("$test_name")
        continue
    fi

    expected_diagnostics_file="$test_dir/expected_diagnostics.txt"
    expected_diagnostics=""
    normalized_expected_diagnostics=""
    has_expected_diagnostics=false
    if [[ -f "$expected_diagnostics_file" ]]; then
        expected_diagnostics=$(<"$expected_diagnostics_file")
        normalized_expected_diagnostics=$(normalize_diagnostics "$expected_diagnostics" true 2>&1)
        expected_diagnostics_exit=$?
        if [[ $expected_diagnostics_exit -ne 0 ]]; then
            elapsed_ms_since "$test_start_ms" test_elapsed_ms
            append_test_result "FAIL" "$RED" "$test_name" "invalid expected diagnostics" "$test_elapsed_ms"
            append_test_output "  $normalized_expected_diagnostics"
            ((failed++))
            failures+=("$test_name")
            continue
        fi
        has_expected_diagnostics=true
    fi

    # Integration applications include the optimizing backend's work on libraries.
    compile_timeout=10
    if [[ "$suite" == integration ]]; then
        compile_timeout=30
    fi
    # Native Windows compiler processes have higher startup and I/O overhead.
    if [[ "$is_windows" == "true" ]]; then
        compile_timeout=$((compile_timeout * 2))
    fi
    if [[ -f "$test_dir/compile_timeout_seconds.txt" ]] &&
        ! compile_timeout=$(dynlex_fixture_compile_timeout "$test_dir" "$compile_timeout"); then
        elapsed_ms_since "$test_start_ms" test_elapsed_ms
        append_test_result "FAIL" "$RED" "$test_name" "invalid compile_timeout_seconds.txt" "$test_elapsed_ms"
        ((failed++))
        failures+=("$test_name")
        continue
    fi
    rm -f "$output_binary"
    compile_command=("$COMPILER" "$source_file" -o "$output_binary")
    if [[ "$suite" == required ]]; then
        compile_command+=(--no-incremental)
    fi
    if [[ -f "$stack_limit_file" && "$is_windows" != "true" ]]; then
        stack_limit_kb=$(<"$stack_limit_file")
        if [[ ! "$stack_limit_kb" =~ ^[1-9][0-9]*$ ]]; then
            elapsed_ms_since "$test_start_ms" test_elapsed_ms
            append_test_result "FAIL" "$RED" "$test_name" "invalid stack_limit_kb.txt" "$test_elapsed_ms"
            ((failed++))
            failures+=("$test_name")
            continue
        fi
        compile_output=$( (ulimit -s "$stack_limit_kb"; run_with_timeout "$compile_timeout" "${compile_command[@]}") 2>&1)
    else
        compile_output=$(run_with_timeout "$compile_timeout" "${compile_command[@]}" 2>&1)
    fi
    compile_exit=$?
    if [[ $compile_exit -eq 124 ]]; then
        elapsed_ms_since "$test_start_ms" test_elapsed_ms
        append_test_result "FAIL" "$RED" "$test_name" "compilation timed out" "$test_elapsed_ms"
        ((failed++))
        failures+=("$test_name")
        continue
    fi
    if [[ $compile_exit -eq 125 ]]; then
        elapsed_ms_since "$test_start_ms" test_elapsed_ms
        append_test_result "FAIL" "$RED" "$test_name" "compiler terminated abnormally" "$test_elapsed_ms"
        [[ -n "$compile_output" ]] && append_test_output "  $compile_output"
        ((failed++))
        failures+=("$test_name")
        continue
    fi
    if [[ $compile_exit -ge 128 ]]; then
        elapsed_ms_since "$test_start_ms" test_elapsed_ms
        signal=$((compile_exit - 128))
        append_test_result "FAIL" "$RED" "$test_name" "compiler crashed with signal ${signal}" "$test_elapsed_ms"
        [[ -n "$compile_output" ]] && append_test_output "  $compile_output"
        ((failed++))
        failures+=("$test_name")
        continue
    fi
    output_binary_exists=false
    if [[ -f "$output_binary" ]]; then
        output_binary_exists=true
    fi
    if [[ "$is_windows" != "true" && ! -x "$output_binary" ]]; then
        output_binary_exists=false
    fi

    normalized_compile_output=$(normalize_diagnostics "$compile_output")

    if [[ "$normalized_compile_output" != "$normalized_expected_diagnostics" ]]; then
        elapsed_ms_since "$test_start_ms" test_elapsed_ms
        if [[ "$has_expected_diagnostics" == "true" ]]; then
            append_test_result "FAIL" "$RED" "$test_name" "diagnostics mismatch" "$test_elapsed_ms"
            append_test_output "  Compiler exit:        $compile_exit"
            append_test_output "  Expected diagnostics: $(head -c 400 <<< "$expected_diagnostics")"
            append_test_output "  Actual diagnostics:   $(head -c 400 <<< "$compile_output")"
        else
            append_test_result "FAIL" "$RED" "$test_name" "unexpected diagnostics" "$test_elapsed_ms"
            append_test_output "  Compiler exit:      $compile_exit"
            append_test_output "  Actual diagnostics: $(head -c 400 <<< "$compile_output")"
        fi
        ((failed++))
        failures+=("$test_name")
        continue
    fi

    if [[ $compile_exit -ne 0 || "$output_binary_exists" != "true" ]]; then
        if [[ "$has_expected_diagnostics" == "true" && ! -f "$expected_file" ]]; then
            elapsed_ms_since "$test_start_ms" test_elapsed_ms
            append_test_result "PASS" "$GREEN" "$test_name" "" "$test_elapsed_ms"
            ((passed++))
        else
            elapsed_ms_since "$test_start_ms" test_elapsed_ms
            if [[ "$output_binary_exists" != "true" ]]; then
                append_test_result "FAIL" "$RED" "$test_name" "compiler exited $compile_exit without runnable output" "$test_elapsed_ms"
            else
                append_test_result "FAIL" "$RED" "$test_name" "compilation failed" "$test_elapsed_ms"
            fi
            [[ -n "$compile_output" ]] && append_test_output "  $compile_output"
            ((failed++)) || true
            failures+=("$test_name")
        fi
        continue
    fi

    # Compilation succeeded but this test only expected diagnostics from a failed compile
    if [[ "$has_expected_diagnostics" == "true" && ! -f "$expected_file" ]]; then
        elapsed_ms_since "$test_start_ms" test_elapsed_ms
        append_test_result "FAIL" "$RED" "$test_name" "expected compile diagnostics without runnable output, but compilation succeeded" "$test_elapsed_ms"
        ((failed++))
        failures+=("$test_name")
        continue
    fi

    # Run with the platform-scaled five-second base timeout.
    run_command=(run_with_timeout $((5 * execution_timeout_scale)))
    if [[ -f "$arguments_file" ]]; then
        run_command+=(--arguments-file "$arguments_file")
    fi
    if [[ -f "$standard_input_file" ]]; then
        run_command+=(--standard-input-file "$standard_input_file")
    fi
    if [[ -f "$standard_input_bytes_file" ]]; then
        run_command+=(--standard-input-bytes-file "$standard_input_bytes_file")
    fi
    if [[ -f "$working_directory_file" ]]; then
        run_command+=(--working-directory-file "$working_directory_file")
    fi
    if [[ -f "$environment_file" ]]; then
        run_command+=(--environment-file "$environment_file")
    fi
    actual_output=$("${run_command[@]}" "$output_binary" 2>&1)
    run_exit=$?
    if [[ $run_exit -eq 124 ]]; then
        elapsed_ms_since "$test_start_ms" test_elapsed_ms
        append_test_result "FAIL" "$RED" "$test_name" "execution timed out" "$test_elapsed_ms"
        ((failed++))
        failures+=("$test_name")
        continue
    fi
    if [[ $run_exit -eq 125 ]]; then
        elapsed_ms_since "$test_start_ms" test_elapsed_ms
        append_test_result "FAIL" "$RED" "$test_name" "program terminated abnormally" "$test_elapsed_ms"
        [[ -n "$actual_output" ]] && append_test_output "  $actual_output"
        ((failed++))
        failures+=("$test_name")
        continue
    fi
    if [[ -f "$expected_runtime_failure_file" ]]; then
        expected_runtime_failure=$(tr -d '\r\n' < "$expected_runtime_failure_file")
        case "$expected_runtime_failure" in
        abort)
            if [[ "$is_windows" == "true" ]]; then
                expected_run_exit=134
            else
                expected_run_exit=$(python3 -c 'import signal; print(128 + signal.SIGABRT)')
            fi
            ;;
        exit:[0-9]*)
            expected_run_exit="${expected_runtime_failure#exit:}"
            if [[ "$expected_run_exit" -gt 255 ]]; then
                elapsed_ms_since "$test_start_ms" test_elapsed_ms
                append_test_result "FAIL" "$RED" "$test_name" "invalid exit status: $expected_run_exit" "$test_elapsed_ms"
                ((failed++))
                failures+=("$test_name")
                continue
            fi
            ;;
        *)
            elapsed_ms_since "$test_start_ms" test_elapsed_ms
            append_test_result \
                "FAIL" "$RED" "$test_name" \
                "invalid expected_runtime_failure.txt: $expected_runtime_failure" "$test_elapsed_ms"
            ((failed++))
            failures+=("$test_name")
            continue
            ;;
        esac
        if [[ $run_exit -eq $expected_run_exit ]]; then
            elapsed_ms_since "$test_start_ms" test_elapsed_ms
            append_test_result "PASS" "$GREEN" "$test_name" "expected runtime failure" "$test_elapsed_ms"
            ((passed++))
        else
            elapsed_ms_since "$test_start_ms" test_elapsed_ms
            append_test_result \
                "FAIL" "$RED" "$test_name" \
                "expected runtime failure exit $expected_run_exit, got $run_exit" "$test_elapsed_ms"
            [[ -n "$actual_output" ]] && append_test_output "  $actual_output"
            ((failed++))
            failures+=("$test_name")
        fi
        continue
    fi
    if [[ $run_exit -ne 0 ]]; then
        elapsed_ms_since "$test_start_ms" test_elapsed_ms
        append_test_result "FAIL" "$RED" "$test_name" "runtime error, exit $run_exit" "$test_elapsed_ms"
        append_test_output "  $actual_output"
        ((failed++))
        failures+=("$test_name")
        continue
    fi

    # Compare
    expected_output=""
    if [[ -f "$expected_file" ]]; then
        expected_output=$(normalize_output "$(<"$expected_file")")
    fi
    normalized_actual_output=$(normalize_output "$actual_output")
    if [[ "$normalized_actual_output" == "$expected_output" ]]; then
        elapsed_ms_since "$test_start_ms" test_elapsed_ms
        append_test_result "PASS" "$GREEN" "$test_name" "" "$test_elapsed_ms"
        ((passed++))
    else
        elapsed_ms_since "$test_start_ms" test_elapsed_ms
        append_test_result "FAIL" "$RED" "$test_name" "output mismatch" "$test_elapsed_ms"
        append_test_output "$(render_output_difference "$expected_output" "$normalized_actual_output")"
        ((failed++))
        failures+=("$test_name")
    fi
done
return 0
}

source "$SCRIPT_DIR/test_suite_groups.sh"

run_auxiliary_test() {
    local test_name="$1"
    local test_suite=integration
    case "$test_name" in
    elf_binary_guard|dl_file_discovery|fixture_compile_budget|required_focus|suite_groups|diagnostic_expectations|process_error_mode|dependency_installer|runtime_feature_macros|embedded_directory|project_version|llvm_toolchain|build_arguments|entrypoint_checker|numeric_literals|class_layout|incremental_compilation|incremental_required_schedule|incremental_cache_entries|data_declaration_cache|data_declaration_schedule|cache_codec|import_root_consistency|pattern_precedence|associative_grouping|compiler_stack|nested_timeout|timeout_output|project_package_imports|project_package_manager|benchmark_staging)
        test_suite=required ;;
    incremental_regression_base|incremental_regression_dependencies|incremental_regression_native)
        test_suite=compiler-regressions ;;
    esac
    if [[ "$suite" != "$test_suite" && !( "$suite" == integration && "$test_suite" == compiler-regressions ) ]]; then
        return
    fi
    local base_timeout_seconds="$2"
    local timeout_seconds=$((base_timeout_seconds * execution_timeout_scale))
    shift 2

    local test_start_ms
    local auxiliary_output
    local auxiliary_exit
    local test_elapsed_ms
    echo "Testing $test_name..."
    now_ms test_start_ms
    auxiliary_output=$(run_with_timeout "$timeout_seconds" "$@" 2>&1)
    auxiliary_exit=$?
    elapsed_ms_since "$test_start_ms" test_elapsed_ms
    local progress="Auxiliary check $test_name finished in $test_elapsed_ms ms (exit $auxiliary_exit)."
    if [[ $auxiliary_exit -ne 0 && -n "$auxiliary_output" ]]; then
        progress+=$'\n'"$auxiliary_output"
    fi
    printf '%s\n' "$progress" >&2
    if [[ $auxiliary_exit -eq 0 ]]; then
        append_test_result "PASS" "$GREEN" "$test_name" "" "$test_elapsed_ms"
        ((passed++))
    else
        append_test_result "FAIL" "$RED" "$test_name" "exit $auxiliary_exit" "$test_elapsed_ms"
        [[ -n "$auxiliary_output" ]] && append_test_output "  $auxiliary_output"
        ((failed++)) || true
        failures+=("$test_name")
    fi
    return 0
}

run_toolchain_checks() {
    run_auxiliary_test "llvm_toolchain" 10 python3 -B "$SCRIPT_DIR/test_llvm_toolchain.py"
    run_auxiliary_test "build_arguments" 10 python3 -B "$SCRIPT_DIR/test_build_arguments.py" "$PROJECT_DIR"
}

if [[ "$suite" == required ]]; then
    start_test_group incremental run_auxiliary_test \
        "incremental_compilation" 30 python3 -B "$SCRIPT_DIR/test_incremental_compilation.py" "$PROJECT_DIR" --required
    incremental_worker=$test_group_worker
    start_test_group toolchain run_toolchain_checks
    toolchain_worker=$test_group_worker
    # Finish this short serial edit sequence before fixture and cache-edit
    # fanout competes for compiler/linker startup within its own time budget.
    wait "$incremental_worker" || exit "$?"
fi

if [[ "$suite" == required ]]; then
    # Keep these short edit sequences ahead of fixture fanout while the
    # independent source-only guard runs against the checkout.
    start_test_group data_declarations run_auxiliary_test \
        "data_declaration_cache" 30 python3 -B "$SCRIPT_DIR/test_data_declaration_cache.py" "$COMPILER"
    data_declarations_worker=$test_group_worker
    run_auxiliary_test "elf_binary_guard" 10 python3 -B "$SCRIPT_DIR/test_no_elf_binaries.py"
    wait "$data_declarations_worker" || exit "$?"
fi

# Run fixtures concurrently with the independent auxiliary checks in the short gate.
# Integration checks keep their existing single-group memory budget.
if [[ "$suite" == required ]]; then
    fixture_workers=()
    for partition in 0 1 2 3 4 5 6 7; do
        start_test_group "fixture_$partition" run_fixture_tests "$partition" 8
        fixture_workers+=("$test_group_worker")
    done
elif [[ "$suite" == integration ]]; then
    run_fixture_tests
fi

for group in base dependencies native; do
    run_auxiliary_test "incremental_regression_$group" 600 \
        python3 -B "$SCRIPT_DIR/test_incremental_compilation.py" "$PROJECT_DIR" "--regression-$group"
done

run_auxiliary_test "dl_file_discovery" 10 python3 -B "$SCRIPT_DIR/test_dl_files.py"
run_auxiliary_test "fixture_compile_budget" 10 python3 -B "$SCRIPT_DIR/test_fixture_options.py"
run_auxiliary_test "required_focus" 10 python3 -B "$SCRIPT_DIR/test_required_focus.py"
run_auxiliary_test "suite_groups" 10 python3 -B "$SCRIPT_DIR/test_suite_groups.py"
run_auxiliary_test "data_declaration_schedule" 10 python3 -B "$SCRIPT_DIR/test_data_declaration_schedule.py"
run_auxiliary_test "incremental_required_schedule" 10 python3 -B "$SCRIPT_DIR/test_incremental_required_schedule.py"
run_auxiliary_test "diagnostic_expectations" 10 python3 -B "$SCRIPT_DIR/test_diagnostic_expectations.py"
run_auxiliary_test "process_error_mode" 10 python3 -B "$SCRIPT_DIR/test_process_error_mode.py"
run_auxiliary_test "dependency_installer" 10 python3 -B "$SCRIPT_DIR/test_install.py"
run_auxiliary_test "runtime_feature_macros" 10 python3 -B "$SCRIPT_DIR/test_runtime_feature_macros.py"
run_auxiliary_test "vulkan_test_environment" 10 python3 -B "$SCRIPT_DIR/test_vulkan_test_environment.py"
run_auxiliary_test "benchmark_staging" 10 python3 -B "$SCRIPT_DIR/test_benchmark_staging.py" "$PROJECT_DIR"
if [[ "$is_windows" == "true" ]]; then
    run_auxiliary_test \
        "windows_dependency_installer" 10 \
        pwsh -NoProfile -File "$SCRIPT_DIR/test_windows_toolchain.ps1"
else
    run_auxiliary_test \
        "macos_dependency_staging" 10 \
        python3 -B "$SCRIPT_DIR/test_macos_dependency_staging.py"
    run_auxiliary_test "process_posix_write" 10 python3 -B "$SCRIPT_DIR/test_process_posix_write.py"
fi
run_auxiliary_test "embedded_directory" 10 python3 -B "$SCRIPT_DIR/test_embedded_directory.py"
run_auxiliary_test "project_version" 10 python3 -B "$SCRIPT_DIR/test_project_version.py"
run_auxiliary_test "entrypoint_checker" 60 python3 -B "$SCRIPT_DIR/test_entrypoint_checker.py" "$COMPILER"
run_auxiliary_test "numeric_literals" 30 python3 -B "$SCRIPT_DIR/test_numeric_literals.py" "$PROJECT_DIR"
run_auxiliary_test "class_layout" 30 python3 -B "$SCRIPT_DIR/test_class_layout.py" "$PROJECT_DIR"
run_auxiliary_test "incremental_module_partition" 30 python3 -B "$SCRIPT_DIR/test_incremental_module_partition.py" "$PROJECT_DIR"
run_auxiliary_test "incremental_cache_entries" 600 python3 -B "$SCRIPT_DIR/test_incremental_cache_entries.py" "$PROJECT_DIR"
run_auxiliary_test "cache_codec" 10 python3 -B "$SCRIPT_DIR/test_cache_codec.py" "$PROJECT_DIR"
run_auxiliary_test "incremental_compilation_integration" 600 python3 -B "$SCRIPT_DIR/test_incremental_compilation.py" "$PROJECT_DIR" --integration
run_auxiliary_test "address_provenance" 600 python3 -B "$SCRIPT_DIR/test_address_provenance.py" "$PROJECT_DIR"
run_auxiliary_test "expression_ownership" 600 python3 -B "$SCRIPT_DIR/test_expression_ownership.py" "$PROJECT_DIR"
run_auxiliary_test "path_utils" 30 python3 -B "$SCRIPT_DIR/test_path_utils.py" "$PROJECT_DIR"
run_auxiliary_test "native_target" 30 python3 -B "$SCRIPT_DIR/test_native_target.py" "$PROJECT_DIR"
if [[ "$is_windows" != "true" ]]; then
    run_auxiliary_test \
        "vulkan_graphics_runtime" 120 python3 -B "$SCRIPT_DIR/test_graphics_runtime_vulkan.py" "$PROJECT_DIR" "$COMPILER"
fi
run_auxiliary_test "macos_signature_verifier" 10 python3 -B "$SCRIPT_DIR/test_verify_macos_signature.py"
run_auxiliary_test "release_executable_architecture" 10 python3 -B "$PROJECT_DIR/tests/release/test_executable_architecture.py"
run_auxiliary_test "release_ref" 10 python3 -B "$PROJECT_DIR/tests/release/test_release_ref.py"
run_auxiliary_test "release_fixture_runner" 10 python3 -B "$PROJECT_DIR/tests/release/test_installed_fixtures.py"
run_auxiliary_test "release_script" 45 python3 -B "$PROJECT_DIR/tests/release/test_release_script.py"
run_auxiliary_test "windows_runtime_dependencies" 10 python3 -B "$PROJECT_DIR/tests/release/test_windows_runtime_dependencies.py"
run_auxiliary_test "windows_upgrade_metadata_cmake" 10 cmake -P "$PROJECT_DIR/tests/release/windows_upgrade_metadata.cmake"
run_auxiliary_test "windows_upgrade_metadata" 10 python3 -B "$PROJECT_DIR/tests/release/test_windows_upgrade_metadata.py"
run_auxiliary_test "release_distribution" 30 node "$PROJECT_DIR/tests/release/distribution.mjs"
run_auxiliary_test "calendar_version" 10 node "$PROJECT_DIR/tests/release/calendar_version.mjs"
run_auxiliary_test "import_root_consistency" 60 python3 -B "$SCRIPT_DIR/test_import_roots.py" "$COMPILER"
run_auxiliary_test "project_package_imports" 30 python3 -B "$SCRIPT_DIR/test_package_imports.py" "$COMPILER"
run_auxiliary_test "project_package_manager" 30 node --test "$PROJECT_DIR"/packages/tests/*.test.mjs
run_auxiliary_test "pattern_precedence" 60 python3 -B "$SCRIPT_DIR/test_pattern_precedence.py" "$COMPILER"
run_auxiliary_test "associative_grouping" 30 python3 -B "$SCRIPT_DIR/test_associative_grouping.py" "$COMPILER"
run_auxiliary_test "compiler_stack" 45 python3 -B "$SCRIPT_DIR/test_compiler_stack.py" "$COMPILER"
run_auxiliary_test "nested_timeout" 10 python3 -B "$SCRIPT_DIR/test_nested_timeout.py"
run_auxiliary_test "timeout_output" 10 python3 -B "$SCRIPT_DIR/test_timeout_output.py"
run_auxiliary_test "completion_visibility" 15 python3 -B "$SCRIPT_DIR/test_completion_visibility.py" "$COMPILER"
run_auxiliary_test \
    "lifecycle_codegen" 15 python3 -B "$SCRIPT_DIR/test_lifecycle_codegen.py" "$COMPILER" \
    "$TESTS_DIR/lifecycle_codegen_allocations/main.dl"
run_auxiliary_test \
    "callable_lifecycle_codegen" 15 python3 -B "$SCRIPT_DIR/test_callable_lifecycle_codegen.py" "$COMPILER" \
    "$TESTS_DIR/callable_managed_argument/main.dl"
run_auxiliary_test \
    "inequality_codegen" 15 python3 -B "$SCRIPT_DIR/test_inequality_codegen.py" "$COMPILER" \
    "$TESTS_DIR/inequality_uses_overloaded_equality/main.dl"
run_auxiliary_test "spirv_main_return" 15 python3 -B "$SCRIPT_DIR/test_spirv_main_return.py" "$COMPILER"
run_auxiliary_test "spirv_call_abi" 60 python3 -B "$SCRIPT_DIR/test_spirv_call_abi.py" "$COMPILER"
run_auxiliary_test "if_chain_shader" 30 node "$PROJECT_DIR/tests/web/if_chain_shader.mjs" "$COMPILER"
run_auxiliary_test "web_runtime_heap" 10 node "$PROJECT_DIR/tests/web/runtime_heap.mjs"
run_auxiliary_test "web_runtime_filesystem" 10 node "$PROJECT_DIR/tests/web/runtime_filesystem.mjs"
run_auxiliary_test "web_runtime_host" 10 node "$PROJECT_DIR/tests/web/runtime_host.mjs"
run_auxiliary_test "web_path_library" 30 node "$PROJECT_DIR/tests/web/path_library.mjs" "$COMPILER"
run_auxiliary_test "web_memory_layout" 30 node "$PROJECT_DIR/tests/web/memory_layout.mjs" "$COMPILER"
run_auxiliary_test "web_runtime_math" 30 node "$PROJECT_DIR/tests/web/runtime_math.mjs" "$COMPILER"
run_auxiliary_test "web_host_callbacks" 30 node "$PROJECT_DIR/tests/web/host_callbacks.mjs" "$COMPILER"
run_auxiliary_test "unicode_property_data" 10 python3 -B "$SCRIPT_DIR/generate_unicode_properties.py" --check
run_auxiliary_test "path_host_runtime" 20 python3 -B "$SCRIPT_DIR/test_path_host_runtime.py"
run_auxiliary_test \
    "filesystem_transaction_runtime" 20 python3 -B "$SCRIPT_DIR/test_filesystem_transaction_runtime.py"
run_auxiliary_test "process_windows_quoting" 10 python3 -B "$SCRIPT_DIR/test_process_windows_quoting.py"
run_auxiliary_test "command_line_argument_targets" 10 python3 -B "$SCRIPT_DIR/test_command_line_argument_targets.py" "$COMPILER"
run_auxiliary_test "shader_intrinsic_targets" 20 python3 -B "$SCRIPT_DIR/test_shader_intrinsic_targets.py" "$COMPILER"
run_auxiliary_test "shader_vertex_inputs" 30 python3 -B "$SCRIPT_DIR/test_shader_vertex_inputs.py" "$COMPILER"
run_auxiliary_test "shader_interpolants" 30 python3 -B "$SCRIPT_DIR/test_shader_interpolants.py" "$COMPILER"
run_auxiliary_test "shader_uniforms" 30 python3 -B "$SCRIPT_DIR/test_shader_uniforms.py" "$COMPILER"
run_auxiliary_test "shader_resources" 30 python3 -B "$SCRIPT_DIR/test_shader_resources.py" "$COMPILER"
run_auxiliary_test "shader_integer_semantics" 30 python3 -B "$SCRIPT_DIR/test_shader_integer_semantics.py" "$COMPILER"
run_auxiliary_test "shader_derivatives" 30 python3 -B "$SCRIPT_DIR/test_shader_derivatives.py" "$COMPILER"
run_auxiliary_test "command_line_source" 120 python3 -B "$SCRIPT_DIR/test_command_line.py" "$COMPILER"
run_auxiliary_test "debug_info" 10 python3 -B "$SCRIPT_DIR/test_debug_info.py" "$COMPILER"
run_auxiliary_test "native_platform_targets" 30 python3 -B "$SCRIPT_DIR/test_native_platform_targets.py" "$PROJECT_DIR" "$COMPILER"
run_auxiliary_test "nested_operand_grouping" 30 python3 -B "$SCRIPT_DIR/test_nested_operand_grouping.py" "$PROJECT_DIR" "$COMPILER"
run_auxiliary_test "string_literal_boundaries" 10 python3 -B "$SCRIPT_DIR/test_string_literal_boundaries.py" "$PROJECT_DIR" "$COMPILER"
run_auxiliary_test "codegen_options" 30 python3 -B "$SCRIPT_DIR/test_codegen_options.py" "$COMPILER"
run_auxiliary_test "object_output" 20 python3 -B "$SCRIPT_DIR/test_object_output.py" "$COMPILER"
run_auxiliary_test "native_pointer_calls" 20 python3 -B "$SCRIPT_DIR/test_native_pointer_calls.py" "$COMPILER"
run_auxiliary_test "typed_callbacks" 120 python3 -B "$SCRIPT_DIR/test_typed_callbacks.py" "$PROJECT_DIR" "$COMPILER"
run_auxiliary_test "native_atomics" 30 python3 -B "$SCRIPT_DIR/test_native_atomics.py" "$COMPILER"
run_auxiliary_test "json_integer64" 30 python3 -B "$SCRIPT_DIR/test_json_integer64.py" "$COMPILER"
run_auxiliary_test "json_decimal_oracle" 60 node "$PROJECT_DIR/tests/web/json_numbers.mjs" "$COMPILER"
if [[ "$suite" == integration ]]; then
    run_auxiliary_test "loop_cleanup_targets" 60 node "$PROJECT_DIR/tests/web/compiler_loops.mjs" "$COMPILER" --shipped
    for fixture in sequence_values unicode_stream workspace_edit_text workspace_text_plan unicode_properties text_search vector_math vector_components; do
        # Three native compilations (30 seconds each), then a cold browser
        # compiler (60 seconds), plus execution and process startup.
        run_auxiliary_test "${fixture}_targets" 180 node "$PROJECT_DIR/tests/web/library_values.mjs" "$COMPILER" "--case=$fixture" --shipped
    done
    run_auxiliary_test "literal_search_targets" 60 node "$PROJECT_DIR/tests/web/text_search.mjs" "$COMPILER" --shipped
    run_auxiliary_test "vector_shaders" 20 python3 -B "$SCRIPT_DIR/test_vector_shaders.py" "$COMPILER"
fi
run_auxiliary_test "wide_integers_wasm" 60 node "$PROJECT_DIR/tests/web/wide_integers.mjs" "$COMPILER"
run_auxiliary_test "wide_integer_values" 60 python3 -B "$SCRIPT_DIR/test_wide_integers.py" "$COMPILER"
run_auxiliary_test "float_math_codegen" 20 python3 -B "$SCRIPT_DIR/test_float_math_codegen.py" "$COMPILER"
run_auxiliary_test "unary_arithmetic_types" 20 python3 -B "$SCRIPT_DIR/test_unary_arithmetic_types.py" "$COMPILER"
run_auxiliary_test "mersenne_twister64_native_abi" 30 python3 -B "$SCRIPT_DIR/test_mersenne_twister64.py" "$COMPILER"
run_auxiliary_test "normal_distribution_native_abi" 30 python3 -B "$SCRIPT_DIR/test_normal_distribution.py" "$COMPILER"

if [[ "$suite" == required ]]; then
    echo "Testing timeout_process_tree..."
    now_ms timeout_test_start_ms
    timeout_test_output=$(run_with_timeout 1 python3 -B "$SCRIPT_DIR/test_timeout_process_tree.py" 2>&1)
    timeout_test_exit=$?
    elapsed_ms_since "$timeout_test_start_ms" timeout_test_elapsed_ms
    if [[ $timeout_test_exit -eq 124 && $timeout_test_elapsed_ms -lt 10000 ]]; then
        append_test_result "PASS" "$GREEN" "timeout_process_tree" "" "$timeout_test_elapsed_ms"
        ((passed++))
    else
        append_test_result \
            "FAIL" "$RED" "timeout_process_tree" \
            "expected timeout exit 124 within 10000 ms, got exit $timeout_test_exit" "$timeout_test_elapsed_ms"
        [[ -n "$timeout_test_output" ]] && append_test_output "  $timeout_test_output"
        ((failed++)) || true
        failures+=("timeout_process_tree")
    fi
fi

if [[ "$suite" == integration ]]; then
    echo "Testing lsp_integration..."
    now_ms lsp_test_start_ms
    lsp_shell="$BASH"
    if [[ "$is_windows" == "true" ]] && command -v cygpath >/dev/null 2>&1; then
        lsp_shell=$(cygpath -w "$lsp_shell")
    fi
    lsp_test_output=$(run_with_timeout 30 "$lsp_shell" "$SCRIPT_DIR/test_lsp.sh" 2>&1)
    lsp_test_exit=$?
    elapsed_ms_since "$lsp_test_start_ms" lsp_test_elapsed_ms
    if [[ $lsp_test_exit -eq 0 ]]; then
        append_test_result "PASS" "$GREEN" "lsp_integration" "" "$lsp_test_elapsed_ms"
        ((passed++))
    else
        append_test_result "FAIL" "$RED" "lsp_integration" "exit $lsp_test_exit" "$lsp_test_elapsed_ms"
        [[ -n "$lsp_test_output" ]] && append_test_output "  $lsp_test_output"
        ((failed++)) || true
        failures+=("lsp_integration")
    fi
fi

if [[ "$suite" == required ]]; then
    collect_required_tests || { status=$?; printf '%s' "$test_output"; exit "$status"; }
fi

elapsed_ms_since "$total_start_ms" total_elapsed_ms

# Only show per-test details if there are failures
if [[ $failed -gt 0 ]]; then
    printf '%s' "$test_output"
fi

echo "Results: ${passed} passed, ${failed} failed, ${skipped} skipped (${total_elapsed_ms} ms total)"
if [[ "$suite" == required && $total_elapsed_ms -gt 120000 ]]; then
    printf '%s\n' "${RED}Required tests exceeded the 120-second budget.${NC}"
    exit 1
fi

if [[ ${#failures[@]} -gt 0 ]]; then
    # Separate known vs unexpected failures
    unexpected=()
    known=()
    for f in "${failures[@]}"; do
        if [[ " $KNOWN_FAILURES " == *" $f "* ]]; then
            known+=("$f")
        else
            unexpected+=("$f")
        fi
    done

    if [[ ${#known[@]} -gt 0 ]]; then
        printf '%s\n' "${YELLOW}Known failing tests: ${known[*]}${NC}"
    fi
    if [[ ${#unexpected[@]} -gt 0 ]]; then
        printf '%s\n' "${RED}Unexpected failures: ${unexpected[*]}${NC}"
        exit 1
    fi
fi
