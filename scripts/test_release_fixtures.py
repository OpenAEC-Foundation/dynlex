#!/usr/bin/env python3
"""Compile installer smoke programs and run them with private software graphics."""

import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from find_vulkan_icd import find_vulkan_icd, isolated_x11_environment, vulkan_driver_environment


def check_fixtures(project, compiler, execute=False):
    fixtures = sorted((project / 'tests/release').glob('*_smoke.dl'))
    assert fixtures, 'The installer smoke programs are missing'
    environment = None
    if execute:
        assert sys.platform.startswith('linux'), 'Native smoke execution requires private X11 on Linux'
        xvfb = shutil.which('xvfb-run')
        assert xvfb, 'The installed compiler smoke tests require xvfb-run'
        environment = isolated_x11_environment(vulkan_driver_environment(find_vulkan_icd()))
    with tempfile.TemporaryDirectory(prefix='dynlex-release-fixtures-') as directory:
        for source in fixtures:
            output = Path(directory) / (source.stem + ('.out' if execute else '.ll'))
            arguments = [] if execute else ['--emit-llvm']
            subprocess.run([str(compiler), str(source), '--no-incremental', *arguments, '-o', str(output)],
                           cwd=project, check=True, timeout=30)
            if execute:
                result = subprocess.run([xvfb, '--auto-servernum', '--server-args=-screen 0 128x64x24', str(output)],
                                        cwd=project, env=environment, capture_output=True, text=True,
                                        timeout=30)
                if result.returncode:
                    sys.stdout.write(result.stdout)
                    sys.stderr.write(result.stderr)
                    result.check_returncode()
                assert not result.stderr, (source.name, result.stderr)
            print(f'PASS release fixture {source.name}', flush=True)


def main():
    project = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('compiler', nargs='?', type=Path,
                        default=project / 'build' / ('dynlex.exe' if os.name == 'nt' else 'dynlex'))
    parser.add_argument('--run', action='store_true', help='Run native fixtures with private X11 and software Vulkan')
    options = parser.parse_args()
    check_fixtures(project, options.compiler.resolve(), options.run)


if __name__ == '__main__':
    main()
