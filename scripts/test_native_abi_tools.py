#!/usr/bin/env python3
"""Foreign ABI callers must use an explicitly selected target toolchain."""

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from native_abi import configure_native_compiler


class NativeCompilerTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="dynlex-native-tools-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.compiler = self.root / "dynlex"
        self.cache = self.root / "CMakeCache.txt"
        self.cc = self.root / "target tools" / "clang.exe"
        self.cxx = self.cc.with_name("clang++.exe")
        self.cc.parent.mkdir()
        self.cc.touch()
        self.cxx.touch()
        self.cc.chmod(0o755)
        self.cxx.chmod(0o755)
        environment = patch.dict(os.environ)
        environment.start()
        self.addCleanup(environment.stop)
        os.environ.pop("CC", None)
        os.environ.pop("CXX", None)

    def test_uses_the_configured_c_and_cpp_compilers(self):
        self.cache.write_text(f"CMAKE_C_COMPILER:FILEPATH={self.cc}\n"
                              f"CMAKE_CXX_COMPILER_AR:FILEPATH=unrelated\n"
                              f"CMAKE_CXX_COMPILER:STRING={self.cxx}\n")
        self.assertEqual(configure_native_compiler(self.compiler, "C"), str(self.cc))
        self.assertEqual(configure_native_compiler(self.compiler, "CXX"), str(self.cxx))

    def test_explicit_compiler_selection_is_preserved(self):
        os.environ["CC"] = str(self.cc)
        os.environ["CXX"] = str(self.cxx)
        self.assertEqual(configure_native_compiler(self.compiler, "C"), str(self.cc))
        self.assertEqual(configure_native_compiler(self.compiler, "CXX"), str(self.cxx))

    def test_windows_uses_the_configured_target_runtime_toolchain(self):
        target = self.root / "target runtime"
        (target / "bin").mkdir(parents=True)
        for name in ("cc.exe", "c++.exe", "libc++.dll", "libunwind.dll", "libwinpthread-1.dll"):
            tool = target / "bin" / name
            tool.touch()
            tool.chmod(0o755)
        self.cache.write_text(f"CMAKE_C_COMPILER:FILEPATH={self.cc}\n"
                              f"CMAKE_CXX_COMPILER:FILEPATH={self.cxx}\n"
                              f"DYNLEX_WINDOWS_TOOLCHAIN_ROOT:UNINITIALIZED={target}\n")
        self.assertEqual(configure_native_compiler(self.compiler, "C"), str(target / "bin/cc.exe"))
        self.assertEqual(configure_native_compiler(self.compiler, "CXX"), str(target / "bin/c++.exe"))
        self.assertEqual(os.get_exec_path()[0], str(target / "bin"))
        self.assertEqual(os.get_exec_path().count(str(target / "bin")), 1)
        (target / "bin/libwinpthread-1.dll").unlink()
        with self.assertRaisesRegex(RuntimeError, "missing.*libwinpthread"):
            configure_native_compiler(self.compiler, "C")

    def test_missing_configuration_does_not_select_an_unrelated_path_tool(self):
        with self.assertRaisesRegex(RuntimeError, "configured native C compiler"):
            configure_native_compiler(self.compiler, "C")
        self.cache.write_text("CMAKE_C_COMPILER:FILEPATH=/missing/tool\n")
        with self.assertRaisesRegex(RuntimeError, "configured native C compiler"):
            configure_native_compiler(self.compiler, "C")

    def test_an_invalid_explicit_compiler_fails(self):
        os.environ["CC"] = str(self.root / "missing")
        with self.assertRaisesRegex(RuntimeError, "Explicit CC compiler"):
            configure_native_compiler(self.compiler, "C")


if __name__ == "__main__":
    unittest.main()
