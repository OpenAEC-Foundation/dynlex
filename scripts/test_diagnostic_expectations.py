#!/usr/bin/env python3
from __future__ import annotations

import unittest
from pathlib import Path

from diagnostic_expectations import normalize_diagnostics
import fixture_runner


class DiagnosticExpectationsTests(unittest.TestCase):
    def test_runner_normalizes_empty_and_nonempty_diagnostics(self) -> None:
        root = Path(__file__).resolve().parents[1]
        for text, expected in (("", ""), (f"{root.as_posix()}/test.dl:12:4-19: Error: failure\r\n",
                                        "test.dl:4-19: Error: failure")):
            with self.subTest(text=text):
                self.assertEqual(fixture_runner.normalize_diagnostics(text, root), expected)

    def test_runner_output_normalization_preserves_other_characters(self) -> None:
        for text in ("", "  café\r\n\n\t\rresult  \r\n"):
            with self.subTest(text=text):
                result = fixture_runner.normalize_output(text.encode()).decode()
                self.assertEqual(result, text.replace("\r", ""))

    def test_source_line_numbers_are_removed_but_column_ranges_are_kept(self) -> None:
        project_dir = Path("/repo")
        diagnostics = (
            "/repo/tests/example/main.dl:12:4-19: Error: failure\r\n"
            "  note: more context /repo/lib/std.dl:227:16-54  \r\n"
        )

        self.assertEqual(
            normalize_diagnostics(diagnostics, project_dir),
            "tests/example/main.dl:4-19: Error: failure\n"
            "  note: more context lib/std.dl:16-54",
        )

    def test_line_numbered_expectation_is_rejected(self) -> None:
        with self.assertRaisesRegex(
            ValueError,
            "expected diagnostics must not contain source line numbers",
        ):
            normalize_diagnostics(
                "tests/example/main.dl:12:4-19: Error: failure\n",
                Path("/repo"),
                reject_line_numbers=True,
            )

    def test_line_independent_expectation_is_accepted(self) -> None:
        self.assertEqual(
            normalize_diagnostics(
                "tests/example/main.dl:4-19: Error: failure\n",
                Path("/repo"),
                reject_line_numbers=True,
            ),
            "tests/example/main.dl:4-19: Error: failure",
        )

    def test_windows_project_paths_are_normalized(self) -> None:
        self.assertEqual(
            normalize_diagnostics(
                "C:/repo/tests/example/main.dl:12:4-19: Error: failure\n",
                Path("/c/repo"),
            ),
            "tests/example/main.dl:4-19: Error: failure",
        )

    def test_native_windows_project_paths_are_normalized(self) -> None:
        self.assertEqual(
            normalize_diagnostics(
                "<unknown location>: Error: syntax config "
                "C:\\repo\\tests\\example\\config.dl:3: failure\n",
                Path("/c/repo"),
            ),
            "<unknown location>: Error: syntax config "
            "tests/example/config.dl:3: failure",
        )

    def test_project_paths_without_source_locations_are_relative(self) -> None:
        self.assertEqual(
            normalize_diagnostics(
                "<unknown location>: Error: output at /repo/build/result.txt\n",
                Path("/repo"),
            ),
            "<unknown location>: Error: output at build/result.txt",
        )


if __name__ == "__main__":
    unittest.main()
