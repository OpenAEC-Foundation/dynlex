#!/usr/bin/env python3
"""Resolve a native Mach-O library closure using its recorded loader paths."""

from dataclasses import dataclass
import os
from pathlib import Path
import platform
import re
import subprocess
import sys


@dataclass(frozen=True)
class LoadCommands:
    dependencies: tuple[str, ...]
    rpaths: tuple[str, ...]


def load_commands(path):
    output = subprocess.check_output(
        ["otool", "-arch", platform.machine(), "-l", str(path)], text=True)
    dependencies, rpaths = [], []
    pending = None
    install_id = False
    seen_id = False
    library_commands = {"LC_LOAD_DYLIB", "LC_LOAD_WEAK_DYLIB", "LC_REEXPORT_DYLIB",
                        "LC_LOAD_UPWARD_DYLIB", "LC_LAZY_LOAD_DYLIB"}
    for line in output.splitlines():
        command = re.fullmatch(r"\s*cmd\s+(LC_\w+)\s*", line)
        if command:
            if pending is not None:
                raise ValueError(f"Missing {pending} in Mach-O load commands for {path}")
            install_id = command[1] == "LC_ID_DYLIB"
            pending = "path" if command[1] == "LC_RPATH" else "name" if command[1] in library_commands or install_id else None
        elif pending is not None:
            field = re.fullmatch(r"\s*" + pending + r" (.+) \(offset [0-9]+\)\s*", line)
            if field:
                if install_id:
                    seen_id = True
                else:
                    (rpaths if pending == "path" else dependencies).append(field[1])
                pending = None
    if pending is not None:
        raise ValueError(f"Missing {pending} in Mach-O load commands for {path}")
    if not seen_id:
        raise ValueError(f"otool did not inspect a Mach-O dylib: {path}")
    return LoadCommands(tuple(dependencies), tuple(rpaths))


def system_library(path):
    return str(path).startswith(("/System/Library/", "/usr/lib/"))


def anchored_path(value, owner):
    if value == "@loader_path" or value.startswith("@loader_path/"):
        path = owner.parent / value.removeprefix("@loader_path").lstrip("/")
    elif value.startswith("/"):
        path = Path(value)
    else:
        raise ValueError(f"No source loader anchor for macOS path {value} in {owner}")
    return Path(os.path.normpath(path))


def resolve_dependency(name, owner, rpaths):
    if name.startswith("@rpath/"):
        candidates = [directory / name[len("@rpath/"):] for directory in rpaths]
    else:
        candidates = [anchored_path(name, owner)]
    for candidate in candidates:
        if system_library(candidate) or candidate.is_file():
            return candidate
    raise ValueError(f"Cannot resolve macOS dependency {name} from {owner}; searched {candidates}")


def collect_libraries(roots):
    libraries, destinations, edges, changes = {}, {}, {}, {}
    inspected, visited = {}, set()

    def add_library(source, destination=None):
        if not source.is_file():
            raise ValueError(f"macOS library dependency is missing: {source}")
        identity = source.resolve(strict=True)
        if identity in libraries:
            if destination is not None and libraries[identity][1] != destination:
                raise ValueError(f"Conflicting destination names for macOS library {source}")
            return identity
        destination = source.name if destination is None else destination
        if destination in destinations:
            raise ValueError(f"macOS dependency basename collision: {destination}")
        for value in (str(source), destination):
            if any(character in value for character in "\t\n\0"):
                raise ValueError(f"Invalid macOS dependency manifest field: {value!r}")
        libraries[identity] = source, destination
        destinations[destination] = identity
        return identity

    def visit(identity, inherited, ancestors):
        if identity in ancestors:
            return
        if identity not in inspected:
            inspected[identity] = load_commands(identity)
        commands = inspected[identity]
        rpaths = tuple(dict.fromkeys([anchored_path(value, identity) for value in commands.rpaths] + list(inherited)))
        context = identity, rpaths
        if context in visited:
            return
        visited.add(context)
        for name in commands.dependencies:
            source = resolve_dependency(name, identity, rpaths)
            if system_library(source):
                continue
            target = source.resolve(strict=True)
            edge = identity, name
            if edge in edges and edges[edge] != target:
                raise ValueError(f"macOS dependency {name} resolves differently through different load chains")
            edges[edge] = target
            add_library(source)
            changes[libraries[identity][1], name] = libraries[target][1]
            visit(target, rpaths, ancestors | {identity})

    root_identities = [add_library(source, destination) for source, destination in roots]
    for identity in root_identities:
        visit(identity, (), set())
    return list(libraries.values()), [(owner, name, target) for (owner, name), target in changes.items()]


def main():
    mapping_file, changes_file = map(Path, sys.argv[1:])
    roots = []
    for line in mapping_file.read_text().splitlines():
        source, destination = line.split("\t")
        roots.append((Path(source), destination))
    libraries, changes = collect_libraries(roots)
    mapping_file.write_text("".join(f"{source}\t{name}\n" for source, name in libraries))
    changes_file.write_text("".join(f"{owner}\t{name}\t{target}\n" for owner, name, target in changes))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        sys.exit(f"Error: {error}")
