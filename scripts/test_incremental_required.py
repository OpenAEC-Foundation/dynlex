"""Required incremental checks and the default native output contract."""
import os
import subprocess
from concurrent.futures import ThreadPoolExecutor
from functools import partial

from test_incremental_global_producers import check_managed_global_storage
from test_incremental_program_cache import check_native_cache_lifecycle


def check_required_builds(root, compiler, main, source, cache, output, build):
    managed_root = root / 'managed-global'
    managed_root.mkdir()
    managed_build = partial(build, target=managed_root / output.name, cache_root=managed_root / 'cache')
    # Each project preserves its edit order; independent linker work overlaps.
    with ThreadPoolExecutor(max_workers=1) as worker:
        managed = worker.submit(check_managed_global_storage, managed_root, managed_build)
        check_native_cache_lifecycle(main, source, cache, output, build)
        default_output = main.with_suffix('.exe' if os.name == 'nt' else '')
        default_build = subprocess.run(
            [str(compiler), str(main), '-O0', '--no-incremental'],
            cwd=root, capture_output=True, text=True, timeout=120,
        )
        assert default_build.returncode == 0 and default_output.is_file(), default_build
        managed.result()
