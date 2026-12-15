"""Install Codex and websockets under the current Windows user's dedicated directory."""

import base64
import hashlib
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
import venv
from pathlib import Path

VERSION = "0.177.4"
URL = f"https://registry.npmjs.org/@openai/codex/-/codex-{VERSION}-win32-x64.tgz"
SHA512 = "DYswDG//5F6E1/a5g16ymZV5lx5/zdhiY0tIMGqj2mYOD2/LO3/ymubqjP/HFdMfYv3Lx30mYrz8Fx/YscL+dg=="
BASE = Path.home() / ".codex-auto-continue"
BIN = BASE / f"cli-{VERSION}"
VENV = BASE / "venv"
PYTHON = VENV / "Scripts" / "python.exe"


def hidden(args, *, timeout=120):
    return subprocess.run(
        args,
        cwd=BASE,
        check=False,
        creationflags=subprocess.CREATE_NO_WINDOW,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=timeout,
    )


def install_cli():
    if not BIN.exists():
        with tempfile.TemporaryDirectory(dir=BASE) as tmp:
            archive = Path(tmp) / "codex.tgz"
            with (
                urllib.request.urlopen(URL, timeout=70) as resp,
                archive.open("xb") as out,
            ):
                shutil.copyfileobj(resp, out)
            with archive.open("rb") as inp:
                digest = hashlib.file_digest(inp, "sha512").digest()
            if digest != base64.b64decode(SHA512):
                raise RuntimeError("NPM package integrity mismatch")
            with tarfile.open(archive) as package:
                package.extractall(tmp, filter="data")
            target = Path(tmp) / "package" / "vendor" / "x86_64-pc-windows-msvc"
            if not (target / "bin" / "codex.exe").exists():
                raise RuntimeError("Unexpected package layout")
            target.rename(BIN)
            print("Codex package integrity OK", flush=True)
    result = hidden([BIN / "bin" / "codex.exe", "--version"])
    if result.returncode or result.stdout.strip() != f"codex-cli {VERSION}".encode():
        raise RuntimeError("CLI version mismatch")
    print(result.stdout.decode().strip(), flush=True)


def install_venv():
    if not PYTHON.exists():
        venv.EnvBuilder(with_pip=False).create(VENV)
    check = [PYTHON, "-I", "-c", "import websockets; print(websockets.__version__)"]
    result = hidden(check)
    if result.returncode or not 14 <= int(result.stdout.split(b".")[0]) < 17:
        result = hidden(
            [
                sys.executable,
                "-I",
                "-m",
                "pip",
                "--isolated",
                "--python",
                PYTHON,
                "install",
                "--disable-pip-version-check",
                "--only-binary=:all:",
                "websockets>=14,<17",
            ]
        )
        if result.returncode:
            raise RuntimeError("websockets installation failed")
        result = hidden(check)
    if result.returncode:
        raise RuntimeError("Unable to import websockets")
    print("websockets", result.stdout.decode().strip(), flush=True)


def main():
    if (
        os.name != "nt"
        or platform.machine().upper() not in ("AMD64", "X86_64")
        or sys.version_info < (3, 12)
    ):
        raise SystemExit("Use Windows x64 with Python 3.12 or later")
    BASE.mkdir(exist_ok=True)
    install_venv()
    install_cli()


if __name__ == "__main__":
    main()
