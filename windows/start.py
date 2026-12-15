"""Start the isolated direct profile from the user's existing terminal."""

import asyncio
import json
import os
import sys
import tomllib
from pathlib import Path
from urllib.parse import urlsplit

HOST = "api.xingchiapi.com"
BASE = Path(__file__).resolve().parent
CLI = BASE / "cli-0.177.4/bin/codex.exe"
HOME = BASE / "home"


def check_profile():
    if not CLI.is_file():
        raise SystemExit("Install the Windows CLI with setup_runtime.py.")
    if not os.environ.get("OPENAI_API_KEY"):
        raise SystemExit("The selected provider must supply OPENAI_API_KEY.")
    profile = tomllib.loads((HOME / "config.toml").read_text(encoding="utf-8-sig"))
    provider = profile["model_providers"][profile["model_provider"]]
    if (
        provider.get("base_url") != f"https://{HOST}/v1"
        or provider.get("env_key") != "OPENAI_API_KEY"
        or profile.get("model") != "gpt-6.3-astra"
        or profile.get("model_reasoning_effort") != "max"
    ):
        raise SystemExit("Check the isolated Astra profile.")
    # CC Switch may have changed the account after this terminal started.
    desktop = Path.home() / ".codex/config.toml"
    if (Path.home() / ".cc-switch").exists() and desktop.exists():
        cfg = tomllib.loads(desktop.read_text(encoding="utf-8-sig"))
        selected = cfg.get("model_providers", {}).get(cfg.get("model_provider"), {})
        endpoint = urlsplit(selected.get("base_url", ""))
        if endpoint.hostname != HOST or endpoint.scheme != "https":
            raise SystemExit(
                "CC Switch is not using Xingchi. Check the selected provider."
            )
        configured = selected.get("experimental_bearer_token")
        if configured and configured != os.environ["OPENAI_API_KEY"]:
            raise SystemExit(
                "The terminal and CC Switch have different provider credentials."
            )


def run():
    if os.name != "nt":
        raise SystemExit("Use the Windows launcher on Windows.")
    check_profile()
    os.environ.update(CODEX_HOME=str(HOME), CODEX_BIN=str(CLI))
    sys.path.insert(0, str(BASE))
    import guard

    if sys.argv[1:] == ["--check"]:
        import websockets

        print(
            json.dumps(
                {
                    "profile": "direct",
                    "model": guard.MODEL,
                    "runs": guard.LIMIT,
                    "websockets": websockets.__version__,
                    "network_requests": 0,
                }
            )
        )
        return 0
    return asyncio.run(guard.main(sys.argv[1:]))


if __name__ == "__main__":
    sys.exit(run())
