"""Incremental read-only tracking of the active Codex rollout window."""

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

CALL = ("function_call", "custom_tool_call")
RESULT = ("function_call_output", "custom_tool_call_output")
SAFE = re.compile(r"[A-Za-z0-9_.-]{1,100}")
RUNNING = re.compile(
    r"^(Process running with session ID|Script running with cell ID)[ \t]+([0-9]+)(?=[ \t]*$)",
    re.IGNORECASE | re.MULTILINE,
)
RUNNING_HINT = re.compile(
    r"^(?:Process running|Script running|Command still running)\b",
    re.IGNORECASE | re.MULTILINE,
)
EXIT = re.compile(
    r"^(?:Process exited with code |Exit code: |exit(?:_code)?[=: ]+)(-?\d+)\b",
    re.IGNORECASE | re.MULTILINE,
)
UNFINISHED = {
    "in_progress",
    "incomplete",
    "pending",
    "running",
    "queued",
    "requires_action",
}
AUTO_COMPACT_PROVIDER = "xingchi"


def provider_allows_auto_compact(thread_provider, rollout_provider):
    """Fail closed unless the thread and its rollout both name Xingchi."""
    return thread_provider == rollout_provider == AUTO_COMPACT_PROVIDER


def _poll_target(item):
    """Only a named poll with a matching numeric handle can finish a background job."""
    name = str(item.get("name", "")).removeprefix("functions.")
    key = {"write_stdin": "session_id", "wait": "cell_id"}.get(name)
    if not key:
        return None
    args = item.get("arguments")
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except ValueError:
            return None
    value = str(args.get(key)) if isinstance(args, dict) else ""
    return (key, value) if value.isdecimal() else None


def _header(output):
    # Do not interpret arbitrary command stdout as execution metadata.
    if isinstance(output, list):
        output = next(
            (b.get("text") for b in output if isinstance(b, dict) and b.get("text")), ""
        )
    if not isinstance(output, str):
        return ""
    text = output[:512].replace("\r\n", "\n")
    return text.split("Output:", 1)[0].strip()


@dataclass
class Window:
    runs: int = 0
    active: bool = False
    tokens: int = 0
    capacity: int = 0
    pending: set = field(default_factory=set)
    receipts: dict = field(default_factory=dict)
    uncertain: bool = False
    unsupported: bool = False
    jobs: dict = field(default_factory=dict)
    _calls: dict = field(default_factory=dict, repr=False)

    def item(self, obj):
        if isinstance(obj, str):
            self.active = False
            return
        if not isinstance(obj, dict):
            self.unsupported = True
            return
        kind, role = obj.get("type") or "", obj.get("role")
        # Keep these rules identical to classifyRunItem in codex-proxy-go.
        if kind in (*CALL, "reasoning") or (
            kind in ("", "message") and role == "assistant"
        ):
            self.runs += int(not self.active)
            self.active = True
        elif role in ("user", "system", "developer") or kind in RESULT:
            self.active = False
        if kind not in (*CALL, *RESULT):
            return
        cid = obj.get("call_id")
        if not isinstance(cid, str) or not cid.strip():
            self.uncertain = True
            return
        if kind in CALL:
            if cid in self.receipts:
                self.uncertain = True
                return
            self.pending.add(cid)
            self._calls[cid] = (kind, _poll_target(obj))
            name = obj.get("name")
            self.receipts[cid] = (name if isinstance(name, str) else "tool", "missing")
            return
        if cid not in self.pending or kind != self._calls[cid][0] + "_output":
            self.uncertain = True
            return
        self.pending.remove(cid)
        _, target = self._calls.pop(cid)
        out = obj.get("output")
        state = obj.get("status")
        if isinstance(state, str):
            state = state.lower().strip()
        if (
            out is None
            or not isinstance(state, (str, type(None)))
            or state in UNFINISHED
        ):
            self.uncertain = True
        text = _header(out)
        code = obj.get("exit_code")
        if type(code) is not int:
            match = EXIT.search(text)
            code = match[1] if match else None
        failed = (
            obj.get("error")
            or obj.get("is_error")
            or state in ("failed", "cancelled", "canceled", "aborted")
        )
        status = "result received, success unknown"
        running = RUNNING.search(text)
        if running:
            job = (
                "cell_id" if running[1].lower().startswith("script") else "session_id",
                running[2],
            )
            self.jobs.setdefault(job, set()).add(cid)
            status = "running at last observation, check before acting"
        elif RUNNING_HINT.search(text):
            self.uncertain = True
            status = "running, handle unknown"
        elif failed:
            status = "reported failure"
        elif code is not None:
            status = f"reported exit={code}"
        if (
            not failed
            and not self.uncertain
            and not running
            and target
            and (
                code is not None
                or (target[0] == "cell_id" and text.startswith("Script completed"))
            )
        ):
            for original in self.jobs.pop(target, ()):
                link = "finished via poll"
                if SAFE.fullmatch(cid):
                    link += " " + cid
                self.receipts[original] = (self.receipts[original][0], link)
        self.receipts[cid] = (self.receipts[cid][0], status)

    def reason(self, threshold, budget):
        if self.unsupported or self.pending or self.uncertain or self.jobs:
            return None
        if threshold > 0 and self.runs >= threshold:
            return "runs"
        limit = min(budget, self.capacity * 65 // 100) if self.capacity else budget
        if self.runs and 0 < limit <= self.tokens:
            return "tokens"
        return None

    def handoff(self):
        lines = [
            (
                "Context compacted. Continue only the actual user request. Earlier calls are historical. "
                "Never replay completed calls. Verify failed, unknown or running operations by a read-only "
                "status check before taking any action. A returned result alone does not imply success."
            ),
            f"Paired tool results: {len(self.receipts) - len(self.pending)}. Recent receipts:",
        ]
        for cid, (name, status) in list(self.receipts.items())[-12:]:
            if SAFE.fullmatch(cid) and SAFE.fullmatch(name):
                lines.append(f"{name} {cid} {status}")
        return "\n".join(lines)


def _valid_summary(obj, turn):
    """Validate the local 0.177.4 compaction format and its producing turn."""
    items, message = obj.get("replacement_history"), obj.get("message")
    if (
        not turn
        or not isinstance(items, list)
        or not items
        or not isinstance(message, str)
    ):
        return False
    last = items[-1]
    if (
        not isinstance(last, dict)
        or last.get("type") != "message"
        or last.get("role") != "user"
    ):
        return False
    meta = last.get("internal_chat_message_metadata_passthrough")
    if (
        not isinstance(meta, dict)
        or meta.get("turn_id") != turn
        or meta.get("content_item_kinds") != ["compaction.summary"]
    ):
        return False
    blocks = last.get("content")
    if (
        not isinstance(blocks, list)
        or len(blocks) != 1
        or not isinstance(blocks[0], dict)
    ):
        return False
    if blocks[0].get("type") != "input_text" or blocks[0].get("text") != message:
        return False
    # Codex constructs the English preamble even when a response has no text.
    if message.startswith("Another language model started to solve this problem"):
        message = message.partition("\n")[2]
    return bool(message.strip())


class Rollout:
    def __init__(self, path: Path, thread: str):
        self.path, self.thread = path, thread
        self.offset = 0
        self.identity = None
        self.window = Window()
        self.compactions = 0
        self.valid = False
        self.model_provider = None
        self.last_complete = None
        self.running = False
        self.summary_ok = False
        self.summary_turn = None
        self._turn = None
        self._candidate = None
        self._before = None
        self._failed = False

    def _discard_candidate(self):
        # Retain the last verified counts and receipts if a replacement was
        # written just before cancellation. The next bridge must not trust it.
        if self._before is not None:
            self.window = self._before
            self.window.unsupported = True
        self._before = self._candidate = None
        self.summary_ok = False
        self.summary_turn = None

    def record(self, record):
        kind, obj = record["type"], record["payload"]
        if kind == "response_item":
            self.window.item(obj)
            return
        if not isinstance(obj, dict):
            raise TypeError("invalid rollout record")
        if kind == "session_meta":
            if self.valid or not self.thread or obj.get("id") != self.thread:
                raise ValueError("unexpected rollout identity")
            self.valid = True
            provider = obj.get("model_provider")
            self.model_provider = provider if isinstance(provider, str) else None
        elif kind == "compacted":
            self.compactions += 1
            if self._candidate:
                self._discard_candidate()
                self._failed = True
                return
            self.summary_ok = False
            self.summary_turn = self._candidate = None
            if (
                not _valid_summary(obj, self._turn)
                or self.window.pending
                or self.window.uncertain
                or self.window.jobs
            ):
                self.window.unsupported = True
                return
            replacement = Window()
            for item in obj["replacement_history"]:
                replacement.item(item)
            if (
                replacement.unsupported
                or replacement.uncertain
                or replacement.pending
                or replacement.jobs
            ):
                self.window.unsupported = True
                return
            self._before, self.window = self.window, replacement
            self._candidate = self._turn
        elif kind == "event_msg":
            event, turn = obj.get("type"), obj.get("turn_id")
            if event == "task_started":
                if self.running:
                    self._discard_candidate()
                    self.window.unsupported = True
                self.running = True
                self.last_complete = self._candidate = None
                self._turn = turn
                self._failed = False
            elif event in ("task_complete", "turn_aborted"):
                ok = (
                    event == "task_complete"
                    and self.running
                    and turn
                    and turn == self._turn
                    and obj.get("error") is None
                    and not self._failed
                )
                if self._candidate:
                    self.summary_ok = bool(ok and self._candidate == turn)
                    self.summary_turn = turn if self.summary_ok else None
                    if self.summary_ok:
                        self._before = None
                    else:
                        self._discard_candidate()
                self.last_complete = turn if ok else None
                self.running = False
                self._turn = self._candidate = None
            elif event == "error":
                self._failed = True
            elif event == "thread_rolled_back":
                self._discard_candidate()
                self.window.unsupported = True
                self.summary_ok = False
                self.last_complete = self.summary_turn = self._candidate = None
            elif event == "token_count":
                info = obj.get("info") or {}
                sample = info.get("last_token_usage") or {}
                total = sample.get("total_tokens")
                if type(total) is int and total >= 0:
                    self.window.tokens = total
                capacity = info.get("model_context_window")
                if type(capacity) is int and capacity > 0:
                    self.window.capacity = capacity

    def refresh(self):
        with self.path.open("rb") as stream:
            stat = os.fstat(stream.fileno())
            key = (stat.st_dev, stat.st_ino)
            if key != self.identity or stat.st_size < self.offset:
                self.__init__(self.path, self.thread)
                self.identity = key
            stream.seek(self.offset)
            for data in stream:
                if not data.endswith(b"\n"):
                    return False
                self.record(json.loads(data))
                self.offset += len(data)
        return self.valid and not self.running
