#!/usr/bin/env python3
"""Package a transferred payload without the build runner's CPack configuration."""

from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]


class WindowsPackageTests(unittest.TestCase):
    def test_fresh_configuration_packages_every_transferred_file(self):
        with tempfile.TemporaryDirectory(prefix="dynlex-package paths ") as temporary:
            root = Path(temporary)
            checkout = root / "signing checkout"
            shutil.copytree(ROOT / "cmake", checkout / "cmake")
            (checkout / "metadata").mkdir()
            for name in ("VERSION", "WINDOWS_INSTALLER_UPGRADE_CODES"):
                shutil.copyfile(ROOT / "metadata" / name, checkout / "metadata" / name)
            stage = root / "transferred payload & % !"
            files = {"bin/dynlex.exe": b"compiler", "lib/dynlex/runtime.a": b"runtime",
                     "share/dynlex/lib/space & % !.dl": b"library"}
            for name, content in files.items():
                path = stage / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(content)
            build = root / "packaging build"
            subprocess.run([
                "cmake", "-S", str(checkout / "cmake/windows-installer"), "-B", str(build),
                "-G", "Ninja", "-DCMAKE_SYSTEM_NAME=Windows",
                f"-DDYNLEX_WINDOWS_STAGE={stage}", "-DDYNLEX_WINDOWS_ARCHITECTURE=arm64",
            ], check=True, capture_output=True, text=True)
            configuration = (build / "CPackConfig.cmake").read_text()
            self.assertIn('set(CPACK_WIX_ARCHITECTURE "arm64")', configuration)
            self.assertIn('set(CPACK_WIX_SIZEOF_VOID_P "8")', configuration)
            self.assertNotIn("C:/a/dynlex", configuration)
            output = root / "output"
            subprocess.run([
                "cpack", "--config", str(build / "CPackConfig.cmake"), "-G", "TGZ",
                "-B", str(output), "-D", "CPACK_PACKAGE_FILE_NAME=payload",
            ], check=True, capture_output=True, text=True)
            with tarfile.open(output / "payload.tar.gz") as archive:
                actual = {name.removeprefix("payload/"): archive.extractfile(name).read()
                          for name in archive.getnames() if archive.getmember(name).isfile()}
            self.assertEqual(actual, files)


if __name__ == "__main__":
    unittest.main()
