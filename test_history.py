"""Regression tests for Codex rollout accounting. No server, network or API key required."""

import json
import tempfile
import unittest
from pathlib import Path

from history import Rollout, Window, provider_allows_auto_compact


def call(cid, name="read_status", kind="function_call", **args):
    return {"type": kind, "name": name, "call_id": cid, "arguments": json.dumps(args)}


def output(cid, text="", kind="function_call_output", **extra):
    return {"type": kind, "call_id": cid, "output": text, **extra}


def window(*items):
    w = Window()
    for item in items:
        w.item(item)
    return w


def assistant():
    return {"type": "message", "role": "assistant", "content": " "}


def event(kind, turn="t", **extra):
    return {"type": "event_msg", "payload": {"type": kind, "turn_id": turn, **extra}}


def response(item):
    return {"type": "response_item", "payload": item}


def compaction(
    turn="t",
    message="Work completed. Check remaining job before taking any action.",
    prefix=(),
):
    summary = {
        "type": "message",
        "role": "user",
        "content": [{"type": "input_text", "text": message}],
        "internal_chat_message_metadata_passthrough": {
            "turn_id": turn,
            "content_item_kinds": ["compaction.summary"],
        },
    }
    return {
        "type": "compacted",
        "payload": {"message": message, "replacement_history": [*prefix, summary]},
    }


META = {
    "type": "session_meta",
    "payload": {"id": "thread", "model_provider": "xingchi"},
}


class ProviderScopeTests(unittest.TestCase):
    def test_requires_both_thread_and_rollout_to_name_xingchi(self):
        self.assertTrue(provider_allows_auto_compact("xingchi", "xingchi"))
        for thread, rollout in (
            (None, "xingchi"),
            ("", "xingchi"),
            ("12zx", "xingchi"),
            ("freegg", "xingchi"),
            ("xingchi", None),
            ("xingchi", "12zx"),
        ):
            with self.subTest(thread=thread, rollout=rollout):
                self.assertFalse(provider_allows_auto_compact(thread, rollout))

    def test_rollout_provider_is_read_from_verified_session_meta(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "rollout.jsonl"
            rollout = Rollout(path, "thread")
            rollout.record(META)
            self.assertEqual(rollout.model_provider, "xingchi")
            with self.assertRaises(ValueError):
                rollout.record(
                    {
                        "type": "session_meta",
                        "payload": {"id": "other", "model_provider": "12zx"},
                    }
                )
            self.assertEqual(rollout.model_provider, "xingchi")


class CountingTests(unittest.TestCase):
    def test_continuous_assistant_items_include_reasoning_and_tools(self):
        w = window(
            assistant(),
            {"type": "reasoning"},
            {"type": "agent_message"},
            call("a"),
            call("b", kind="custom_tool_call"),
            output("b", kind="custom_tool_call_output"),
            output("a"),
            {"role": "assistant"},
        )
        self.assertEqual(w.runs, 2)
        self.assertFalse(w.pending)
        self.assertFalse(w.uncertain)

    def test_user_system_developer_and_string_break_runs(self):
        for entry in (
            {"role": "user"},
            {"role": "system"},
            {"role": "developer"},
            "text",
        ):
            with self.subTest(entry=entry):
                self.assertEqual(window(assistant(), entry, assistant()).runs, 2)
        self.assertEqual(window(*([assistant()] * 300)).runs, 1)

    def test_boundaries_and_multiplicity(self):
        for n in (0, 1, 89, 90, 91, 99, 100, 105):
            with self.subTest(n=n):
                w = window(*(([assistant()] * 10 + ["next"]) * n))
                self.assertEqual(w.runs, n)
                self.assertEqual(w.reason(90, 160_000), "runs" if n >= 90 else None)
                self.assertIsNone(w.reason(0, 160_000))

    def test_tokens_trigger_earlier_at_65_percent_or_absolute_budget(self):
        w = window(assistant())
        for capacity, limit in ((258400, 160000), (100000, 65000), (0, 160000)):
            with self.subTest(capacity=capacity):
                w.capacity = capacity
                w.tokens = limit - 1
                self.assertIsNone(w.reason(90, 160000))
                w.tokens += 1
                self.assertEqual(w.reason(90, 160000), "tokens")
                self.assertIsNone(w.reason(90, 0))

    def test_empty_after_compaction_cannot_trigger_a_token_loop(self):
        self.assertIsNone(Window(tokens=200000).reason(90, 160000))


class ReceiptTests(unittest.TestCase):
    def assert_blocked(self, w):
        w.runs = 120
        w.tokens = 200000
        self.assertIsNone(w.reason(90, 160000))

    def test_unpaired_mismatched_and_duplicate_calls_block_compaction(self):
        for items in (
            [call("a")],
            [output("a")],
            [call("a"), output("b")],
            [call("a"), output("a", kind="custom_tool_call_output")],
            [call("a"), output("a"), output("a")],
            [call("a"), output("a"), call("a"), output("a")],
            [call(None)],
            [call(" ")],
            [call("a"), output("a", None)],
        ):
            with self.subTest(items=items):
                self.assert_blocked(window(*items))

    def test_parallel_calls_can_finish_out_of_order(self):
        w = window(call("a"), call("b"), output("b"))
        self.assert_blocked(w)
        w.item(output("a", "exit=0"))
        self.assertEqual(w.reason(90, 160000), "runs")
        self.assertIn("Paired tool results: 2", w.handoff())

    def test_error_exit_unknown_and_empty_are_distinct(self):
        w = window(
            call("a"),
            output("a", "exit=0", is_error=True),
            call("b"),
            output("b", "", exit_code=3),
            call("c"),
            output("c", ""),
            call("d"),
            output("d", "Process exited with code -1\nOutput:\nexit=0"),
            call("e"),
            output("e", [{"type": "input_text", "text": "Exit code: 0"}]),
        )
        self.assertEqual(w.receipts["a"][1], "reported failure")
        self.assertIn("exit=3", w.receipts["b"][1])
        self.assertIn("unknown", w.receipts["c"][1])
        self.assertIn("exit=-1", w.receipts["d"][1])
        self.assertIn("exit=0", w.receipts["e"][1])

    def test_unfinished_markers_prevent_both_triggers(self):
        for state in (
            "running",
            "pending",
            "queued",
            "in_progress",
            "incomplete",
            "requires_action",
        ):
            with self.subTest(state=state):
                self.assert_blocked(window(call("a"), output("a", "", status=state)))
        self.assert_blocked(window(call("a"), output("a", "Command still running")))

    def test_real_poll_only_closes_its_own_job(self):
        w = window(
            call("a", "exec_command"),
            output("a", "Process running with session ID 17"),
            call("b", "functions.exec"),
            output("b", "Script running with cell ID 17"),
            call("c", "write_stdin", session_id=19),
            output("c", "Process exited with code 0"),
            call("d", "write_stdin", session_id=17),
            output("d", "Process running with session ID 17"),
        )
        self.assert_blocked(w)
        self.assertEqual(len(w.jobs), 2)
        w.item(call("e", "functions.write_stdin", session_id=17))
        w.item(output("e", "Process exited with code 2"))
        self.assertEqual(set(w.jobs), {("cell_id", "17")})
        self.assert_blocked(w)
        w.item(call("f", "functions.wait", cell_id="17"))
        w.item(output("f", "Script completed"))
        self.assertEqual(w.reason(90, 160000), "runs")
        self.assertIn("exit=2", w.receipts["e"][1])

    def test_failed_or_unrelated_poll_is_not_evidence_of_completion(self):
        w = window(
            call("a", "exec_command"),
            output("a", "Process running with session ID 19"),
            call("b", "write_stdin", session_id=19),
            output("b", "Process exited with code 0", is_error=True),
            call("c", "inspect", session_id=19),
            output("c", "Process exited with code 0"),
            call("d", "write_stdin", session_id=19),
            output("d", "Output:\nProcess exited with code 0"),
        )
        self.assert_blocked(w)

    def test_background_job_marker_with_unknown_handle_is_conservative(self):
        for marker in (
            "Script running with cell ID unknown",
            "Process running with session ID 19-other",
            "Command still running",
            "Process running",
        ):
            with self.subTest(marker=marker):
                self.assert_blocked(window(call("a"), output("a", marker)))
        self.assert_blocked(window(call("a"), output("a", status="RUNNING")))

    def test_poll_never_pastes_untrusted_identifiers_into_handoff(self):
        w = window(
            call("a", "exec_command"),
            output("a", "Process running with session ID 19"),
            call("b", "unrelated.write_stdin", session_id=19),
            output("b", "Process exited with code 0"),
        )
        self.assert_blocked(w)
        w.item(call("bad\nidentifier", "write_stdin", session_id=19))
        w.item(output("bad\nidentifier", "Process exited with code 0"))
        self.assertFalse(w.jobs)
        self.assertNotIn("bad\nidentifier", w.handoff())

    def test_handoff_omits_raw_arguments_output_and_untrusted_identifiers(self):
        w = window(
            call("ok", note="hidden-args"),
            output("ok", "hidden-output"),
            call("bad\nline"),
            output("bad\nline", "done"),
            call("other", "suspicious name"),
            output("other", "done"),
        )
        text = w.handoff()
        self.assertIn("ok", text)
        for fragment in (
            "hidden-args",
            "hidden-output",
            "bad\nline",
            "suspicious name",
        ):
            self.assertNotIn(fragment, text)

    def test_handoff_is_bounded_and_keeps_newest_receipts(self):
        w = Window()
        for i in range(100):
            w.item(call(f"entry_{i}"))
            w.item(output(f"entry_{i}", "exit=0"))
        text = w.handoff()
        self.assertIn("Paired tool results: 100", text)
        self.assertEqual(text.count("entry_"), 12)
        self.assertIn("entry_99", text)
        self.assertNotIn("entry_87", text)


class RolloutTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "events.jsonl"
        self.append(META)
        self.r = Rollout(self.path, "thread")

    def append(self, *records):
        with self.path.open("a", encoding="utf-8") as out:
            for obj in records:
                print(json.dumps(obj), file=out)

    def test_append_only_incremental_reader_handles_partial_line(self):
        self.append(response(assistant()))
        self.assertTrue(self.r.refresh())
        offset = self.r.offset
        data = json.dumps(response("user"))
        with self.path.open("a") as f:
            f.write(data[:5])
        self.assertFalse(self.r.refresh())
        self.assertEqual(self.r.offset, offset)
        with self.path.open("a") as f:
            f.write(data[5:] + "\n")
        self.append(response(assistant()))
        self.assertTrue(self.r.refresh())
        self.assertTrue(self.r.refresh())
        self.assertEqual(self.r.window.runs, 2)
        self.assertEqual(self.r.offset, self.path.stat().st_size)

    def test_bad_line_or_unexpected_thread_is_rejected(self):
        with self.assertRaises(ValueError):
            Rollout(self.path, "wrong").refresh()
        self.append(META)
        with self.assertRaises(ValueError):
            self.r.refresh()
        self.path.write_text('{"unterminated"\n')
        with self.assertRaises(ValueError):
            self.r.refresh()

    def test_replaced_or_truncated_rollout_is_rescanned(self):
        self.append(response(assistant()))
        self.assertTrue(self.r.refresh())
        self.assertEqual(self.r.window.runs, 1)
        temp = self.path.with_suffix(".new")
        temp.write_text(
            json.dumps(META) + "\n" + json.dumps(response("u" * 500)) + "\n"
        )
        temp.replace(self.path)
        self.assertTrue(self.r.refresh())
        self.assertEqual(self.r.window.runs, 0)
        self.path.write_text(json.dumps(META) + "\n")
        self.assertTrue(self.r.refresh())
        self.assertEqual(self.r.offset, self.path.stat().st_size)

    def test_success_requires_matching_terminal_and_nonempty_replacement(self):
        self.append(response(assistant()), event("task_started"), compaction())
        self.assertFalse(self.r.refresh())
        self.assertEqual(self.r.compactions, 1)
        self.assertFalse(self.r.summary_ok)
        self.append(event("task_complete"))
        self.assertTrue(self.r.refresh())
        self.assertTrue(self.r.summary_ok)
        self.assertEqual(self.r.summary_turn, "t")
        self.assertEqual(self.r.last_complete, "t")
        self.assertEqual(self.r.window.runs, 0)

    def test_reject_invalid_or_truncated_summary(self):
        bad = [
            compaction(message=" "),
            compaction(
                message="Another language model started to solve this problem...\n  "
            ),
            compaction("stale"),
            compaction(prefix=[call("missing")]),
            compaction(prefix=[None]),
        ]
        for field, value in [
            ("message", "different"),
            ("replacement_history", []),
            ("replacement_history", None),
        ]:
            item = compaction()
            item["payload"][field] = value
            bad.append(item)
        for field, value in [
            ("role", "assistant"),
            ("content", []),
            ("internal_chat_message_metadata_passthrough", {}),
        ]:
            item = compaction()
            item["payload"]["replacement_history"][-1][field] = value
            bad.append(item)
        for summary in bad:
            with self.subTest(summary=summary):
                roll = Rollout(self.path, "thread")
                for item in (
                    META,
                    response(assistant()),
                    event("task_started"),
                    summary,
                    event("task_complete"),
                ):
                    roll.record(item)
                self.assertFalse(roll.summary_ok)
                self.assertIsNone(roll.summary_turn)
                self.assertTrue(roll.window.unsupported)
                self.assertEqual(roll.window.runs, 1)

    def test_failure_after_candidate_never_confirms_replacement(self):
        for ending in (
            [event("task_complete", error={"message": "error"})],
            [event("error"), event("task_complete")],
            [event("turn_aborted")],
            [event("task_complete", "different")],
            [event("thread_rolled_back"), event("task_complete")],
        ):
            with self.subTest(ending=ending):
                roll = Rollout(self.path, "thread")
                for item in (META, event("task_started"), compaction(), *ending):
                    roll.record(item)
                self.assertFalse(roll.summary_ok)
                self.assertIsNone(roll.summary_turn)
                self.assertTrue(roll.window.unsupported)

    def test_rejected_summary_without_replacement_keeps_history(self):
        self.append(
            response(assistant()),
            event("task_started"),
            event("task_complete", error={}),
        )
        self.assertTrue(self.r.refresh())
        self.assertFalse(self.r.summary_ok)
        self.assertEqual(self.r.compactions, 0)
        self.assertEqual(self.r.window.runs, 1)

    def test_candidate_cannot_drop_unfinished_calls(self):
        self.append(
            response(call("a")),
            event("task_started"),
            compaction(),
            event("task_complete"),
        )
        self.assertTrue(self.r.refresh())
        self.assertFalse(self.r.summary_ok)
        self.assertTrue(self.r.window.unsupported)
        self.assertIn("a", self.r.window.pending)

    def test_failed_or_duplicate_candidate_keeps_last_verified_receipts(self):
        for ending in (
            [event("turn_aborted")],
            [compaction(), event("task_complete")],
            [event("task_complete", error={"message": "stream error"})],
        ):
            with self.subTest(ending=ending):
                roll = Rollout(self.path, "thread")
                for item in (
                    META,
                    response(call("a")),
                    response(output("a", "exit=0")),
                    event("task_started"),
                    compaction(),
                    *ending,
                ):
                    roll.record(item)
                self.assertFalse(roll.summary_ok)
                self.assertEqual(roll.window.runs, 1)
                self.assertIn("a", roll.window.receipts)
                self.assertTrue(roll.window.unsupported)

    def test_two_compactions_reset_only_current_window(self):
        for t in ("one", "two"):
            self.append(
                response("user"),
                response(call("a")),
                response(output("a", "exit=0")),
                event(
                    "token_count",
                    info={
                        "last_token_usage": {"total_tokens": 120},
                        "model_context_window": 1000,
                    },
                ),
            )
            self.assertTrue(self.r.refresh())
            self.assertEqual(self.r.window.tokens, 120)
            self.assertEqual(self.r.window.runs, 1)
            self.assertFalse(self.r.window.uncertain)
            self.append(
                event("task_started", t), compaction(t), event("task_complete", t)
            )
            self.assertTrue(self.r.refresh())
            self.assertEqual(self.r.summary_turn, t)
            self.assertTrue(self.r.summary_ok)
            self.assertEqual(self.r.window.tokens, 0)
            self.assertEqual(self.r.window.runs, 0)
            self.assertFalse(self.r.window.receipts)
        self.assertEqual(self.r.compactions, 2)

    def test_last_usage_only_and_ignore_cumulative_total(self):
        self.append(
            response(assistant()),
            event(
                "token_count",
                info={
                    "last_token_usage": {"total_tokens": 101},
                    "total_token_usage": {"total_tokens": 900000},
                    "model_context_window": 1000,
                },
            ),
        )
        self.assertTrue(self.r.refresh())
        self.assertEqual(self.r.window.tokens, 101)
        self.assertEqual(self.r.window.capacity, 1000)
        self.assertIsNone(self.r.window.reason(90, 160000))


if __name__ == "__main__":
    unittest.main()
