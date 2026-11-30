"""Symbol discovery and C assembler labels for native ABI test callers."""

import re
import os
from pathlib import Path
import shutil


C_SYMBOL_MACROS = """\
#define DYNLEX_STRINGIFY_IMPL(value) #value
#define DYNLEX_STRINGIFY(value) DYNLEX_STRINGIFY_IMPL(value)
#define DYNLEX_SYMBOL(name) DYNLEX_STRINGIFY(__USER_LABEL_PREFIX__) name
"""


def configure_native_compiler(compiler: Path, language: str) -> str:
    """Select the native ABI driver and its DLLs for this test process's children."""
    variable = {"C": "CC", "CXX": "CXX"}[language]
    explicit = os.environ.get(variable)
    if explicit:
        selected = shutil.which(explicit)
        if selected is None:
            raise RuntimeError(f"Explicit {variable} compiler is not executable: {explicit}")
        return selected
    cache = compiler.parent / "CMakeCache.txt"
    if cache.is_file():
        values = {}
        for line in cache.read_text(encoding="utf-8").splitlines():
            match = re.fullmatch(r"([A-Za-z0-9_]+):[^=]+=(.*)", line)
            if match:
                values[match[1]] = match[2]
        if "DYNLEX_WINDOWS_TOOLCHAIN_ROOT" in values:
            target = Path(values["DYNLEX_WINDOWS_TOOLCHAIN_ROOT"]) / "bin"
            candidate = str(target / ("cc.exe" if language == "C" else "c++.exe"))
            for name in ("libc++.dll", "libunwind.dll", "libwinpthread-1.dll"):
                if not (target / name).is_file():
                    raise RuntimeError(f"Configured native toolchain is missing {target / name}")
            # The runner can also contain an x64 GCC installation. Its pthread
            # DLL must never be loaded by an ARM64 ABI caller.
            paths = [entry for entry in os.get_exec_path() if entry != str(target)]
            os.environ["PATH"] = os.pathsep.join([str(target), *paths])
        else:
            candidate = values.get(f"CMAKE_{language}_COMPILER")
        if candidate:
            selected = shutil.which(candidate)
            if selected is not None:
                return selected
    raise RuntimeError(f"Cannot find the configured native {language} compiler for {compiler}; "
                       f"use its CMake build or set {variable} explicitly")


def exposed_symbol(llvm_ir: str, function_name: str) -> str:
    # getPatternFunctionName encodes the first parameter's opening brace as 3.
    # Include it so "exchange boolean" cannot select "exchange boolean pointer".
    matches = re.findall(
        rf"^define .* @({re.escape(function_name.replace(' ', '_'))}_3[^ (]*_callable[^ (]*)\(",
        llvm_ir,
        re.MULTILINE,
    )
    if len(matches) != 1:
        raise RuntimeError(f"expected one exposed function {function_name!r}, found {matches}")
    return matches[0]


def abi_symbols(llvm_ir: str) -> list[str]:
    return re.findall(r"^define .* @(abi_[A-Za-z0-9_]+)\(", llvm_ir, re.MULTILINE)


def one_symbol(symbols: list[str], prefix: str) -> str:
    matches = [name for name in symbols if name.startswith(prefix)]
    if len(matches) != 1:
        raise RuntimeError(f"expected one ABI symbol with prefix {prefix!r}, found {matches}")
    return matches[0]
