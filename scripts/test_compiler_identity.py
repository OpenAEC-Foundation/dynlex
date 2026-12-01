"""Exercise linker identities and native slices without executing foreign code."""
from pathlib import Path
import os
import subprocess
import sys

if len(sys.argv) != 2:
    raise SystemExit(f"Usage: {Path(sys.argv[0]).name} <project-directory>")
project = Path(sys.argv[1]).resolve()
name = 'dynlex_compiler_identity_test' + ('.exe' if os.name == 'nt' else '')
subprocess.run([str(project / 'build' / name)], check=True)
