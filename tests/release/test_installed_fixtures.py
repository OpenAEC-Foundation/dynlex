"""Installed graphics smoke programs use the selected software driver and private X11."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))
import test_release_fixtures as runner


@unittest.skipUnless(sys.platform.startswith('linux'), 'Private X11 smoke execution is Linux-specific')
class InstalledFixtures(unittest.TestCase):
    def test_every_fixture_runs_in_private_x11_and_failures_propagate(self):
        with tempfile.TemporaryDirectory(prefix='dynlex installed fixtures ') as directory:
            root = Path(directory)
            log = root / 'runs.jsonl'
            compiler = root / 'compiler'
            compiler.write_text(f'''#!{sys.executable}
import os,pathlib,sys
output=pathlib.Path(sys.argv[sys.argv.index('-o')+1])
fixture=pathlib.Path(sys.argv[1]).name
output.write_text({('#!' + sys.executable + chr(10))!r}+''' + '''f"""
import json,os
with open(os.environ['RUN_LOG'],'a') as log:
    print(json.dumps(dict(fixture={fixture!r},display=os.environ.get('DISPLAY'),session=os.environ.get('XDG_SESSION_TYPE'),wayland=os.environ.get('WAYLAND_DISPLAY'),socket=os.environ.get('WAYLAND_SOCKET'),driver=os.environ.get('VK_DRIVER_FILES'),old_driver=os.environ.get('VK_ICD_FILENAMES'))),file=log)
raise SystemExit(19 if os.environ.get('FAIL_FIXTURE')=={fixture!r} else 0)
""")
output.chmod(0o755)
''')
            compiler.chmod(0o755)
            xvfb = root / 'xvfb-run'
            xvfb.write_text('#!/bin/sh\nshift 2\nDISPLAY=:private exec "$@"\n')
            xvfb.chmod(0o755)
            environment = dict(os.environ, RUN_LOG=str(log), WAYLAND_DISPLAY='user-display',
                               WAYLAND_SOCKET='4', XDG_SESSION_TYPE='wayland')
            fixtures = sorted(path.name for path in (ROOT / 'tests/release').glob('*_smoke.dl'))
            with mock.patch.dict(os.environ, environment), \
                 mock.patch.object(runner, 'find_vulkan_icd', return_value=root / 'software.json'), \
                 mock.patch.object(runner.shutil, 'which', return_value=str(xvfb)):
                runner.check_fixtures(ROOT, compiler, execute=True)
                rows = [json.loads(line) for line in log.read_text().splitlines()]
                self.assertEqual(sorted(row['fixture'] for row in rows), fixtures)
                for row in rows:
                    self.assertEqual(row['display'], ':private')
                    self.assertEqual(row['session'], 'x11')
                    self.assertIsNone(row['wayland'])
                    self.assertIsNone(row['socket'])
                    self.assertEqual(row['driver'], str(root / 'software.json'))
                    self.assertEqual(row['old_driver'], row['driver'])
                os.environ['FAIL_FIXTURE'] = fixtures[0]
                with self.assertRaises(subprocess.CalledProcessError):
                    runner.check_fixtures(ROOT, compiler, execute=True)


if __name__ == '__main__':
    unittest.main()
