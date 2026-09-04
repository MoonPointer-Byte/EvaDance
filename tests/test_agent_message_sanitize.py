"""sanitize_messages_for_llm：补齐残缺 tool_calls 对。"""

from __future__ import annotations

import json
import unittest

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from backend.plugins.agent_orchestrator.lg_graph import sanitize_messages_for_llm


class SanitizeMessagesTest(unittest.TestCase):
    def test_fills_missing_tool_results(self):
        msgs = [
            HumanMessage(content="写回飞书"),
            AIMessage(
                content="",
                tool_calls=[
                    {"name": "assignment_apply", "args": {}, "id": "call_1", "type": "tool_call"},
                    {"name": "ask_user", "args": {"question": "?"}, "id": "call_2", "type": "tool_call"},
                ],
            ),
            HumanMessage(content="继续"),
        ]
        out = sanitize_messages_for_llm(msgs)
        self.assertEqual(len(out), 5)  # human + ai + 2 tool stubs + human
        self.assertIsInstance(out[2], ToolMessage)
        self.assertIsInstance(out[3], ToolMessage)
        self.assertEqual(out[2].tool_call_id, "call_1")
        self.assertEqual(out[3].tool_call_id, "call_2")
        self.assertIsInstance(out[4], HumanMessage)
        payload = json.loads(str(out[2].content))
        self.assertEqual(payload.get("error"), "tool_result_missing")

    def test_keeps_complete_pairs(self):
        msgs = [
            AIMessage(
                content="",
                tool_calls=[{"name": "ask_user", "args": {}, "id": "c1", "type": "tool_call"}],
            ),
            ToolMessage(content='{"ok":true}', tool_call_id="c1", name="ask_user"),
            HumanMessage(content="好的"),
        ]
        out = sanitize_messages_for_llm(msgs)
        self.assertEqual(len(out), 3)
        self.assertEqual(out[1].content, '{"ok":true}')


if __name__ == "__main__":
    unittest.main()
