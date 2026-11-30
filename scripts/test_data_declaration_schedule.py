"""Independent declaration projects overlap without reordering a project's edits."""
import threading
from unittest import mock

import test_data_declaration_cache as checks


def main():
    rendezvous = threading.Barrier(2)
    seen = []

    def verify(compiler, prefix, edits, options):
        assert compiler == 'compiler'
        rendezvous.wait(timeout=3)
        seen.append((prefix, edits, options))
        if prefix == 'failing':
            raise AssertionError('A failed edit must fail the complete check')

    cases = [('first', [('before', '1'), ('after', '2')], ()),
             ('second', [('start', '3'), ('end', '4')], ('-O0',))]
    with mock.patch.object(checks, 'verify_edits', side_effect=verify):
        checks.verify_cases('compiler', cases)
        assert sorted(seen) == sorted(cases)
        cases[0] = ('failing', cases[0][1], ())
        try:
            checks.verify_cases('compiler', cases)
        except AssertionError as error:
            assert str(error) == 'A failed edit must fail the complete check'
        else:
            raise AssertionError('An independent project failure was lost')


if __name__ == '__main__':
    main()
