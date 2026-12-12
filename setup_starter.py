"""Set up the Personal Ops dashboard from a fresh checkout."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parent
VENV = ROOT / ".venv"
PYTHON = VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
MINIMUM = (3, 11)
VERSION_CHECK = "import sys; sys.exit(sys.version_info < (3, 11))"


def _run(python: Path | str, *arguments: str) -> int:
    return subprocess.run([str(python), *arguments], cwd=ROOT).returncode


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--demo", action="store_true", help="Try fictional data without setting a password")
    parser.add_argument("--no-launch", action="store_true", help="Finish setup without starting the dashboard")
    parser.add_argument("--no-browser", action="store_true", help="Start without opening a browser")
    parser.add_argument("--port", type=int, default=8765, help="Port for the local dashboard")
    args = parser.parse_args()
    if not 1 <= args.port <= 65_535:
        parser.error("the port must be from 1 to 65535")
    if sys.version_info < MINIMUM:
        parser.error("Install Python 3.11 or newer and run setup again.")

    print("1. Prepare the project environment", flush=True)
    if not PYTHON.is_file() and _run(sys.executable, "-m", "venv", str(VENV)):
        parser.exit(1, "Could not create .venv. Install Python's venv support and rerun setup.\n")
    try:
        compatible = _run(PYTHON, "-c", VERSION_CHECK) == 0
    except OSError:
        compatible = False
    if not compatible:
        parser.exit(1, "The project environment cannot run Python 3.11 or newer. Move .venv out of this folder and rerun setup.\n")

    print("2. Install and check the dashboard dependencies", flush=True)
    install_failed = _run(PYTHON, "-m", "pip", "install", "--disable-pip-version-check", "-r", "requirements.txt")
    if install_failed or _run(PYTHON, "-m", "pip", "check"):
        parser.exit(1, "Dependency setup failed. Review the output and rerun setup.\n")

    if args.demo:
        print("3. Use a temporary demo account with fictional data", flush=True)
    else:
        print("3. Set up your local owner account", flush=True)
        if setup_status := _run(PYTHON, "dashboard.py", "--setup"):
            return setup_status

    if args.no_launch:
        print("Setup finished. Use the start command in the README when you are ready.", flush=True)
        return 0

    print(f"4. Start the dashboard at http://127.0.0.1:{args.port}", flush=True)
    arguments = ["dashboard.py", "--port", str(args.port)]
    if args.demo:
        arguments.append("--demo")
    if args.no_browser:
        arguments.append("--no-browser")
    try:
        return _run(PYTHON, *arguments)
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
