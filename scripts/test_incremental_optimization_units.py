"""LLVM optimization rechecks changed units and their imported callees."""

from concurrent.futures import ThreadPoolExecutor
import json
import subprocess


def check_parallel_optimization_publication(root, compiler):
    root.mkdir()
    source = root / "main.dl"
    expected = ''.join(f'part{index}\n' for index in range(24))
    source.write_text(
        'integer means: @intrinsic("type", "int")\n' +
        ''.join(f'to part{index}: @intrinsic("discard", @intrinsic("call", "libc", "puts", '
                f'integer, "part{index}"))\n' for index in range(24)) +
        ''.join(f'part{index}\n' for index in range(24)))

    def compile_program(index):
        output = root / f'program-{index}.out'
        result = subprocess.run(
            [str(compiler), str(source), '-O2', '--cache-dir', str(root / 'cache'),
             '--incremental-stats', '-o', str(output)], capture_output=True, text=True, timeout=120)
        assert result.returncode == 0, (result.stdout, result.stderr)
        lines = result.stderr.splitlines()
        assert len(lines) == 1 and lines[0].startswith('incremental: '), result.stderr
        stats = json.loads(lines[0].removeprefix('incremental: '))
        result = subprocess.run([str(output)], capture_output=True, text=True, timeout=10)
        assert (result.returncode, result.stdout, result.stderr) == (0, expected, ''), result
        return stats

    # Separate outputs share content-addressed optimization entries. Concurrent
    # publishers must retain every unit and leave complete reusable products.
    with ThreadPoolExecutor(max_workers=2) as workers:
        results = list(workers.map(compile_program, range(2)))
    for stats in results:
        assert stats['optimization_units_built'] + stats['optimization_units_reused'] >= 24, stats
    warm = compile_program(0)
    assert warm['frontend_reused'] and warm['optimization_units_built'] == 0, warm


def check_optimization_units(root, build, compiler):
    check_parallel_optimization_publication(root / "parallel-optimization", compiler)
    main = root / "optimization_units.dl"
    source = ('integer means: @intrinsic("type", "int")\n' +
              ''.join(f'to part{index}: @intrinsic("discard", @intrinsic("call", "libc", "puts", '
                      f'integer, "part{index}"))\n' for index in range(6)) +
              ''.join(f'part{index}\n' for index in range(6)))
    flags = ("-O2",)
    directory = root / "cache" / "native-v1"
    record_pattern = "optimization-" + "?" * 64 + ".entry"
    previous_records = set(directory.glob(record_pattern))
    main.write_text(source)
    cold = build(entry=main, flags=flags)
    assert cold[0]["optimization_units_built"] >= 6
    assert cold[0]["native_functions"] < 6, \
        "fully inlined internal functions survived optimization"
    main.write_text(source.replace('"part2"', '"edited"'))
    edited = build(entry=main, flags=flags)
    assert edited[0]["optimization_units_reused"] >= 4, edited[0]
    assert edited[0]["optimization_input_units_reused"] >= 4, edited[0]
    assert edited[0]["optimization_units_built"] < cold[0]["optimization_units_built"], edited[0]
    assert edited[1:] == build(False, entry=main, flags=flags)[1:]
    assert edited[2].splitlines() == [b"part0", b"part1", b"edited", b"part3", b"part4", b"part5"]
    main.write_text(source.replace('"part2"', '"edited again"'))
    repeated = build(entry=main, flags=flags)
    assert repeated[0]["optimization_units_reused"] >= 4, repeated[0]
    assert repeated[1:] == build(False, entry=main, flags=flags)[1:]

    paths = set(directory.glob(record_pattern)) - previous_records
    assert paths, "the program did not write optimization records"
    originals = {path: path.read_bytes() for path in paths}
    try:
        for path, content in originals.items():
            path.write_bytes(content[:-1] + bytes([content[-1] ^ 1]))
        assert build(entry=main, flags=flags)[0]["frontend_reused"], "unchanged build loaded optimization payloads"
        main.write_text(source.replace('"part2"', '"third"'))
        assert "corrupt cache entry" in build(entry=main, flags=flags, success=False)[1]
    finally:
        for path, content in originals.items():
            path.write_bytes(content)
    assert build(entry=main, flags=flags)[1:] == build(False, entry=main, flags=flags)[1:]

    # Raw loads/stores exceed ThinLTO's import budget; local simplification makes
    # this body small enough to inline before the final liveness check.
    main = root / "optimization_prelink.dl"
    source = ('integer means: @intrinsic("type", "int")\n'
              'to report value:\n'
              '    @intrinsic("store", local, value)\n' +
              '    @intrinsic("store", local, @intrinsic("add", local, 0))\n' * 32 +
              '    @intrinsic("discard", @intrinsic("variadic call", "libc", "printf", integer, 1, "%d", local))\n'
              'report @intrinsic("call", "libc", "rand", integer)\n')
    main.write_text(source)
    simplified = build(entry=main, flags=flags)
    assert simplified[0]["native_functions"] == 1, \
        "raw input size prevented importing a locally trivial function"
    assert simplified[1:] == build(False, entry=main, flags=flags)[1:]
