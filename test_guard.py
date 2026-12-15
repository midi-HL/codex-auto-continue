"""Bridge provider-scope tests. These never start Codex or contact a model."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

from guard import Bridge
from history import Window


class ProviderGateTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addAsyncCleanup(self._cleanup)
        self.thread = str(uuid4())
        self.path = Path(self.tmp.name) / "rollout.jsonl"
        self.path.touch()

    async def _cleanup(self):
        self.tmp.cleanup()

    def bridge(self, thread_provider, rollout_provider):
        ws = Mock()
        ws.send = AsyncMock()
        bridge = Bridge(ws, None)
        rollout = Mock()
        rollout.path = self.path
        rollout.thread = self.thread
        rollout.model_provider = rollout_provider
        rollout.compactions = 0
        rollout.last_complete = "previous-turn"
        rollout.window = Window(runs=90)
        rollout.refresh = Mock(return_value=True)
        bridge.threads[self.thread] = rollout
        bridge.providers[self.thread] = thread_provider
        bridge.submit = AsyncMock()
        bridge.write = AsyncMock()
        return bridge, rollout

    def packet(self):
        return {
            "id": "request-1",
            "method": "turn/start",
            "params": {
                "threadId": self.thread,
                "input": [{"type": "text", "text": "continue"}],
            },
        }

    async def test_only_matching_xingchi_thread_and_rollout_can_compact(self):
        bridge, rollout = self.bridge("xingchi", "xingchi")
        await bridge.start(self.packet())
        self.assertEqual(bridge.write.await_count, 1)
        self.assertEqual(
            bridge.write.await_args.args[0]["method"], "thread/compact/start"
        )
        self.assertEqual(bridge.submit.await_count, 0)
        self.assertEqual(rollout.refresh.call_count, 1)
        bridge.clear()

    async def test_other_unknown_or_conflicting_provider_is_forwarded_without_compact(
        self,
    ):
        cases = [
            ("12zx", "12zx"),
            ("freegg", "freegg"),
            (None, "xingchi"),
            ("xingchi", None),
            ("xingchi", "12zx"),
            ("12zx", "xingchi"),
        ]
        for thread_provider, rollout_provider in cases:
            with self.subTest(
                thread_provider=thread_provider, rollout_provider=rollout_provider
            ):
                bridge, rollout = self.bridge(thread_provider, rollout_provider)
                await bridge.start(self.packet())
                self.assertEqual(bridge.submit.await_count, 1)
                self.assertEqual(bridge.write.await_count, 0)
                if thread_provider != "xingchi":
                    self.assertEqual(rollout.refresh.call_count, 0)
                else:
                    self.assertEqual(rollout.refresh.call_count, 1)

    async def test_provider_change_notification_disables_compaction(self):
        bridge, _ = self.bridge("xingchi", "xingchi")
        await bridge.outgoing(
            {
                "method": "thread/settings/updated",
                "params": {
                    "threadId": self.thread,
                    "threadSettings": {"modelProvider": "12zx"},
                },
            }
        )
        await bridge.start(self.packet())
        self.assertEqual(bridge.write.await_count, 0)
        self.assertEqual(bridge.submit.await_count, 1)
        self.assertEqual(bridge.providers[self.thread], "12zx")


if __name__ == "__main__":
    unittest.main()
