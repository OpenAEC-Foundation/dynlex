#!/usr/bin/env python3
"""Independent suite groups overlap and retain every result and worker failure."""

import os
from pathlib import Path
import subprocess
import sys
import tempfile


def run_suite_script(shell, root, name, source, *arguments):
    script = root / f"{name}.sh"
    script.write_text(source, encoding="utf-8", newline="\n")
    return subprocess.run([shell, script.as_posix(), root.as_posix(), *arguments],
                          capture_output=True, text=True, timeout=10)



def main():
    source = Path(__file__).with_name("test.sh").read_text()
    helpers = Path(__file__).with_name("test_suite_groups.sh").read_text()
    shell = os.environ.get("DYNLEX_TEST_BASH", "bash")
    with tempfile.TemporaryDirectory(prefix="dynlex-suite-groups-") as directory:
        root = Path(directory)
        (root / "required-plan.py").write_text('''import sys,time
from pathlib import Path
root=Path(sys.argv[1]); name=sys.argv[2]
if name == 'build_arguments':
    if not (root/'data_declaration_cache-started').exists():
        raise SystemExit('build argument checks did not follow the toolchain cases')
    (root/'build-arguments-started').touch()
    raise SystemExit(0)
if name == 'llvm_toolchain':
    (root/'llvm-started').touch()
    deadline=time.monotonic()+3
    while not (root/'data_declaration_cache-started').exists():
        if time.monotonic()>deadline: raise SystemExit('toolchain checks did not overlap cache work')
        time.sleep(0.01)
    raise SystemExit(0)
if name == 'incremental_compilation':
    deadline=time.monotonic()+3
    while not (root/'llvm-started').exists():
        if time.monotonic()>deadline: raise SystemExit('toolchain checks stayed on the serial tail')
        time.sleep(0.01)
    time.sleep(0.2)
    (root/'incremental-finished').touch()
    raise SystemExit(0)
if not (root/'incremental-finished').exists():
    raise SystemExit('parallel work started before the short incremental check finished')
if name not in ('data_declaration_cache','elf_binary_guard'):
    if not (root/'data-finished').exists():
        raise SystemExit('fixture fanout started before the short cache-edit check finished')
    raise SystemExit(0)
(root/(name+'-started')).touch()
other='elf_binary_guard' if name=='data_declaration_cache' else 'data_declaration_cache'
deadline=time.monotonic()+5
while not (root/(other+'-started')).exists():
    if time.monotonic()>deadline: raise SystemExit('cache-edit checks did not overlap ordinary auxiliary work')
    time.sleep(0.01)
if name == 'data_declaration_cache':
    time.sleep(0.2)
    (root/'data-finished').touch()
''')
        rendezvous = root / "rendezvous.py"
        rendezvous.write_text('''import sys,time
from pathlib import Path
root=Path(sys.argv[1])
mode=sys.argv[2]
if mode != "auxiliary": (root/(mode+"-started")).touch()
deadline=time.monotonic()+5
waiting=[root/"released"] if mode != "auxiliary" else [root/"fixture-started",root/"incremental-started"]
while not all(path.exists() for path in waiting):
    if time.monotonic()>deadline: raise SystemExit("suite groups did not overlap")
    time.sleep(0.01)
if mode == "auxiliary": (root/"released").touch()
''')
        setup = '''
set -uo pipefail
TEST_OUTPUT_DIR=$1
PYTHON=$2
passed=11; failed=7; skipped=9; test_output="parent"; failures=(parent)
'''
        # Short cache checks finish before fixture fanout. Cache edits still
        # rendezvous with the independent binary-guard check during that phase.
        start = source.index('if [[ "$suite" == required ]]; then\n    start_test_group incremental ')
        plan = source[start:source.index('for group in base dependencies native; do', start)]
        toolchain_checks = ('run_toolchain_checks() {\n' + source.split('run_toolchain_checks() {\n', 1)[1]
                            .split('\n}\n', 1)[0] + '\n}\n')
        scheduled = '''
suite=required; SCRIPT_DIR=$TEST_OUTPUT_DIR; PROJECT_DIR=$TEST_OUTPUT_DIR; COMPILER=unused
run_auxiliary_test() {
    "$PYTHON" "$TEST_OUTPUT_DIR/required-plan.py" "$TEST_OUTPUT_DIR" "$1" || return
    passed=$((passed+1))
}
run_fixture_tests() {
    "$PYTHON" "$TEST_OUTPUT_DIR/required-plan.py" "$TEST_OUTPUT_DIR" fixture
}
passed=0; failed=0; skipped=0; test_output=""; failures=()
'''
        joined = '''
run_auxiliary_test ordinary || exit
collect_required_tests || exit
[[ -f "$TEST_OUTPUT_DIR/build-arguments-started" ]] || exit 1
printf '%s/%s/%s\n' "$passed" "$failed" "$skipped"
'''
        result = run_suite_script(shell, root, "required-worker-plan",
                                  setup + helpers + scheduled + toolchain_checks + plan + joined, sys.executable)
        assert result.returncode == 0, result.stderr
        assert result.stdout == "6/0/0\n", result.stdout
        check = '''
run_fixture_tests() {
    "$PYTHON" "$TEST_OUTPUT_DIR/rendezvous.py" "$TEST_OUTPUT_DIR" fixture || return
    passed=$((passed+2)); failed=$((failed+1)); skipped=$((skipped+1))
    test_output=$'fixture output\\nsecond line\\n'
    failures=("fixture with whitespace")
}
run_incremental_tests() {
    "$PYTHON" "$TEST_OUTPUT_DIR/rendezvous.py" "$TEST_OUTPUT_DIR" incremental || return
    passed=$((passed+3)); skipped=$((skipped+2))
    test_output=$'incremental output\n'
}
start_test_group fixture run_fixture_tests
fixture_worker=$test_group_worker
start_test_group incremental run_incremental_tests
incremental_worker=$test_group_worker
"$PYTHON" "$TEST_OUTPUT_DIR/rendezvous.py" "$TEST_OUTPUT_DIR" auxiliary || exit
passed=1; failed=1; skipped=0
test_output=$'auxiliary output\\n'; failures=(auxiliary)
collect_test_group incremental "$incremental_worker" || exit
collect_test_group fixture "$fixture_worker" || exit
printf '%s/%s/%s\\n%s' "$passed" "$failed" "$skipped" "$test_output"
printf 'failure:%s\\n' "${failures[@]}"
'''
        result = run_suite_script(shell, root, "suite-groups", setup + helpers + check, sys.executable)
        assert result.returncode == 0, result.stderr
        assert result.stdout == ("6/2/3\nfixture output\nsecond line\nincremental output\nauxiliary output\n"
                                 "failure:fixture with whitespace\nfailure:auxiliary\n"), result.stdout
        failure = '''
crash() { return 17; }
start_test_group crashing crash
collect_test_group crashing "$test_group_worker"
'''
        result = run_suite_script(shell, root, "crashed-worker", setup + helpers + failure, sys.executable)
        assert result.returncode == 17, "a crashed suite worker's status was lost"

        # Two named workers must rendezvous before the parent joins either one.
        # Each contributes its own counters, output and whitespace-bearing errors.
        (root / "workers.py").write_text('''import sys,time
from pathlib import Path
root=Path(sys.argv[1]); name=sys.argv[2]
(root/('worker-'+name)).touch()
deadline=time.monotonic()+5
while not all((root/('worker-'+other)).exists() for other in ('one','two')):
    if time.monotonic()>deadline: raise SystemExit('independent workers did not overlap')
    time.sleep(0.01)
''')
        concurrent = '''
checks() {
    "$PYTHON" "$TEST_OUTPUT_DIR/workers.py" "$TEST_OUTPUT_DIR" "$1" || return
    passed=$2; failed=1; skipped=1
    test_output="$1 output"$'\n'
    failures=("$1 failure with whitespace")
}
passed=9; failed=9; skipped=9
start_test_group one checks one 2
one_worker=$test_group_worker
start_test_group two checks two 3
two_worker=$test_group_worker
passed=1; failed=0; skipped=0; test_output=""; failures=()
collect_test_group one "$one_worker" || exit
collect_test_group two "$two_worker" || exit
printf '%s/%s/%s\n%s' "$passed" "$failed" "$skipped" "$test_output"
printf 'failure:%s\n' "${failures[@]}"
'''
        result = run_suite_script(shell, root, "independent-suite-groups", setup + helpers + concurrent, sys.executable)
        assert result.returncode == 0, result.stderr
        assert result.stdout == ("6/2/2\ntwo output\none output\n"
                                 "failure:two failure with whitespace\n"
                                 "failure:one failure with whitespace\n"), result.stdout

        auxiliary = ("run_auxiliary_test() {\n" + source.split("run_auxiliary_test() {\n", 1)[1]
                     .split("\n}\n", 1)[0] + "\n}\n")
        statuses = '''
suite=required; execution_timeout_scale=1; GREEN=""; RED=""
now_ms() { printf -v "$1" 0; }
elapsed_ms_since() { printf -v "$2" 0; }
run_with_timeout() { shift; "$@"; }
append_test_result() { :; }
append_test_output() { :; }
passed=0; failed=0; skipped=0; test_output=""; failures=()
start_test_group passing run_auxiliary_test incremental_compilation 10 true
passing_worker=$test_group_worker
collect_test_group passing "$passing_worker" || exit
failing_check() { printf 'first failure detail\\nsecond failure detail\\n' >&2; return 1; }
start_test_group failing run_auxiliary_test incremental_compilation 10 failing_check
failing_worker=$test_group_worker
collect_test_group failing "$failing_worker" || exit
printf '%s/%s/%s\n' "$passed" "$failed" "$skipped"
printf 'failure:%s\n' "${failures[@]}"
'''
        result = run_suite_script(shell, root, "auxiliary-statuses", setup + helpers + auxiliary + statuses,
                                  sys.executable)
        assert result.returncode == 0, result.stderr
        assert result.stdout == ("Testing incremental_compilation...\n" * 2
                                 + "1/1/0\nfailure:incremental_compilation\n"), result.stdout
        assert "(exit 1).\nfirst failure detail\nsecond failure detail\n" in result.stderr, result.stderr

        joins = '''
crashed() { return 17; }
completed() { passed=2; test_output="completed output"; }
passed=0; failed=0; skipped=0; test_output=""; failures=()
fixture_workers=()
start_test_group fixture_0 crashed
fixture_workers+=("$test_group_worker")
for partition in 1 2 3; do
    start_test_group "fixture_$partition" completed
    fixture_workers+=("$test_group_worker")
done
start_test_group incremental completed
incremental_worker=$test_group_worker
start_test_group toolchain completed
toolchain_worker=$test_group_worker
start_test_group data_declarations completed
data_declarations_worker=$test_group_worker
status=0
collect_required_tests || status=$?
printf '%s/%s/%s\n' "$status" "$passed" "$test_output"
'''
        result = run_suite_script(shell, root, "joined-suite-workers", setup + helpers + joins, sys.executable)
        assert result.returncode == 0, result.stderr
        expected_join = "17/12/" + "completed output" * 6 + "\n"
        assert result.stdout == expected_join, result.stdout
        joins = joins.replace('start_test_group fixture_0 crashed', 'start_test_group fixture_0 completed') \
                     .replace('start_test_group data_declarations completed', 'start_test_group data_declarations crashed')
        result = run_suite_script(shell, root, "failed-cache-edit-worker", setup + helpers + joins, sys.executable)
        assert result.returncode == 0, result.stderr
        assert result.stdout == expected_join, result.stdout

        joins = joins.replace('start_test_group data_declarations crashed', 'start_test_group data_declarations completed') \
                     .replace('start_test_group toolchain completed', 'start_test_group toolchain crashed')
        result = run_suite_script(shell, root, "failed-toolchain-worker", setup + helpers + joins, sys.executable)
        assert result.returncode == 0, result.stderr
        assert result.stdout == expected_join, result.stdout


if __name__ == "__main__":
    main()
