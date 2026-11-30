"""Fixture execution preserves coverage, diagnostics and process contracts."""

from pathlib import Path
import tempfile
import unittest
from unittest import mock

import fixture_runner as runner


class FixtureRunnerTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='dynlex-fixture-runner-')
        self.addCleanup(self.temporary.cleanup)
        self.project = Path(self.temporary.name)
        self.fixtures = self.project / 'tests'
        self.fixtures.mkdir()
        self.outputs = self.project / 'outputs'
        self.compiled = []
        self.options = []
        self.current = {}
        self.compile_status = {}
        self.diagnostics = {}
        self.runtime_status = {}
        self.runtime_output = {}
        self.missing_output = set()
        self.patch = mock.patch.object(runner, 'run_command', side_effect=self.execute)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def fixture(self, name, **metadata):
        directory = self.fixtures / name
        directory.mkdir()
        (directory / 'main.dl').write_text('@intrinsic("discard", 0)\n')
        for filename, text in metadata.items():
            (directory / filename).write_text(text)
        return directory

    def execute(self, command, timeout, project, **options):
        self.assertEqual(project, self.project)
        self.options.append((command, timeout, options))
        if command[0] == 'compiler':
            fixture = Path(command[1]).parent
            name = fixture.name
            self.compiled.append(fixture)
            output = Path(command[command.index('-o') + 1])
            self.current[output] = name
            if name not in self.missing_output and not self.compile_status.get(name, 0):
                output.write_bytes(b'runnable')
                output.chmod(0o755)
            return self.compile_status.get(name, 0), self.diagnostics.get(name, b'')
        name = self.current[Path(command[0])]
        return self.runtime_status.get(name, 0), self.runtime_output.get(name, b'')

    def run_partition(self, shard=0, shards=1, suite='required'):
        return runner.run_partition(self.project, 'compiler', self.fixtures,
                                    self.outputs / str(shard), suite, shard, shards)

    def test_partitions_cover_each_fixture_once_and_isolate_outputs(self):
        for index in range(17):
            self.fixture(f'case-{index:02}')
        for partitions in (1, 4, 16):
            with self.subTest(partitions=partitions):
                self.compiled.clear()
                self.options.clear()
                results = [self.run_partition(shard, partitions) for shard in range(partitions)]
                self.assertEqual(sum(result.passed for result in results), 17)
                self.assertEqual(sum(result.failed for result in results), 0)
                self.assertEqual(sorted(self.compiled), sorted(self.fixtures.iterdir()))
                binaries = {Path(command[command.index('-o') + 1]).parent
                            for command, _, _ in self.options if command[0] == 'compiler'}
                self.assertEqual(len(binaries), partitions)

    def test_clean_build_policy_and_stack_limits_preserve_every_suite(self):
        fixture = self.fixture('stack', **{'stack_limit_kb.txt': '1024\n'})
        for windows in (False, True):
            for suite in ('required', 'integration'):
                with self.subTest(windows=windows, suite=suite), mock.patch.object(runner, 'IS_WINDOWS', windows):
                    self.options.clear()
                    result = self.run_partition(suite=suite)
                    self.assertEqual((result.passed, result.failed), (1, 0))
                    command, timeout, options = self.options[0]
                    self.assertEqual('--no-incremental' in command, suite == 'required')
                    self.assertEqual(timeout, (10 if suite == 'required' else 30) * (2 if windows else 1))
                    self.assertEqual(options['stack_limit_kb'], None if windows else 1024)
        (fixture / 'stack_limit_kb.txt').write_text('invalid')
        with mock.patch.object(runner, 'IS_WINDOWS', False):
            self.assertEqual(self.run_partition().failures, ['stack'])

    def test_runtime_metadata_is_forwarded_and_output_normalization_is_preserved(self):
        fixture = self.fixture('metadata', **{
            'arguments.txt': 'hello world\n\n', 'standard_input.bytes': 'ff*2\n',
            'working_directory.txt': 'tests\n', 'environment.txt': 'NAME=value\n',
            'expected.txt': 'hello\n\n',
        })
        self.runtime_output['metadata'] = b'hello\r\n'
        result = self.run_partition()
        self.assertEqual((result.passed, result.failed), (1, 0))
        _, timeout, options = self.options[1]
        self.assertEqual(timeout, 15 if runner.IS_WINDOWS else 5)
        for argument, filename in (('arguments_file', 'arguments.txt'),
                                   ('standard_input_bytes_file', 'standard_input.bytes'),
                                   ('working_directory_file', 'working_directory.txt'),
                                   ('environment_file', 'environment.txt')):
            self.assertEqual(options[argument], fixture / filename)
        self.runtime_output['metadata'] = b'hello \n'
        self.assertEqual(self.run_partition().failures, ['metadata'])

    def test_diagnostics_are_normalized_and_invalid_expectations_fail(self):
        fixture = self.fixture('diagnostic', **{
            'expected_diagnostics.txt': 'tests/diagnostic/main.dl:4-5: invalid\n',
        })
        self.compile_status['diagnostic'] = 1
        self.diagnostics['diagnostic'] = f'{fixture / "main.dl"}:2:4-5: invalid\n'.encode()
        self.assertEqual(self.run_partition().passed, 1)
        (fixture / 'expected_diagnostics.txt').write_text('main.dl:2:4-5: invalid\n')
        before = len(self.compiled)
        result = self.run_partition()
        self.assertEqual(result.failures, ['diagnostic'])
        self.assertEqual(len(self.compiled), before, 'invalid expectations must fail before compilation')
        self.assertIn('invalid expected diagnostics', result.output)

    def test_compiler_failure_cannot_pass_as_an_expected_diagnostic(self):
        self.fixture('crash', **{'expected_diagnostics.txt': ''})
        for status, label in ((124, 'compilation timed out'), (125, 'compiler terminated abnormally'),
                              (134, 'compiler crashed')):
            with self.subTest(status=status):
                self.compile_status['crash'] = status
                result = self.run_partition()
                self.assertEqual(result.failures, ['crash'])
                self.assertIn(label, result.output)

    def test_runnable_output_and_runtime_failures_are_checked(self):
        fixture = self.fixture('runtime')
        self.missing_output.add('runtime')
        self.assertIn('without runnable output', self.run_partition().output)
        self.missing_output.clear()
        self.runtime_status['runtime'] = 7
        self.assertEqual(self.run_partition().failed, 1)
        (fixture / 'expected_runtime_failure.txt').write_text('exit:7\n')
        self.assertEqual(self.run_partition().passed, 1)
        (fixture / 'expected_runtime_failure.txt').write_text('abort\n')
        self.runtime_status['runtime'] = 134
        self.assertEqual(self.run_partition().passed, 1)
        (fixture / 'expected_runtime_failure.txt').write_text('exit:256\n')
        self.assertIn('invalid exit status', self.run_partition().output)
        (fixture / 'expected_runtime_failure.txt').unlink()
        self.runtime_status['runtime'] = 124
        self.runtime_output['runtime'] = b'last completed operation\n'
        timed_out = self.run_partition().output
        self.assertIn('execution timed out', timed_out)
        self.assertIn('last completed operation', timed_out)

    def test_result_transport_keeps_every_failure_and_output(self):
        self.fixture('failure', **{'expected.txt': 'wanted\n'})
        self.runtime_output['failure'] = b'wrong\0output'
        result = self.run_partition()
        path = self.project / 'results'
        result.write(path)
        fields = path.read_bytes().split(b'\0')
        self.assertEqual(fields[:3], [b'0', b'1', b'0'])
        self.assertIn(b'output mismatch', fields[3])
        self.assertIn(b'wrong\\0output', fields[3])
        self.assertEqual(fields[4:], [b'failure', b''])


if __name__ == '__main__':
    unittest.main()
