"""Independent declaration projects overlap without reordering a project's edits."""
import threading
from unittest import mock

import test_data_declaration_cache as checks


def main():
    rendezvous = threading.Barrier(5)
    seen = []

    def verify(compiler, prefix, edits, options):
        assert compiler == 'compiler'
        rendezvous.wait(timeout=3)
        seen.append((prefix, edits, options))
        if prefix == 'failing':
            raise AssertionError('A failed edit must fail the complete check')

    cases = [(name, [('before', '1'), ('after', '2')], ())
             for name in ('first', 'second', 'third', 'fourth', 'fifth')]
    with mock.patch.object(checks, 'verify_edits', side_effect=verify):
        checks.verify_cases('compiler', cases)
        assert sorted(seen) == sorted(cases)
        seen.clear()
        cases[0] = ('failing', cases[0][1], ())
        try:
            checks.verify_cases('compiler', cases)
        except AssertionError as error:
            assert str(error) == 'A failed edit must fail the complete check'
        else:
            raise AssertionError('An independent project failure was lost')
        assert sorted(seen) == sorted(cases), 'Every independent project must finish on failure'


if __name__ == '__main__':
    main()
