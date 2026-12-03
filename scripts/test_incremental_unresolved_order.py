"""Reactivated bodies report unresolved references in source order."""

import re


def check_unresolved_diagnostic_order(root, build):
    main = root / "unresolved_diagnostic_order.dl"
    source = ('to report {text}: @intrinsic("discard", text)\n'
              'to spare: report "spare"\n'
              'to idle: report "idle"\n'
              'spare\n')
    changed = source.replace('to report', 'to renamed').replace('report "idle"', 'report "changed"')
    for mode, expected_lines in (("all", [2, 3, 4]), ("needed", [2])):
        args = {"entry": main, "flags": [f"--check={mode}"]}
        main.write_text(source)
        build(**args)
        main.write_text(changed)
        cached = build(**args, success=False)
        fresh = build(False, **args, success=False)
        assert cached[1:] == fresh[1:], "cached body reactivation changed unresolved diagnostics"
        lines = [int(value) for value in re.findall(r"\.dl:(\d+):", cached[1])]
        assert lines == expected_lines
        main.write_text(source)
        assert build(**args)[1:] == build(False, **args)[1:]
