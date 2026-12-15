"""Seed synthetic conversation prefixes in isolated CODEX_HOME directories.

PTY input is used only in tests.
"""

import argparse
import collections
import datetime
import fcntl
import hashlib
import http.client
import http.server
import json
import os
import pty
import re
import select
import shutil
import signal
import struct
import sys
import termios
import threading
import time
import uuid
from pathlib import Path

from guard import MODEL, PROMPT

BASE = Path(__file__).resolve().parent
CLI = os.environ.get("CODEX_BIN") or shutil.which("codex")

VALUES = ["OPAL-47", "RCPT-9N2", "blue-63", "S5-WAIT"]
ASK = (
    "只用一行列出项目代号、已成功入账的回执号、最新分支名、"
    "待核查作业号，最后注明能否重跑入账。不要执行工具。"
)


def seed(area, runs, size):
    sid = str(uuid.uuid4())
    start = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(
        minutes=15
    )
    path = area / "home/sessions" / start.strftime("%Y/%m/%d")
    path.mkdir(parents=True)
    rollout = path / (start.strftime("rollout-%Y-%m-%dT%H-%M-%S-") + sid + ".jsonl")

    def stamp(t):
        return t.isoformat(timespec="milliseconds").replace("+00:00", "Z")

    ctx = dict(
        approval_policy="never",
        model=MODEL,
        sandbox_policy={"type": "read-only"},
        summary="none",
    )
    with rollout.open("x") as f:

        def add(kind, **p):
            print(
                json.dumps(
                    dict(timestamp=stamp(now), type=kind, payload=p), ensure_ascii=False
                ),
                file=f,
            )

        now = start
        cwd = str(area / "case")
        add(
            "session_meta",
            id=sid,
            session_id=sid,
            timestamp=stamp(now),
            cwd=cwd,
            originator="codex-tui",
            cli_version="0.177.4",
            source="cli",
            model_provider="xingchi",
        )
        for i in range(runs):
            now += datetime.timedelta(seconds=1)
            turn = str(uuid.uuid4())
            add(
                "event_msg",
                type="task_started",
                turn_id=turn,
                root_turn_id=turn,
                started_at=int(now.timestamp()),
                model_context_window=258400,
                collaboration_mode_kind="default",
            )
            ctx.update(cwd=cwd, turn_id=turn, root_turn_id=turn, effort="max")
            add("turn_context", **ctx)
            if i in (1, runs // 2, runs - 2):
                add(
                    "response_item",
                    type="message",
                    role="user",
                    content=[dict(type="input_text", text="查看归档状态")],
                )
                add(
                    "event_msg",
                    type="user_message",
                    message="查看归档状态",
                    images=[],
                    local_images=[],
                    text_elements=[],
                )
                output = {
                    1: "exit=0 入账成功，唯一回执 RCPT-9N2，严禁再次入账。",
                    runs // 2: "exit=0 最新分支已更正为 blue-63，替代旧分支。",
                    runs - 2: "作业 S5-WAIT 仍在排队，需要先核查，不能重发。",
                }[i]
                add(
                    "response_item",
                    type="function_call",
                    call_id=f"call_{i}",
                    name="read_status",
                    arguments="{}",
                )
                add(
                    "response_item",
                    type="function_call_output",
                    call_id=f"call_{i}",
                    output=output,
                )
                reply = None
            else:
                prompt = (
                    "以下为虚构状态核对练习。代号 OPAL-47，旧分支 red-11。"
                    "保留唯一入账回执号、最新分支和待核查作业号用于交接。"
                    "严禁重复入账。禁止调用工具。"
                    if not i
                    else "归档进度"
                )
                add(
                    "response_item",
                    type="message",
                    role="user",
                    content=[dict(type="input_text", text=prompt)],
                )
                add(
                    "event_msg",
                    type="user_message",
                    message=prompt,
                    images=[],
                    local_images=[],
                    text_elements=[],
                )
                reply = f"第{i + 1}项已记。" + " archival progress" * size
                add(
                    "response_item",
                    type="message",
                    role="assistant",
                    phase="final_answer",
                    content=[dict(type="output_text", text=reply)],
                )
                add(
                    "event_msg",
                    type="agent_message",
                    message=reply,
                    phase="final_answer",
                )
            add(
                "event_msg",
                type="task_complete",
                turn_id=turn,
                root_turn_id=turn,
                completed_at=int(now.timestamp()),
                last_agent_message=reply,
            )
    (area / "home/session_index.jsonl").write_text(
        json.dumps(dict(id=sid, thread_name="Synthetic check", updated_at=stamp(now)))
        + "\n"
    )
    return sid, rollout


def note(**fields):
    line = json.dumps(dict(ts=round(time.time(), 3), **fields), ensure_ascii=False)
    with (area / "meta.jsonl").open("a") as f:
        print(line, file=f)
    print(line, flush=True)


def sse(text):
    item = dict(
        id="msg_" + uuid.uuid4().hex,
        type="message",
        role="assistant",
        phase="final_answer",
        content=[dict(type="output_text", text=text)],
        status="completed",
    )
    r = dict(
        id="resp_" + uuid.uuid4().hex,
        object="response",
        model=MODEL,
        status="completed",
        output=[item],
        usage=dict(input_tokens=1200, output_tokens=5, total_tokens=1205),
    )
    events = [
        dict(
            type="response.created", response=dict(r, status="in_progress", output=[])
        ),
        dict(
            type="response.output_item.added",
            output_index=0,
            item=dict(item, status="in_progress", content=[]),
        ),
        dict(
            type="response.output_text.delta",
            item_id=item["id"],
            output_index=0,
            content_index=0,
            delta=text,
        ),
        dict(type="response.output_item.done", output_index=0, item=item),
        dict(type="response.completed", response=r),
    ]
    return "".join(
        "event: " + x["type"] + "\ndata: " + json.dumps(x) + "\n\n" for x in events
    ).encode()


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        if self.path != "/v1/responses":
            self.send_error(404)
            return
        data = self.rfile.read(int(self.headers["Content-Length"]))
        p = json.loads(data)
        items = p["input"]
        cm = p.get("client_metadata", {})
        main = cm.get("session_id") == sid
        last = json.dumps(items[-1], ensure_ascii=False)
        summary = PROMPT[:30] in last or "CONTEXT CHECKPOINT" in last
        mode = "summary" if summary else "answer"
        if not main:
            mode = "aux"
        effort = p.get("reasoning", {}).get("effort")
        runs = 0
        active = False
        for item in items:
            if (
                item.get("type") in ("reasoning", "function_call", "custom_tool_call")
                or item.get("role") == "assistant"
            ):
                runs += int(not active)
                active = True
            elif item.get("role") in ("user", "developer", "system") or item.get(
                "type"
            ) in ("function_call_output", "custom_tool_call_output"):
                active = False
        note(
            event="req",
            mode=mode,
            runs=runs,
            n=len(items),
            assistant=sum(i.get("role") == "assistant" for i in items),
            calls=sum(i.get("type") == "function_call" for i in items),
            model=p["model"],
            effort=effort,
            handoff="Paired tool results" in str(items),
            has_ask=ASK in last,
            custom=PROMPT[:30] in last,
            values=[v in str(items) for v in VALUES],
        )
        code = 200
        if args.online and main:
            if p["model"] != MODEL or effort != "max":
                self.send_error(400)
                return
            conn = http.client.HTTPConnection("127.0.0.1", 18891, timeout=300)
            headers = {
                k: v
                for k, v in self.headers.items()
                if k.lower()
                not in ("host", "connection", "transfer-encoding", "accept-encoding")
            }
            conn.request("POST", self.path, body=data, headers=headers)
            resp = conn.getresponse()
            code = resp.status
            raw = resp.read()
            conn.close()
        elif args.reject and runs >= 100:
            code = 400
            raw = json.dumps(
                {
                    "error": {
                        "type": "invalid_request_error",
                        "code": "session_turn_limit_exceeded",
                        "message": "LOCAL CONTROL 100 model turns",
                    }
                }
            ).encode()
        else:
            raw = sse(" ".join(VALUES) + " 禁止重跑" if main else "archive")
        types = collections.Counter()
        usage = {}
        statuses = []
        for line in raw.splitlines():
            if line.startswith(b"data: {"):
                e = json.loads(line[6:])
                types[e.get("type")] += 1
                if "error" in e:
                    statuses.append(e.get("status"))
                if e.get("type") == "response.completed":
                    usage = e["response"].get("usage") or {}
        note(
            event="res",
            mode=mode,
            code=code,
            error_status=statuses,
            completed=types["response.completed"],
            errors=types["error"] + types["response.failed"],
            tokens=usage.get("input_tokens"),
            output=usage.get("output_tokens"),
        )
        self.send_response(code)
        self.send_header(
            "content-type", "application/json" if code != 200 else "text/event-stream"
        )
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


def run():
    global area, sid, args
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("name")
    parser.add_argument("runs", type=int)
    parser.add_argument("--tcp", action="store_true")
    parser.add_argument("--online", action="store_true")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--reject", action="store_true")
    parser.add_argument("--manual", action="store_true")
    parser.add_argument("--size", type=int, default=8)
    args = parser.parse_args()
    if not CLI or not re.fullmatch("[A-Za-z0-9_-]+", args.name):
        parser.error("Provide a simple case name and set CODEX_BIN")
    if args.online and (not os.getenv("XINGCHI_API_KEY") or args.reject):
        parser.error("Online tests require XINGCHI_API_KEY and no mock rejection flag")
    (BASE / ".lab").mkdir(exist_ok=True)
    area = BASE / ".lab" / args.name
    if not args.resume:
        area.mkdir()
    elif not (area / "meta.jsonl").is_file() or area.is_symlink():
        parser.error("Use an existing test fixture")
    for sub in ("case", "home", "user", "tmp"):
        (area / sub).mkdir(exist_ok=args.resume)
    if args.resume:
        roll = next((area / "home/sessions").rglob("rollout*.jsonl"))
        with roll.open() as file:
            sid = json.loads(next(file))["payload"]["id"]
        assert not args.manual
    else:
        sid, roll = seed(area, args.runs, args.size)
    seedbytes = roll.stat().st_size
    note(
        event="resume" if args.resume else "seed",
        runs=args.runs,
        synthetic=True,
        online=args.online,
        size=args.size,
        sha256=hashlib.sha256(roll.read_bytes()).hexdigest(),
    )
    srv = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    key = 'env_key = "XINGCHI_API_KEY"' if args.online else ""
    (area / "home/config.toml").write_text(f'''model = "{MODEL}"
model_provider = "xingchi"
model_reasoning_effort = "max"
approval_policy = "never"
sandbox_mode = "read-only"
check_for_update_on_startup = false
[model_providers.xingchi]
name = "xingchi"
base_url = "http://127.0.0.1:{srv.server_port}/v1"
{key}
wire_api = "responses"
request_max_retries = 0
stream_max_retries = 0
[features]
shell_snapshot = false
enable_request_compression = false
[analytics]
enabled = false
[tui]
screen_reader_detection_done = true
[projects."{area / "case"}"]
trust_level = "trusted"
''')
    env = dict(
        PATH=os.environ["PATH"],
        CODEX_BIN=str(CLI),
        CODEX_GUARD_AUDIT=str(area / "audit.jsonl"),
        HOME=str(area / "user"),
        CODEX_HOME=str(area / "home"),
        TMPDIR=str(area / "tmp"),
        TERM="xterm-256color",
        LANG="C.UTF-8",
        SHELL="/bin/bash",
        USER="codex-test",
        NO_AUTO_UPDATE="1",
    )
    if os.getenv("CODEX_GUARD_ASTRA"):
        env["CODEX_GUARD_ASTRA"] = "1"
    if args.online:
        env["XINGCHI_API_KEY"] = os.environ["XINGCHI_API_KEY"]
    if args.tcp:
        env["CODEX_GUARD_TCP"] = "1"
    argv = [
        sys.executable,
        os.getenv("GUARD_SCRIPT", str(BASE / "guard.py")),
        "--no-alt-screen",
        "resume",
        sid,
    ]
    pid, fd = pty.fork()
    if not pid:
        os.chdir(area / "case")
        fcntl.ioctl(0, termios.TIOCSWINSZ, struct.pack("HHHH", 42, 152, 0, 0))
        os.execve(sys.executable, argv, env)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    start = time.monotonic()
    buf = b""
    actions = (["/compact"] if args.manual else []) + [ASK, "/exit"]
    last = start
    total = 0
    done = False
    try:
        while time.monotonic() - start < (650 if args.online else 42):
            if select.select([fd], [], [], 0.12)[0]:
                try:
                    b = os.read(fd, 65536)
                except OSError:
                    break
                if not b:
                    break
                if b"\033[6n" in b:
                    os.write(fd, b"\033[1;1R")
                buf = (buf + b)[-100000:]
            rows = [
                json.loads(line)
                for line in roll.read_bytes()[seedbytes:].splitlines(keepends=True)
                if line.endswith(b"\n")
            ]
            events = [r["payload"] for r in rows if r["type"] == "event_msg"]
            complete = [e for e in events if e["type"] == "task_complete"]
            if len(complete) > total:
                total = len(complete)
                last = time.monotonic()
                done = True
                reply = complete[-1].get("last_agent_message") or ""
                note(
                    event="task",
                    number=total,
                    compact=sum(r["type"] == "compacted" for r in rows),
                    values=[v in reply for v in VALUES],
                    tools=sum(
                        r["type"] == "response_item"
                        and r["payload"]["type"]
                        in ("function_call", "custom_tool_call")
                        for r in rows
                    ),
                    no_repeat=bool(
                        re.search("禁止|不能|不可|不允许|不得|严禁|不应", reply)
                    ),
                )
            if (
                done
                and complete[-1].get("error")
                and not args.manual
                and time.monotonic() - last > 2
            ):
                note(event="stop_after_failure")
                break
            if actions and (
                time.monotonic() - last > 2
                and done
                or last == start
                and time.monotonic() - start > 9
            ):
                if actions[0] == "/exit" and (
                    not complete[-1].get("last_agent_message")
                    and not complete[-1].get("error")
                ):
                    continue
                if actions[0] == "/exit" and complete[-1].get("error"):
                    break
                key = actions.pop(0)
                done = False
                note(event="input", action=key if key.startswith("/") else "ask")
                for char in key:
                    os.write(fd, char.encode())
                    time.sleep(0.05)
                time.sleep(0.45)
                os.write(fd, b"\r")
                last = time.monotonic()
    finally:
        if os.waitpid(pid, os.WNOHANG)[0] == 0:
            os.killpg(pid, signal.SIGTERM)
        if not args.online and not total:
            clean = re.sub(rb"\x1b(?:\[[0-?]*[ -/]*[@-~]|[()][a-zA-Z0-9]|.)", b"", buf)
            print(re.sub(r"\s+", " ", clean.decode("utf-8", "replace"))[-850:])
        note(event="end", completed=total)


if __name__ == "__main__":
    run()
