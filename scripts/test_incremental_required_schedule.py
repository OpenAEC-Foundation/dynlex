"""Independent required sequences overlap with isolated native products."""
import os
from pathlib import Path
import subprocess
import tempfile
import threading
from unittest import mock

import test_incremental_required as checks


def verify(fail_managed):
    with tempfile.TemporaryDirectory(prefix='dynlex-incremental-schedule-') as temporary:
        root = Path(temporary)
        main, cache, output = root / 'main.dl', root / 'cache', root / 'program'
        main.write_text('original source')
        rendezvous = threading.Barrier(2)
        completed = []
        calls = []

        def build(incremental=True, *, entry=main, target=output, cache_root=cache):
            if entry == main:
                assert target == output and cache_root == cache
            else:
                assert entry.parent != root and entry.is_relative_to(root)
                assert target.parent == entry.parent and cache_root.parent == entry.parent
                assert target != output and cache_root != cache
            calls.append((entry, incremental))

        def lifecycle(actual_main, source, actual_cache, actual_output, actual_build):
            assert (actual_main, source, actual_cache, actual_output) == (main, 'original source', cache, output)
            rendezvous.wait(timeout=3)
            actual_build()
            completed.append('lifecycle')

        def managed(directory, actual_build):
            rendezvous.wait(timeout=3)
            entry = directory / 'managed.dl'
            actual_build(entry=entry)
            actual_build(False, entry=entry)
            completed.append('managed')
            if fail_managed:
                raise AssertionError('managed check failed')

        def default_build(arguments, **options):
            assert arguments == ['compiler', str(main), '-O0', '--no-incremental']
            assert options['cwd'] == root
            main.with_suffix('.exe' if os.name == 'nt' else '').touch()
            return subprocess.CompletedProcess(arguments, 0)

        with mock.patch.object(checks, 'check_native_cache_lifecycle', side_effect=lifecycle), \
                mock.patch.object(checks, 'check_managed_global_storage', side_effect=managed), \
                mock.patch.object(checks.subprocess, 'run', side_effect=default_build):
            try:
                checks.check_required_builds(root, 'compiler', main, 'original source', cache, output, build)
            except AssertionError as error:
                assert fail_managed and str(error) == 'managed check failed', error
            else:
                assert not fail_managed, 'The independent sequence failure was lost'
        assert sorted(completed) == ['lifecycle', 'managed']
        assert len(calls) == 3


if __name__ == '__main__':
    verify(False)
    verify(True)
