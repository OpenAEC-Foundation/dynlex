"""Reusable watchdog execution retains byte metadata and per-command cleanup."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from test_process_runner import run_command


class ProcessRunnerContracts(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='dynlex-process-runner-')
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()

    def metadata(self, name, value):
        path = self.root / name
        path.write_bytes(value)
        return path

    def test_argument_bytes_environment_and_working_directory_are_preserved(self):
        (self.root / 'working').mkdir()
        script = ('import json,os,sys; print(json.dumps(dict(arguments=sys.argv[1:],'
                  'stdin=list(sys.stdin.buffer.read()),cwd=os.getcwd(),value=os.environ["RUNNER_VALUE"])))')
        status, output = run_command(
            [sys.executable, '-c', script], 5, self.root,
            arguments_file=self.metadata('arguments', 'one two\n\né\r\n'.encode()),
            standard_input_bytes_file=self.metadata('bytes', b'00 ff*2 0a'),
            working_directory_file=self.metadata('cwd', b'working\r\n'),
            environment_file=self.metadata('env', b'RUNNER_VALUE=some value\n'))
        self.assertEqual(status, 0, output)
        self.assertEqual(json.loads(output), dict(arguments=['one two', '', 'é'], stdin=[0, 255, 255, 10],
                                                 cwd=str(self.root / 'working'), value='some value'))

    def test_invalid_external_metadata_fails_without_starting_a_child(self):
        marker = self.root / 'started'
        command = [sys.executable, '-c', 'from pathlib import Path; import sys; Path(sys.argv[1]).touch()', str(marker)]
        cases = [
            ({'arguments_file': self.metadata('arguments-with-nul.bin', b'bad\0value')}, 'NUL byte'),
            ({'arguments_file': self.metadata('utf8', b'\xff')}, 'Invalid UTF-8'),
            ({'standard_input_file': self.metadata('stdin', b''),
              'standard_input_bytes_file': self.metadata('also-stdin', b'00')}, 'Only one'),
            ({'standard_input_bytes_file': self.metadata('zero-count', b'00*0')}, 'Invalid standard-input byte count'),
            ({'standard_input_bytes_file': self.metadata('bad-token', b'gg')}, 'Invalid standard-input byte token'),
            ({'working_directory_file': self.metadata('missing-cwd', b'not-present')}, 'does not exist'),
            ({'environment_file': self.metadata('duplicate-env', b'VALUE=one\nVALUE=two')}, 'Duplicate environment'),
        ]
        for options, expected in cases:
            with self.subTest(expected=expected):
                status, output = run_command(command, 5, self.root, **options)
                self.assertEqual(status, 125)
                self.assertIn(expected, output.decode())
                self.assertFalse(marker.exists())

    def test_reused_runner_cleans_each_isolated_temporary_root(self):
        marker = self.root / 'temporary'
        script = ('import sys,tempfile; from pathlib import Path; '
                  'root=Path(tempfile.mkdtemp()); (root/"artifact").touch(); '
                  'Path(sys.argv[1]).write_text(str(root)); raise SystemExit(int(sys.argv[2]))')
        for expected_status in (0, 7):
            status, output = run_command([sys.executable, '-c', script, str(marker), str(expected_status)],
                                         5, self.root, isolate_temporaries=True)
            self.assertEqual((status, output), (expected_status, b''))
            self.assertFalse(Path(marker.read_text()).exists())

    def test_capture_order_and_timeouts_survive_repeated_commands(self):
        script = 'import os,time; os.write(1,b"out\\n"); os.write(2,b"error\\n")'
        for timeout in (False, True):
            status, output = run_command([sys.executable, '-c', script + ('; time.sleep(60)' if timeout else '')],
                                         0.2 if timeout else 5, self.root)
            self.assertEqual(status, 124 if timeout else 0)
            self.assertEqual(output, b'out\nerror\n')

    def test_default_input_is_eof_even_when_the_driver_input_is_open(self):
        child = ("import os,sys; data=sys.stdin.buffer.read(); "
                 "os.write(1,f'{len(data)} {sys.stdin.isatty()}'.encode()+bytes([10]))")
        script = ('import json,sys; from pathlib import Path; '
                  'from test_process_runner import run_command; '
                  f'status,output=run_command([sys.executable,"-c",{child!r}],2,Path(sys.argv[1])); '
                  'print(json.dumps([status,output.decode()]))')
        with subprocess.Popen([sys.executable, '-c', script, str(self.root)],
                              cwd=Path(__file__).parent, stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as process:
            process.wait(timeout=5)
            output, errors = process.stdout.read(), process.stderr.read()
            self.assertEqual((process.returncode, errors), (0, ''))
            self.assertEqual(json.loads(output), [0, '0 False\n'])

    @unittest.skipIf(os.name == 'nt', 'POSIX stack limits')
    def test_stack_limit_is_applied_to_the_child_only(self):
        import resource
        original = resource.getrlimit(resource.RLIMIT_STACK)
        status, output = run_command([sys.executable, '-c',
                                      'import resource; print(resource.getrlimit(resource.RLIMIT_STACK))'],
                                     5, self.root, stack_limit_kb=1024)
        self.assertEqual((status, output.strip()), (0, b'(1048576, 1048576)'))
        self.assertEqual(resource.getrlimit(resource.RLIMIT_STACK), original)


if __name__ == '__main__':
    unittest.main()
