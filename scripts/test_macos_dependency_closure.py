#!/usr/bin/env python3
"""Exercise Mach-O dependency resolution independently of a macOS host."""

from pathlib import Path
import tempfile
import subprocess
import unittest
from unittest.mock import patch

from macos_dependency_closure import LoadCommands, collect_libraries, load_commands


class DependencyClosureTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="dynlex-macho-closure-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.commands = {}
        mocked = patch("macos_dependency_closure.load_commands", side_effect=self.inspect)
        mocked.start()
        self.addCleanup(mocked.stop)

    def library(self, relative, dependencies=(), rpaths=()):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"test image")
        self.commands[path.resolve()] = LoadCommands(tuple(dependencies), tuple(rpaths))
        return path

    def inspect(self, path):
        return self.commands[path.resolve()]

    def test_rpath_uses_the_image_loader_directory(self):
        common = self.library("brotli/lib/libcommon.1.dylib")
        decoder = self.library("brotli/lib/libdecoder.1.dylib", ("@rpath/libcommon.1.dylib",),
                               ("@loader_path/../lib",))
        libraries, changes = collect_libraries([(decoder, "libdecoder.dylib")])
        self.assertEqual(libraries, [(decoder, "libdecoder.dylib"), (common, common.name)])
        self.assertEqual(changes, [("libdecoder.dylib", "@rpath/libcommon.1.dylib", common.name)])

    def test_transitive_dependency_inherits_parent_runpaths(self):
        common = self.library("shared/libcommon.dylib")
        decoder = self.library("codecs/libdecoder.dylib", ("@rpath/libcommon.dylib",))
        root = self.library("root/libroot.dylib", (str(decoder),), ("@loader_path/../shared",))
        libraries, changes = collect_libraries([(root, root.name)])
        self.assertIn((common, common.name), libraries)
        self.assertIn((decoder.name, "@rpath/libcommon.dylib", common.name), changes)

    def test_runpath_order_and_loader_relative_dependencies(self):
        preferred = self.library("first/libcommon.dylib")
        self.library("second/libcommon.dylib")
        extra = self.library("plugins/libextra.dylib")
        root = self.library("root/libroot.dylib", ("@rpath/libcommon.dylib", "@loader_path/../plugins/libextra.dylib"),
                            (str(preferred.parent), str(self.root / "second")))
        libraries, changes = collect_libraries([(root, root.name)])
        self.assertEqual(libraries, [(root, root.name), (preferred, preferred.name), (extra, extra.name)])
        self.assertIn((root.name, "@loader_path/../plugins/libextra.dylib", extra.name), changes)

    def test_aliases_share_one_staged_library_and_cycles_terminate(self):
        common = self.library("shared/libcommon.dylib")
        alias = self.root / "alias.dylib"
        alias.symlink_to(common)
        root = self.library("root/libroot.dylib", (str(common), str(alias)))
        self.commands[common] = LoadCommands((str(root),), ())
        libraries, changes = collect_libraries([(root, root.name)])
        self.assertEqual(len(libraries), 2)
        self.assertIn((root.name, str(alias), common.name), changes)

    def test_missing_rpath_dependency_fails_without_guessing_a_sibling(self):
        self.library("root/libcommon.dylib")
        root = self.library("root/libroot.dylib", ("@rpath/libcommon.dylib",))
        with self.assertRaisesRegex(ValueError, "Cannot resolve.*@rpath/libcommon"):
            collect_libraries([(root, root.name)])

    def test_distinct_libraries_cannot_share_a_destination_name(self):
        first = self.library("first/libcommon.dylib")
        second = self.library("second/libcommon.dylib")
        root = self.library("root/libroot.dylib", (str(first), str(second)))
        with self.assertRaisesRegex(ValueError, "basename collision"):
            collect_libraries([(root, root.name)])

    def test_context_dependent_dependency_cannot_be_flattened(self):
        first = self.library("first/libcommon.dylib")
        second = self.library("second/libcommon.dylib")
        shared = self.library("shared/libshared.dylib", ("@rpath/libcommon.dylib",))
        one = self.library("one/libone.dylib", (str(shared),), (str(first.parent),))
        two = self.library("two/libtwo.dylib", (str(shared),), (str(second.parent),))
        with self.assertRaisesRegex(ValueError, "different load chains"):
            collect_libraries([(one, one.name), (two, two.name)])


class LoadCommandTests(unittest.TestCase):
    def test_inspection_errors_are_not_treated_as_an_empty_closure(self):
        with patch("macos_dependency_closure.subprocess.check_output",
                   side_effect=subprocess.CalledProcessError(1, "otool")):
            with self.assertRaises(subprocess.CalledProcessError):
                load_commands(Path("/image"))
        with patch("macos_dependency_closure.subprocess.check_output", return_value="not a Mach-O image\n"):
            with self.assertRaisesRegex(ValueError, "Mach-O dylib"):
                load_commands(Path("/image"))

    def test_reads_load_commands_with_spaces_and_skips_the_install_id(self):
        output = """image:
Load command 0
          cmd LC_ID_DYLIB
      cmdsize 64
         name @rpath/libself.dylib (offset 24)
Load command 1
          cmd LC_LOAD_DYLIB
      cmdsize 96
         name /some directory/libdependency.dylib (offset 24)
Load command 2
          cmd LC_RPATH
      cmdsize 56
         path @loader_path/../some directory (offset 12)
"""
        with patch("macos_dependency_closure.subprocess.check_output", return_value=output):
            commands = load_commands(Path("/image"))
        self.assertEqual(commands, LoadCommands(("/some directory/libdependency.dylib",),
                                                ("@loader_path/../some directory",)))


if __name__ == "__main__":
    unittest.main()
