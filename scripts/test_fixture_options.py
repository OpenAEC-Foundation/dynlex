"""Validate bounded compile-time budgets for compiler fixtures."""
from pathlib import Path
import tempfile
import unittest

from fixture_runner import fixture_compile_timeout


class CompileBudgetTests(unittest.TestCase):
    def test_default_and_bounded_override(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            for default in (10, 20):
                self.assertEqual(fixture_compile_timeout(directory, default), default)
            for text, expected in (("1\n", 1), ("60\n", 60), ("300\r\n", 300)):
                (directory / "compile_timeout_seconds.txt").write_bytes(text.encode())
                self.assertEqual(fixture_compile_timeout(directory, 20), expected)

    def test_rejects_invalid_limits(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            for text in ("", "0", "-1", "301", "99999999999999999", "1.5", " 60", "01", "abc", "60\n20"):
                with self.subTest(text=text):
                    (directory / "compile_timeout_seconds.txt").write_text(text)
                    with self.assertRaisesRegex(ValueError, "compile_timeout_seconds.txt"):
                        fixture_compile_timeout(directory, 20)


if __name__ == "__main__":
    unittest.main()
