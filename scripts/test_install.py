#!/usr/bin/env python3
from __future__ import annotations

import os
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


SCRIPT_DIR = Path(__file__).resolve().parent


def write_executable(path: Path, contents: str) -> None:
    path.write_text(contents, encoding="utf-8")
    path.chmod(0o755)


class LinuxDependencyInstallerTests(unittest.TestCase):
    def test_windows_validator_uses_pinned_vcpkg_tools(self) -> None:
        project = SCRIPT_DIR.parent
        dependencies = json.loads((project / "vcpkg.json").read_text())["dependencies"]
        validator = next(dependency for dependency in dependencies if isinstance(dependency, dict) and dependency["name"] == "spirv-tools")
        self.assertEqual(validator["features"], ["tools"])
        installer = (SCRIPT_DIR / "install.ps1").read_text()
        self.assertIn('$spirvToolsDir = Join-Path $windowsRoot "tools\\spirv-tools"', installer)
        self.assertIn('Add-GitHubPathIfPresent -PathValue $spirvToolsDir', installer)

    @unittest.skipIf(os.name == "nt", "Linux installer requires a POSIX host")
    def test_native_dependencies_are_installed_by_every_supported_package_manager(self) -> None:
        expected_packages = {
            "apt-get": {
                "binutils",
                "libvulkan-dev",
                "mesa-vulkan-drivers",
                "rustup",
                "spirv-tools",
                "xvfb",
            },
            "dnf": {
                "binutils",
                "mesa-vulkan-drivers",
                "rustup",
                "spirv-tools",
                "vulkan-loader-devel",
                "xorg-x11-server-Xvfb",
            },
            "pacman": {
                "binutils",
                "rustup",
                "spirv-tools",
                "vulkan-headers",
                "vulkan-icd-loader",
                "vulkan-swrast",
                "xorg-server-xvfb",
            },
            "zypper": {
                "binutils",
                "libvulkan_lvp",
                "rustup",
                "spirv-tools",
                "vulkan-devel",
                "xorg-x11-server-Xvfb",
            },
        }
        for package_manager, packages in expected_packages.items():
            with self.subTest(package_manager=package_manager):
                self._assert_installs_packages(package_manager, packages)

    def _assert_installs_packages(
        self,
        package_manager: str,
        expected_packages: set[str],
    ) -> None:
        with tempfile.TemporaryDirectory(prefix="dynlex-install-linux-") as temporary_directory:
            root = Path(temporary_directory)
            bin_directory = root / "bin"
            bin_directory.mkdir()
            sed = shutil.which("sed")
            self.assertIsNotNone(sed)
            (bin_directory / "sed").symlink_to(sed)

            self._write_executable(
                bin_directory / "uname",
                "#!/bin/bash\nprintf 'Linux\\n'\n",
            )
            self._write_executable(bin_directory / package_manager, "#!/bin/bash\nexit 0\n")
            self._write_executable(
                bin_directory / "sudo",
                "#!/bin/bash\nprintf '%s\\n' \"$*\" >> \"$SUDO_LOG\"\n",
            )
            self._write_executable(
                bin_directory / "dirname",
                "#!/bin/bash\nvalue=$1\nprintf '%s\\n' \"${value%/*}\"\n",
            )
            cargo_home = root / "cargo"
            cargo_bin = cargo_home / "bin"
            if package_manager == "dnf":
                cargo_bin.mkdir(parents=True)
                self._write_executable(
                    bin_directory / "rustup-init",
                    "#!/bin/bash\nprintf '%s\\n' \"$*\" >> \"$RUSTUP_INIT_LOG\"\n",
                )
                rustup = cargo_bin / "rustup"
            else:
                rustup = bin_directory / "rustup"
            self._write_executable(
                rustup,
                "#!/bin/bash\nprintf '%s\\n' \"$*\" >> \"$RUSTUP_LOG\"\n",
            )

            sudo_log = root / "sudo.log"
            rustup_log = root / "rustup.log"
            rustup_init_log = root / "rustup-init.log"
            environment = os.environ.copy()
            environment.update({
                "CARGO_HOME": str(cargo_home),
                "PATH": str(bin_directory),
                "RUSTUP_INIT_LOG": str(rustup_init_log),
                "RUSTUP_LOG": str(rustup_log),
                "SUDO_LOG": str(sudo_log),
            })

            bash = shutil.which("bash")
            self.assertIsNotNone(bash)
            completed = subprocess.run(
                [bash, str(SCRIPT_DIR / "install.sh")],
                capture_output=True,
                env=environment,
                text=True,
                timeout=10,
            )
            self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)

            install_commands = [
                line for line in sudo_log.read_text(encoding="utf-8").splitlines()
                if " install " in f" {line} " or line.startswith("pacman ")
            ]
            self.assertEqual(len(install_commands), 1, install_commands)
            installed_packages = set(install_commands[0].split())
            self.assertLessEqual(expected_packages, installed_packages)
            self.assertNotIn("libgl-dev", installed_packages)
            self.assertNotIn("libglvnd", installed_packages)
            self.assertNotIn("mesa-libGL-devel", installed_packages)
            self.assertNotIn("Mesa-libGL-devel", installed_packages)
            self.assertEqual(
                rustup_log.read_text(encoding="utf-8").splitlines(),
                [
                    "toolchain install 1.87.0 --profile minimal "
                    "--target wasm32-unknown-unknown",
                ],
            )
            if package_manager == "dnf":
                self.assertEqual(
                    rustup_init_log.read_text(encoding="utf-8").splitlines(),
                    ["-y --no-modify-path --profile minimal --default-toolchain none"],
                )

    @staticmethod
    def _write_executable(path: Path, contents: str) -> None:
        path.write_text(contents, encoding="utf-8")
        path.chmod(0o755)


class MacOSDependencyInstallerTests(unittest.TestCase):
    @unittest.skipIf(os.name == "nt", "macOS installer requires a POSIX host")
    def test_runtime_formulas_refresh_while_existing_tools_are_reused(self) -> None:
        for cache_available in (False, True):
            for rustup_available in (False, True):
                with self.subTest(cache_available=cache_available, rustup_available=rustup_available):
                    self._assert_existing_tools(cache_available, rustup_available)

    @unittest.skipIf(os.name == "nt", "macOS installer requires a POSIX host")
    def test_activated_bootstrap_compilers_are_reused(self) -> None:
        self._assert_existing_tools(False, True, active_compiler=True)
        self._assert_existing_tools(False, True, active_compiler="generic")

    @unittest.skipIf(os.name == "nt", "macOS installer requires a POSIX host")
    def test_missing_bootstrap_compiler_uses_the_pinned_installer(self) -> None:
        self._assert_existing_tools(False, True, bootstrap_available=False)

    @unittest.skipIf(os.name == "nt", "Homebrew bootstrap installer requires a POSIX host")
    def test_pinned_bootstrap_download_and_cache_contracts(self) -> None:
        result = subprocess.run(["node", "--test", str(SCRIPT_DIR.parent / "tests/release/macos_bootstrap.mjs")],
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def _assert_existing_tools(self, cache_available: bool, rustup_available: bool, active_compiler=False,
                               bootstrap_available=True) -> None:
        with tempfile.TemporaryDirectory(prefix="dynlex-install-") as temporary_directory:
            root = Path(temporary_directory)
            bin_directory = root / "bin"
            llvm_prefix = root / "opt" / "llvm@20"
            rustup_prefix = root / "opt" / "rustup"
            bin_directory.mkdir()
            (llvm_prefix / "bin").mkdir(parents=True)
            (rustup_prefix / "bin").mkdir(parents=True)
            sed = shutil.which("sed")
            self.assertIsNotNone(sed)
            (bin_directory / "sed").symlink_to(sed)

            write_executable(
                llvm_prefix / "bin" / "llvm-config",
                "#!/bin/bash\nprintf '20.1.8\\n'\n",
            )
            for name in ("clang", "clang++"):
                version = "21.1.8" if active_compiler == "generic" else "20.1.8"
                write_executable(llvm_prefix / "bin" / name, f"#!/bin/bash\nprintf 'clang version {version}\\n'\n")
                if active_compiler:
                    (bin_directory / (name if active_compiler == "generic" else f"{name}-20")).symlink_to(llvm_prefix / "bin" / name)
            write_executable(
                rustup_prefix / "bin" / "rustup",
                "#!/bin/bash\nprintf '%s\\n' \"$*\" >> \"$RUSTUP_LOG\"\n",
            )
            write_executable(
                bin_directory / "uname",
                "#!/bin/bash\nif [[ \"${1-}\" == -m ]]; then printf 'arm64\\n'; else printf 'Darwin\\n'; fi\n",
            )
            if rustup_available:
                write_executable(bin_directory / "rustup",
                                 "#!/bin/bash\nprintf '%s\\n' \"$*\" >> \"$RUSTUP_LOG\"\n")
            write_executable(
                bin_directory / "brew",
                """#!/bin/bash
printf '%s\n' "$*" >> "$BREW_LOG"
case "$1" in
    update)
        ;;
    info)
        [[ "$2" == "llvm@20" ]]
        ;;
    list)
        [[ "${@: -1}" == "freetype" || ( "${@: -1}" == "llvm@20" && "$MOCK_BOOTSTRAP_INSTALLED" == yes ) ]]
        ;;
    install)
        printf 'install-upgrade=%s\n' "${HOMEBREW_NO_INSTALL_UPGRADE-}" >> "$BREW_LOG"
        ;;
    --prefix)
        case "${2-}" in
            llvm@20) printf '%s\n' "$MOCK_ROOT/opt/llvm@20" ;;
            glfw) printf '%s\n' "$MOCK_ROOT/opt/glfw" ;;
            freetype) printf '%s\n' "$MOCK_ROOT/opt/freetype" ;;
            vulkan-loader) printf '%s\n' "$MOCK_ROOT/opt/vulkan-loader" ;;
            rustup) printf '%s\n' "$MOCK_ROOT/opt/rustup" ;;
            '') printf '%s\n' "$MOCK_ROOT/homebrew" ;;
            *) exit 2 ;;
        esac
        ;;
    *)
        exit 2
        ;;
esac
""",
            )

            commands = ["cmake", "go"]
            if cache_available:
                commands.append("ccache")
            for command in commands:
                write_executable(bin_directory / command, "#!/bin/bash\nexit 0\n")
            bootstrap_log = root / "bootstrap.log"
            write_executable(bin_directory / "node", """#!/bin/bash
printf '%s\\n' "$*" >> "$BOOTSTRAP_LOG"
printf '%s\\n' "$MOCK_ROOT/opt/llvm@20"
""")
            # The isolated installation is not a Git checkout. Reporting success
            # without a repository path violates the toolchain discovery contract.
            write_executable(bin_directory / "git", "#!/bin/bash\nexit 1\n")
            write_executable(
                bin_directory / "cut",
                "#!/bin/bash\nIFS=. read -r first remainder\nprintf '%s\\n' \"$first\"\n",
            )
            write_executable(
                bin_directory / "dirname",
                "#!/bin/bash\nvalue=$1\nprintf '%s\\n' \"${value%/*}\"\n",
            )

            brew_log = root / "brew.log"
            rustup_log = root / "rustup.log"
            github_path = root / "github-path"
            github_env = root / "github-env"
            environment = os.environ.copy()
            environment.update({
                "BREW_LOG": str(brew_log),
                "BOOTSTRAP_LOG": str(bootstrap_log),
                "MOCK_BOOTSTRAP_INSTALLED": "yes" if bootstrap_available else "no",
                "GITHUB_ENV": str(github_env),
                "GITHUB_PATH": str(github_path),
                "LIBRARY_PATH": "/existing/lib",
                "MOCK_ROOT": str(root),
                "PATH": str(bin_directory),
                "RUSTUP_LOG": str(rustup_log),
            })
            environment.pop("DYNLEX_LLVM_BOOTSTRAP_CC", None)
            environment.pop("DYNLEX_LLVM_BOOTSTRAP_CXX", None)
            environment.pop("HOMEBREW_NO_INSTALL_UPGRADE", None)

            bash = shutil.which("bash")
            self.assertIsNotNone(bash)

            completed = subprocess.run(
                [bash, str(SCRIPT_DIR / "install.sh")],
                capture_output=True,
                env=environment,
                text=True,
                timeout=10,
            )
            self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)

            brew_commands = brew_log.read_text(encoding="utf-8").splitlines()
            install_commands = [line for line in brew_commands if line.startswith("install ")]
            self.assertEqual(
                install_commands,
                [
                    "install nlohmann-json freetype glfw vulkan-loader molten-vk "
                    + ("" if rustup_available else "rustup ") + "spirv-tools ninja",
                ],
            )
            self.assertIn("install-upgrade=", brew_commands)

            self.assertEqual(
                github_path.read_text(encoding="utf-8"),
                f"{bin_directory if active_compiler else llvm_prefix / 'bin'}\n"
                f"{bin_directory if rustup_available else rustup_prefix / 'bin'}\n",
            )
            expected_library_path = (
                f"{root}/opt/glfw/lib:{root}/opt/freetype/lib:"
                f"{root}/opt/vulkan-loader/lib:"
                f"{root}/homebrew/lib:/existing/lib"
            )
            self.assertEqual(
                github_env.read_text(encoding="utf-8").splitlines(),
                [
                    f"LIBRARY_PATH={expected_library_path}",
                    f"DYNLEX_LLVM_BOOTSTRAP_CC={bin_directory / ('clang' if active_compiler == 'generic' else 'clang-20') if active_compiler else llvm_prefix / 'bin/clang'}",
                    f"DYNLEX_LLVM_BOOTSTRAP_CXX={bin_directory / ('clang++' if active_compiler == 'generic' else 'clang++-20') if active_compiler else llvm_prefix / 'bin/clang++'}",
                ],
            )
            self.assertEqual(
                rustup_log.read_text(encoding="utf-8").splitlines(),
                [
                    "toolchain install 1.87.0 --profile minimal "
                    "--target wasm32-unknown-unknown",
                ],
            )
            if not bootstrap_available:
                self.assertIn("install-macos-bootstrap.mjs arm64 ", bootstrap_log.read_text())
            else:
                self.assertFalse(bootstrap_log.exists())

if __name__ == "__main__":
    unittest.main()
