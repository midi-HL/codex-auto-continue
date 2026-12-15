"""Install a local release without editing the system PATH or the desktop client."""

import hashlib
import os
import sys
import tempfile
from pathlib import Path

import setup_runtime

FILES = {
    "guard.py": "guard.py",
    "history.py": "history.py",
    "windows/start.py": "start.py",
    "windows/codex-auto.cmd": "codex-auto.cmd",
    "windows/profile.toml": "home/config.toml",
}


def deploy(root, base):
    sources = {dst: (root / src).read_bytes() for src, dst in FILES.items()}
    for name, data in sources.items():
        if name.endswith(".py"):
            compile(data, name, "exec")
    # A modified profile can contain credentials. Never back it up or overwrite it.
    config = base / "home/config.toml"
    if config.exists() and config.read_bytes().replace(b"\r\n", b"\n") != sources[
        "home/config.toml"
    ].replace(b"\r\n", b"\n"):
        raise SystemExit("Local profile differs. Check it before upgrading.")
    for name, data in sources.items():
        target = base / name
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            existing = target.read_bytes()
            if existing == data or target == config:
                continue
            digest = hashlib.sha256(existing).hexdigest()[:16]
            backup = base / "backups" / digest / name
            backup.parent.mkdir(parents=True, exist_ok=True)
            if not backup.exists():
                backup.write_bytes(existing)
            if backup.read_bytes() != existing:
                raise SystemExit("Backup verification failed")
        with tempfile.NamedTemporaryFile(delete=False, dir=target.parent) as tmp:
            tmp.write(data)
        os.replace(tmp.name, target)
        if target.read_bytes() != data:
            raise SystemExit("Install verification failed")
        print("installed", name)


def main():
    if os.name != "nt" or sys.version_info < (3, 12):
        raise SystemExit("Use Windows x64 with Python 3.12 or later")
    setup_runtime.main()
    deploy(Path(__file__).resolve().parent.parent, setup_runtime.BASE)


if __name__ == "__main__":
    main()
