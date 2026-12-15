"""Optional Windows-only, headless, single-use Codex app-server echo probe.

Takes a fresh evidence JSONL path and a dedicated, keyless profile as arguments.
Never logs model text or RPC errors verbatim. Existing evidence stops the probe.
"""

import datetime
import json
import os
import queue
import re
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
from pathlib import Path

BASE = Path.home() / ".codex-auto-continue"
CLI = BASE / "cli-0.177.4/bin/codex.exe"
MODEL = "gpt-6.3-astra"
ECHO = "ASTRA-OK-73"


def now():
    return datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds")


def probe(profile, report):
    cfg = tomllib.loads(profile.read_text(encoding="utf-8"))
    provider = cfg["model_providers"]["xingchi"]
    if not (
        provider["base_url"] == "https://api.xingchiapi.com/v1"
        and provider["env_key"] == "OPENAI_API_KEY"
        and cfg["model"] == MODEL
        and cfg["model_reasoning_effort"] == "max"
        and os.getenv("OPENAI_API_KEY")
    ):
        raise RuntimeError(
            "Verify the dedicated endpoint profile and its configured environment"
        )
    with (
        report.open("x", encoding="utf-8") as log,
        tempfile.TemporaryDirectory(dir=BASE) as tmp,
    ):

        def note(event, **fields):
            row = json.dumps(dict(ts=now(), event=event, **fields))
            print(row, file=log, flush=True)
            print(row, flush=True)

        note(
            "prepare",
            model=MODEL,
            effort="max",
            endpoint=provider["base_url"],
            retries=0,
            ephemeral=True,
        )
        home = Path(tmp) / "home"
        cwd = Path(tmp) / "empty"
        home.mkdir()
        cwd.mkdir()
        (home / "config.toml").write_text(
            profile.read_text(encoding="utf-8").replace(
                "[features]",
                "[features]\nshell_tool = false\nshell_snapshot = false\nmulti_agent = false",
            ),
            encoding="utf-8",
        )
        env = dict(os.environ, CODEX_HOME=str(home))
        proc = subprocess.Popen(
            [str(CLI), "app-server", "--stdio"],
            cwd=cwd,
            env=env,
            creationflags=subprocess.CREATE_NO_WINDOW,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
        lines = queue.Queue()

        def pump():
            for line in proc.stdout:
                lines.put(line)
            lines.put(None)

        threading.Thread(target=pump, daemon=True).start()
        end = time.monotonic() + 160

        def send(method, params, seq=None):
            request = {"method": method, "params": params}
            if seq is not None:
                request["id"] = seq
            proc.stdin.write(json.dumps(request).encode() + b"\n")
            proc.stdin.flush()

        def error_code(err):
            match = re.search(r"\b([45]\d\d)\b", str(err))
            return int(match.group()) if match else None

        def receive():
            line = lines.get(timeout=max(0, end - time.monotonic()))
            if not line:
                raise ConnectionError()
            msg = json.loads(line)
            if "method" in msg and "id" in msg:
                raise RuntimeError("Unexpected interactive request")
            if "error" in msg or msg.get("method") == "error":
                note("rpc_error", http_status=error_code(msg))
                raise RuntimeError("RPC error")
            return msg

        def result(seq):
            while True:
                m = receive()
                if m.get("id") == seq:
                    return m["result"]

        try:
            send(
                "initialize",
                {
                    "clientInfo": {
                        "name": "codex_auto_continue_probe",
                        "version": "1.0.0",
                    },
                    "capabilities": {"experimentalApi": True},
                },
                1,
            )
            result(1)
            send("initialized", {})
            send(
                "thread/start",
                {
                    "cwd": str(cwd),
                    "model": MODEL,
                    "modelProvider": "xingchi",
                    "allowProviderModelFallback": False,
                    "approvalPolicy": "never",
                    "sandbox": "read-only",
                    "ephemeral": True,
                },
                2,
            )
            r = result(2)
            tid = r["thread"]["id"]
            if (r["model"], r["modelProvider"], r["reasoningEffort"]) != (
                MODEL,
                "xingchi",
                "max",
            ):
                raise RuntimeError("Thread settings mismatch")
            note("thread_ok", model=r["model"], effort=r["reasoningEffort"])
            note("submitting_once")
            send(
                "turn/start",
                {
                    "threadId": tid,
                    "model": MODEL,
                    "effort": "max",
                    "input": [
                        {
                            "type": "text",
                            "text": "只回复 " + ECHO + "，不要使用工具或访问文件。",
                        }
                    ],
                },
                3,
            )
            turn = result(3)["turn"]["id"]
            tools = 0
            answer = None
            while True:
                m = receive()
                method = m.get("method")
                p = m.get("params") or {}
                if p.get("threadId") != tid:
                    continue
                if method == "item/completed" and p["turnId"] == turn:
                    item = p["item"]
                    if item["type"] == "agentMessage":
                        answer = item["text"].strip()
                    elif item["type"] not in ("userMessage", "reasoning", "plan"):
                        tools += 1
                if method == "thread/tokenUsage/updated":
                    stats = p["tokenUsage"]["last"]
                    note(
                        "usage",
                        input_tokens=stats["inputTokens"],
                        output_tokens=stats["outputTokens"],
                    )
                if method == "turn/completed" and p["turn"]["id"] == turn:
                    ok = (
                        p["turn"]["status"] == "completed"
                        and answer == ECHO
                        and not tools
                        and not p["turn"].get("error")
                    )
                    note(
                        "terminal",
                        status=p["turn"]["status"],
                        exact_echo=answer == ECHO,
                        tools=tools,
                        passed=ok,
                        http_status=error_code(p["turn"].get("error")),
                    )
                    return ok
        except (
            KeyError,
            ValueError,
            OSError,
            RuntimeError,
            queue.Empty,
            TypeError,
        ) as e:
            note("failed", kind=type(e).__name__)
            return False
        finally:
            proc.stdin.close()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.terminate()
                proc.wait(timeout=5)


if __name__ == "__main__":
    if os.name != "nt":
        raise SystemExit("Use Windows")
    raise SystemExit(0 if probe(Path(sys.argv[1]), Path(sys.argv[2])) else 1)
