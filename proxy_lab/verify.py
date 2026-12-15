"""Go proxy -> controlled loopback upstream. Never opens a production endpoint."""

import argparse
import contextlib
import hashlib
import http.client
import http.server
import json
import os
import shutil
import socket
import subprocess
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SRC = ROOT.parent / "codex-proxy-go"
EVIDENCE = ROOT / "evidence/proxy.json"
ROUTE = "/v1/responses"
MODEL = "gpt-6.3-astra"
MARKS = ("OPAL-47", "RCPT-9N2", "blue-63", "S5-WAIT")
ERROR = {
    "type": "invalid_request_error",
    "code": "session_turn_limit_exceeded",
    "message": "Controlled test: history reached 100 model turns.",
}


def encode(x):
    return json.dumps(x, ensure_ascii=False, separators=(",", ":")).encode()


def runs(items):
    """Independent reimplementation for the test server, not a production limit claim."""
    total, active = 0, False
    for obj in items:
        role, kind = obj.get("role"), obj.get("type", "")
        if (
            kind in {"reasoning", "function_call", "custom_tool_call"}
            or kind in {"", "message"}
            and role == "assistant"
        ):
            total += not active
            active = True
        elif role in {"user", "system", "developer"} or kind in {
            "function_call_output",
            "custom_tool_call_output",
        }:
            active = False
    return total


def msg(role, text):
    kind = "output_text" if role == "assistant" else "input_text"
    return {"type": "message", "role": role, "content": [{"type": kind, "text": text}]}


def pair(cid, out, custom=False):
    kind = "custom_tool_call" if custom else "function_call"
    return (
        {
            "type": kind,
            "name": "lookup",
            "call_id": cid,
            "input" if custom else "arguments": "{}",
        },
        {"type": kind + "_output", "call_id": cid, "output": out},
    )


def history(n, pad=0, target_items=None):
    items = [msg("developer", "constraints")]
    for i in range(n):
        items.append(msg("user", MARKS[0] if not i else "q"))
        if i == 1:
            items.extend(pair("early", MARKS[1] + "Z" * pad + "|end|"))
        elif i == n // 2:
            items.extend(pair("middle", MARKS[2], custom=True))
        elif i == n - 2:
            items.extend(pair("late", MARKS[3]))
        else:
            items.append(msg("assistant", "a"))
    if target_items is not None:
        items.extend([msg("user", "earlier")] * (target_items - len(items) - 1))
    return items + [msg("user", "summarize archived records only")]


def delayed(index):
    items = history(105)
    # A call is issued alongside one assistant item. Its result arrives near the end.
    call, output = pair("deferred", "job checked")
    pt = [i for i, item in enumerate(items) if item.get("role") == "user"][index]
    items.insert(pt + 1, call)
    items.insert(-1, output)
    assert runs(items) == 105
    return items


def inspect(items):
    body = encode(items)
    pending = set()
    matched = 0
    for item in items:
        cid = item.get("call_id")
        if item["type"] in ("function_call", "custom_tool_call"):
            assert cid and cid not in pending
            pending.add(cid)
        if item["type"] in ("function_call_output", "custom_tool_call_output"):
            assert cid in pending, "orphaned structured output"
            pending.remove(cid)
            matched += 1
    assert not pending, "orphaned structured call"
    return {
        "runs": runs(items),
        "items": len(items),
        "bytes": len(body),
        "pairs": matched,
        "blocks": body.count("[历史块 ".encode()),
        "markers": [body.count(mark.encode()) for mark in MARKS],
    }


def sse(*events):
    return b"".join(b"data: " + encode(evt) + b"\n\n" for evt in events)


class Mock(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        state = self.server
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        items = payload["input"]
        snap = inspect(items)
        window = self.headers.get("X-Session-Id")
        if window not in state.windows:
            state.windows.append(window)
        snap["window"] = state.windows.index(window) + 1 if window else 0
        assert self.path == state.route and payload["model"] == MODEL
        assert snap["markers"] == state.expected["markers"]
        for obj in state.original:
            if obj.get("role") in ("system", "developer"):
                assert obj in items, "developer/system role changed"
            if obj["type"] in ("function_call", "custom_tool_call"):
                # Both call and output must occur once, either as structured items or as text.
                cid = obj["call_id"]
                calls = [o for o in items if o.get("call_id") == cid]
                refs = encode(items).count(("call_id=" + cid + "）").encode())
                assert (len(calls), refs) in ((0, 2), (2, 0)), "duplicated or lost pair"
        if state.long:
            assert b"Z" * state.long + b"|end|" in encode(items)
        if state.route.endswith("/compact"):
            assert items == state.original
        status, content_type = 200, "application/json"
        # Artificial errors after the server has produced content test replay safety.
        if state.fault and not state.trace:
            failure = {"type": "response.failed", "response": {"error": ERROR}}
            first = {
                "tool": {
                    "type": "response.output_item.done",
                    "item": pair("new_call", "")[0],
                },
                "arguments": {
                    "type": "response.function_call_arguments.delta",
                    "delta": "{}",
                },
                "text": {"type": "response.output_text.delta", "delta": "partial"},
                "before": {"type": "response.created", "response": {"id": "local"}},
            }[state.fault]
            response = sse(first, failure)
            content_type = "text/event-stream"
            snap["fault"] = state.fault
        elif snap["runs"] >= 100:
            status, response = 400, encode({"error": ERROR})
        elif self.path.endswith("/compact"):
            response = encode({"object": "response.compaction", "output": []})
        else:
            content_type = "text/event-stream"
            response = sse(
                {"type": "response.output_text.delta", "delta": "ok"},
                {
                    "type": "response.completed",
                    "response": {
                        "id": "test",
                        "status": "completed",
                        "output": [msg("assistant", "ok")],
                    },
                },
            )
        state.trace.append(dict(snap, http=status))
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(response)))
        self.end_headers()
        self.wfile.write(response)


@contextlib.contextmanager
def proxy(folder, port, proactive=True):
    with socket.socket() as tmp:
        tmp.bind(("127.0.0.1", 0))
        local = tmp.getsockname()[1]
    cfg = folder / "config.yaml"
    cfg.write_text(
        f'upstream: "http://127.0.0.1:{port}"\nlisten_host: "127.0.0.1"\n'
        f'listen_port: {local}\nkey_file: ""\nkey: "fixture-only"\n'
        + ("" if proactive else "proactive_merge_runs: 0\nproactive_merge_items: 0\n")
    )
    proc = subprocess.Popen(
        [folder / "proxy", "--config", cfg],
        cwd=folder,
        env={},
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(100):
            if proc.poll() is not None:
                raise RuntimeError("Local proxy exited at startup")
            try:
                with socket.create_connection(("127.0.0.1", local), timeout=1):
                    break
            except OSError:
                time.sleep(0.03)
        else:
            raise TimeoutError("Local proxy did not start")
        yield local
    finally:
        proc.terminate()
        proc.wait(timeout=5)


def run(server, directory):
    rows = []

    def case(
        label,
        n,
        expected,
        *,
        items=None,
        compact=False,
        fault=None,
        pad=0,
        client=200,
        direct=False,
        sid=None,
        stream=True,
    ):
        original = items if items is not None else history(n, pad)
        server.route = ROUTE + ("/compact" if compact else "")
        server.fault, server.trace, server.original, server.long = (
            fault,
            [],
            original,
            pad,
        )
        server.expected = inspect(original)
        assert server.expected["runs"] == n
        payload = {
            "model": MODEL,
            "reasoning": {"effort": "max"},
            "input": original,
            "client_metadata": {"session_id": sid or label},
        }
        if not compact:
            payload["stream"] = stream
        conn = http.client.HTTPConnection(
            "127.0.0.1", server.server_port if direct else port, timeout=10
        )
        try:
            conn.request(
                "POST",
                server.route,
                body=encode(payload),
                headers={"Content-Type": "application/json"},
            )
            resp = conn.getresponse()
            body = resp.read()
        finally:
            conn.close()
        got = [(t["runs"], t["http"]) for t in server.trace]
        assert got == expected, (label, got, expected)
        assert resp.status == client, (label, resp.status, client)
        types = [
            json.loads(l[5:])["type"]
            for l in body.splitlines()
            if l.startswith(b"data: {")
        ]
        if fault and fault != "before":
            assert "response.completed" not in types
            if stream:
                assert types.count("error") == 1
                if fault == "tool":
                    assert types.count("response.output_item.done") == 1
                if fault == "arguments":
                    assert types.count("response.function_call_arguments.delta") == 1
        elif not compact and stream and client == 200:
            assert types.count("response.completed") == 1, label
        elif client == 400:
            assert ERROR["code"].encode() in body
        row = {
            "case": label,
            "input": server.expected,
            "attempts": server.trace,
            "path": server.route,
            "client_http": resp.status,
            "events": types,
        }
        rows.append(row)
        return row

    with proxy(directory, server.server_port) as port:
        for n in (89, 90, 91, 99, 100, 105):
            exit_runs = 30 if n > 90 else n
            case(f"default-{n}", n, [(exit_runs, 200)])
            status = 400 if n >= 100 else 200
            case(f"compact-{n}", n, [(n, status)], compact=True, client=status)
            case(f"direct-mock-{n}", n, [(n, status)], direct=True, client=status)
        for size in (600, 601):
            row = case(
                f"items-{size}",
                40,
                [(40 if size == 600 else 30, 200)],
                items=history(40, target_items=size),
            )
            assert row["input"]["items"] == size
        case("single-huge-result", 105, [(30, 200)], pad=1024 * 1024)
        case("one-result-few-runs", 8, [(8, 200)], pad=1024 * 1024)
        case("delayed-65", 105, [(40, 200)], items=delayed(65))
        case("delayed-3", 105, [(102, 400), (102, 400)], items=delayed(3), client=400)
        case("sse-pre-output", 90, [(90, 200), (30, 200)], fault="before")
        for fault in ("tool", "text", "arguments"):
            case(f"sse-after-{fault}", 90, [(90, 200)], fault=fault)
        case(
            "nonstream-after-tool",
            90,
            [(90, 200)],
            fault="tool",
            stream=False,
            client=502,
        )

        # Recreate the recorded input shapes from the fixed synthetic prefix; no raw
        # rollout or model output is transmitted. All observations below are local.
        for label, n in (("early", 90), ("late", 105)):
            for mode, count in (
                ("summary", 2 * n + 5),
                ("answer", 98 if n == 90 else 221),
            ):
                if mode == "summary":
                    items = history(n)
                elif n == 90:
                    items = [msg("developer", "settings") for _ in range(5)]
                    items.extend(msg("user", "q") for _ in range(91))
                    items.extend([msg("user", " ".join(MARKS)), msg("user", "ask")])
                else:
                    items = history(n)[:-1] + [msg("developer", "x") for _ in range(4)]
                    items.extend(
                        [msg("user", "cwd"), msg("user", "new"), msg("user", "ask")]
                    )
                expected = 0 if n == 90 and mode == "answer" else n
                assert len(items) == count
                case(
                    f"shape-{label}-{mode}",
                    expected,
                    [(30 if expected > 90 else expected, 200)],
                    sid=label,
                    items=items,
                )

        # Window accounting is independent of the number of historical runs.
        by_window = []
        for index in range(1, 103):
            n = 90 if index == 80 else 0 if index == 81 else 8
            items = history(n) if n else [msg("user", "summary")]
            row = case("window", n, [(n, 200)], items=items, sid="window-test")
            by_window.append(row["attempts"][0]["window"])
            if index in (1, 79, 80, 81, 82, 100, 102):
                row["case"] += f"-{index}"
            else:
                rows.pop()
        assert by_window[:80] == [by_window[0]] * 80
        assert by_window[80:] == [by_window[80]] * 22 and by_window[0] != by_window[80]
    with proxy(directory, server.server_port, proactive=False) as port:
        for n in (99, 100, 105):
            case(f"reactive-{n}", n, [(n, 400), (30, 200)] if n >= 100 else [(n, 200)])
    return rows


def check_snapshot(result):
    """Recheck all published checkpoints without compiling a binary or opening sockets."""
    rows = {row["case"]: row for row in result["records"]}
    assert len(rows) == len(result["records"]) == 43
    assert result["mock_reject_at"] == 100
    assert (
        result["window_probe_records"] == 7 and result["window_probe_requests"] == 102
    )

    def attempts(label, incoming, expected, client=200):
        row = rows[label]
        assert row["input"]["runs"] == incoming, label
        assert [(x["runs"], x["http"]) for x in row["attempts"]] == expected, label
        assert row["client_http"] == client, label
        assert row["path"] == ROUTE + (
            "/compact" if label.startswith("compact-") else ""
        ), label

    for row in rows.values():
        for attempt in row["attempts"]:
            assert attempt["markers"] == row["input"]["markers"], row["case"]
    for n in (89, 90, 91, 99, 100, 105):
        label = f"default-{n}"
        attempts(label, n, [(30 if n > 90 else n, 200)])
        assert rows[label]["events"].count("response.completed") == 1
        assert rows[label]["input"]["markers"] == [1, 1, 1, 1]
        assert rows[label]["attempts"][0]["pairs"] == (1 if n > 90 else 3)
        status = 400 if n >= 100 else 200
        for prefix in ("compact", "direct-mock"):
            attempts(f"{prefix}-{n}", n, [(n, status)], status)
        if n >= 99:
            attempts(
                f"reactive-{n}", n, [(99, 200)] if n == 99 else [(n, 400), (30, 200)]
            )
    for size in (600, 601):
        label = f"items-{size}"
        attempts(label, 40, [(40 if size == 600 else 30, 200)])
        assert rows[label]["input"]["items"] == size
    attempts("single-huge-result", 105, [(30, 200)])
    attempts("one-result-few-runs", 8, [(8, 200)])
    for label in ("single-huge-result", "one-result-few-runs"):
        assert rows[label]["attempts"][0]["bytes"] > 1024**2
    attempts("delayed-65", 105, [(40, 200)])
    attempts("delayed-3", 105, [(102, 400), (102, 400)], 400)
    attempts("sse-pre-output", 90, [(90, 200), (30, 200)])
    assert rows["sse-pre-output"]["events"].count("response.completed") == 1
    for kind, first in (
        ("tool", "response.output_item.done"),
        ("text", "response.output_text.delta"),
        ("arguments", "response.function_call_arguments.delta"),
    ):
        label = "sse-after-" + kind
        attempts(label, 90, [(90, 200)])
        assert rows[label]["events"] == [first, "error"]
    attempts("nonstream-after-tool", 90, [(90, 200)], 502)
    for sample, n, expected, size in (
        ("early-summary", 90, 90, 185),
        ("early-answer", 0, 0, 98),
        ("late-summary", 105, 30, 215),
        ("late-answer", 105, 30, 221),
    ):
        label = "shape-" + sample
        attempts(label, n, [(expected, 200)])
        assert rows[label]["input"]["items"] == size
    groups = [set(), set()]
    for index in (1, 79, 80, 81, 82, 100, 102):
        label = f"window-{index}"
        n = 90 if index == 80 else 0 if index == 81 else 8
        attempts(label, n, [(n, 200)])
        groups[index > 80].add(rows[label]["attempts"][0]["window"])
    assert groups[0] != groups[1] and all(
        len(group) == 1 and 0 not in group for group in groups
    )
    print(f"{len(rows)} saved checkpoints verified. Source SHA-256 {result['sha256']}")


def main():
    if not __debug__:
        raise SystemExit(
            "This verification uses assertions. Run without -O or PYTHONOPTIMIZE."
        )
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--source",
        type=Path,
        default=DEFAULT_SRC,
        help="codex-proxy-go source directory",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="check saved JSON only, no network or build",
    )
    parser.add_argument(
        "--output", type=Path, default=EVIDENCE, help="snapshot JSON to write or check"
    )
    args = parser.parse_args()
    if args.check:
        check_snapshot(json.loads(args.output.read_text(encoding="utf-8")))
        return
    with tempfile.TemporaryDirectory() as temp:
        folder = Path(temp)
        for src in ("main.go", "go.mod"):
            shutil.copyfile(args.source / src, folder / src)
        env = dict(os.environ, GOWORK="off", GOPROXY="off", GOTOOLCHAIN="local")
        subprocess.run(
            ["go", "build", "-o", "proxy", "."], cwd=folder, env=env, check=True
        )
        with http.server.HTTPServer(("127.0.0.1", 0), Mock) as server:
            server.windows = []
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                rows = run(server, folder)
            finally:
                server.shutdown()
                thread.join()
        result = {
            "sha256": hashlib.sha256((folder / "main.go").read_bytes()).hexdigest(),
            "source": "codex-proxy-go/main.go",
            "mock_reject_at": 100,
            "window_probe_requests": 102,
            "window_probe_records": 7,
            "records": rows,
        }
    check_snapshot(result)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    main()
