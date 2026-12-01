"""Keep native storage-origin indexing linear while preserving executable results."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

project = Path(sys.argv[1]).resolve()
compiler = Path(sys.argv[2]).resolve()
prefix = '''function return value:
    replacement:
        @intrinsic("return", value)
function set variable to value:
    replacement:
        @intrinsic("store", variable, value)
function ignore value:
    replacement:
        @intrinsic("discard", value)
integer means: @intrinsic("type", "int", 32)
left + right means: @intrinsic("add", left, right)
'''
with tempfile.TemporaryDirectory(prefix='dynlex-storage-index-') as temporary:
    root = Path(temporary)
    for count in [16, 64]:
        source = prefix
        for index in range(count):
            source += (f'\nfunction evolve{index} value:\n    execute:\n'
                       f'        set result to value + {index}\n        return result\n')
        source += '\nset seed to @intrinsic("call", "libc", "getchar", integer)\nset total to 0\n'
        for index in range(count):
            source += f'set total to total + (evolve{index} seed)\n'
        source += 'ignore @intrinsic("variadic call", "libc", "printf", integer, 1, "%d", total)\n'
        directory = root / str(count)
        directory.mkdir()
        entry = directory / 'main.dl'
        entry.write_text(source)
        binary = directory / ('main.exe' if os.name == 'nt' else 'main.out')
        result = subprocess.run([str(compiler), str(entry), '--cache-dir', str(directory / 'cache'),
                                 '--incremental-stats', '-o', str(binary)],
                                cwd=project, capture_output=True, text=True, timeout=30)
        assert result.returncode == 0, result.stderr
        statistics = json.loads(next(line[13:] for line in result.stderr.splitlines()
                                     if line.startswith('incremental: ')))
        visits = statistics['inference_storage_origins_indexed']
        assert visits <= 16 * count + 32, f'{count} functions scanned {visits} storage origins'
        actual = subprocess.run([str(binary)], input='A', capture_output=True, text=True, check=True, timeout=5)
        assert actual.stdout == str(count * ord('A') + count * (count - 1) // 2), actual.stdout
        print(f'PASS {count} runtime functions: {visits} storage-origin updates')
tool = project / 'build' / ('dynlex_storage_scope_index_test.exe' if os.name == 'nt'
                            else 'dynlex_storage_scope_index_test')
subprocess.run([str(tool)], check=True)
