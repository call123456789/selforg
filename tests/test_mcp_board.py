from __future__ import annotations

import io
import json
import os
from pathlib import Path
import tempfile
import unittest

from selforg.coord import Board
from selforg.mcp_board import BoardMcpServer, TOOLS, call_tool
from selforg.state_port import InMemoryStateBackend, SQLiteStateBackend
from selforg.store import Conflict

REPO_ROOT = Path(__file__).resolve().parent.parent


class McpProtocolTests(unittest.TestCase):
    def setUp(self):
        self.backend = InMemoryStateBackend()
        self.backend.initialize("MCP goal", "acceptance", max_agents=3, organization="hybrid")
        self.backend.seed_agents([{"id": "agent-1", "backend_profile": "default"}], max_agents=3)
        self.board = Board(self.backend, "agent-1")
        self.server = BoardMcpServer(self.board)

    def rpc(self, method, params=None, req_id=1):
        msg = {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}}
        return self.server.handle(msg)

    def test_initialize_and_tools_list_schemas(self):
        init = self.rpc("initialize", {"protocolVersion": "2025-06-18"})
        self.assertEqual(init["result"]["protocolVersion"], "2025-06-18")
        self.assertIn("tools", init["result"]["capabilities"])
        self.assertIsNone(self.server.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}))
        listed = self.rpc("tools/list")["result"]["tools"]
        self.assertEqual(len(listed), len(TOOLS))
        names = {t["name"] for t in listed}
        for expected in ("claim_task", "submit_goal", "spawn_agent", "send_message",
                         "respond_message", "wait_for_activity"):
            self.assertIn(expected, names)
        for tool in listed:
            self.assertEqual(tool["inputSchema"]["type"], "object")

    def test_compact_task_list_is_available_via_mcp(self):
        self.board.create_task("k", "module", "long description", "ok")
        response = self.rpc("tools/call", {"name": "list_tasks", "arguments": {"brief": True}})
        result = response["result"]["structuredContent"]
        self.assertEqual(result["tasks"][0]["title"], "module")
        self.assertNotIn("description", result["tasks"][0])
        self.assertEqual(result["unread"], 0)

    def test_tools_call_success_and_error_feedback(self):
        created = self.rpc("tools/call", {"name": "create_task", "arguments": {
            "key": "m1", "title": "part", "description": "d", "acceptance": "a"}})
        self.assertFalse(created["result"]["isError"])
        task_id = created["result"]["structuredContent"]["id"]
        claimed = self.rpc("tools/call", {"name": "claim_task", "arguments": {"task_id": task_id}})
        lease = claimed["result"]["structuredContent"]["lease"]
        submitted = self.rpc("tools/call", {"name": "submit", "arguments": {
            "task_id": task_id, "lease": lease, "content": "result text", "summary": "done"}})
        self.assertFalse(submitted["result"]["isError"])

        missing = self.rpc("tools/call", {"name": "get_task", "arguments": {}})
        self.assertTrue(missing["result"]["isError"])
        self.assertIn("task_id", missing["result"]["content"][0]["text"])

        unknown_arg = self.rpc("tools/call", {"name": "get_task", "arguments": {
            "task_id": task_id, "extra_field": 1}})
        self.assertTrue(unknown_arg["result"]["isError"])
        self.assertIn("extra_field", unknown_arg["result"]["content"][0]["text"])

        bad_domain = self.rpc("tools/call", {"name": "claim_task", "arguments": {"task_id": "task_nope"}})
        self.assertTrue(bad_domain["result"]["isError"])
        self.assertIn("error", json.loads(bad_domain["result"]["content"][0]["text"]))

        unknown_tool = self.rpc("tools/call", {"name": "no_such_tool", "arguments": {}})
        self.assertIn("error", unknown_tool)

    def test_serve_loop_skips_notifications_and_handles_malformed(self):
        lines = [
            "{not json}\n",
            json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n",
            json.dumps({"jsonrpc": "2.0", "id": 7, "method": "ping"}) + "\n",
        ]
        out = io.BytesIO()
        srv = BoardMcpServer(self.board, stdin=io.BytesIO("".join(lines).encode("utf-8")), stdout=out)
        srv.serve()
        responses = [json.loads(x) for x in out.getvalue().decode().strip().splitlines()]
        self.assertEqual(len(responses), 2)
        self.assertEqual(responses[0]["error"]["code"], -32700)
        self.assertEqual(responses[1]["id"], 7)


class McpStdioRoundTripTests(unittest.TestCase):
    def test_real_subprocess_mcp_client_roundtrip(self):
        import subprocess
        import sys
        import threading
        import queue

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "run"
            backend = SQLiteStateBackend(root)
            backend.initialize("Roundtrip goal", "accept", max_agents=2, organization="hybrid")
            backend.seed_agents([{"id": "agent-1", "backend_profile": "default"}], max_agents=2)
            backend.set_status("running")
            env = {
                **os.environ,
                "PYTHONPATH": str(REPO_ROOT),
                "SELFORG_ROOT": str(root),
                "SELFORG_AGENT_ID": "agent-1",
            }
            proc = subprocess.Popen([sys.executable, "-m", "selforg.mcp_board"],
                                    stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, text=True, cwd=str(REPO_ROOT), env=env)
            q: queue.Queue = queue.Queue()

            def reader():
                for line in proc.stdout:
                    try:
                        q.put(json.loads(line))
                    except json.JSONDecodeError:
                        continue

            t = threading.Thread(target=reader, daemon=True)
            t.start()
            next_id = [0]

            def request(method, params=None):
                next_id[0] += 1
                rid = next_id[0]
                proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}}) + "\n")
                proc.stdin.flush()
                while True:
                    msg = q.get(timeout=10)
                    if msg.get("id") == rid:
                        return msg.get("result", {})

            try:
                init = request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "test"}})
                self.assertIn("tools", init["capabilities"])
                proc.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n")
                proc.stdin.flush()
                tools = request("tools/list")["tools"]
                self.assertTrue(any(x["name"] == "claim_task" for x in tools))
                res = request("tools/call", {"name": "create_task", "arguments": {
                    "key": "rt", "title": "t", "description": "d", "acceptance": "a"}})
                self.assertFalse(res.get("isError"), res)
                snap = Board(SQLiteStateBackend(root), "agent-1").list_tasks()
                self.assertEqual(len(snap["tasks"]), 1)
                self.assertEqual(snap["tasks"][0]["title"], "t")
            finally:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5)
                proc.stdin.close()
                proc.stdout.close()
                proc.stderr.close()


if __name__ == "__main__":
    unittest.main()
