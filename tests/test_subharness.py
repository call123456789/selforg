from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

from selforg.subharness import (
    ClaudeCodeSubHarness,
    CodexSubHarness,
    KimiCodeSubHarness,
    PiSubHarness,
    SubAgentSpec,
    create_subharness,
)

FAKE_CLI = r'''#!/usr/bin/env python3
import json, os, sys, time
from pathlib import Path

mode = os.environ["FAKE_MODE"]
stdin_text = sys.stdin.read() if not sys.stdin.isatty() else ""
Path(os.environ["FAKE_STDIN_OUT"]).write_text(stdin_text, encoding="utf-8")

def emit(obj):
    print(json.dumps(obj), flush=True)

if mode == "claude":
    emit({"type": "system", "subtype": "init", "session_id": "csess-1"})
    emit({"type": "assistant", "message": {"content": [{"type": "text", "text": "working"},
          {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "ls"}}]}})
    emit({"type": "result", "subtype": "success", "is_error": False, "result": "final claude",
          "session_id": "csess-1", "total_cost_usd": 0.0123,
          "usage": {"input_tokens": 50, "cache_read_input_tokens": 60,
                    "cache_creation_input_tokens": 10, "output_tokens": 30}})
elif mode == "codex":
    emit({"type": "thread.started", "thread_id": "ths-9"})
    emit({"type": "item.completed", "item": {"type": "command_execution", "id": "c1", "command": "ls"}})
    emit({"type": "item.completed", "item": {"type": "agent_message", "id": "m1", "text": "final codex"}})
    emit({"type": "turn.completed", "usage": {"input_tokens": 100, "cached_input_tokens": 40, "output_tokens": 20}})
    emit({"type": "turn.completed", "usage": {"input_tokens": 120, "cached_input_tokens": 50, "output_tokens": 25}})
elif mode == "pi":
    emit({"type": "session", "version": 3, "id": "pisess-7", "cwd": "."})
    emit({"type": "tool_execution_start", "toolCallId": "tc1", "toolName": "bash", "args": {"command": "ls"}})
    emit({"type": "message_end", "message": {"role": "assistant", "stopReason": "toolUse",
          "content": [{"type": "text", "text": "thinking aloud"}],
          "usage": {"input": 80, "output": 10, "cacheRead": 20, "cacheWrite": 5, "cost": {"total": 0.01}}}})
    emit({"type": "message_end", "message": {"role": "assistant", "stopReason": "stop",
          "content": [{"type": "text", "text": "final pi"}],
          "usage": {"input": 60, "output": 15, "cacheRead": 100, "cacheWrite": 0, "cost": {"total": 0.02}}}})
    emit({"type": "agent_end", "messages": []})
elif mode == "kimi":
    home = Path(os.environ["KIMI_CODE_HOME"])
    wire = home / "sessions" / "ws1" / "session_km1" / "agents" / "main" / "wire.jsonl"
    wire.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        {"type": "step.begin"} if False else {"type": "context.append_loop_event", "event": {"type": "step.begin", "turnId": "1"}},
        {"type": "usage.record", "usage": {"inputOther": 40, "inputCacheRead": 10, "inputCacheCreation": 5, "output": 12}},
        {"type": "usage.record", "usage": {"inputOther": 999, "output": 999}},
        {"type": "context.append_loop_event", "event": {"type": "step.end", "turnId": "1"}},
        {"type": "context.append_loop_event", "event": {"type": "step.begin", "turnId": "1"}},
        {"type": "usage.record", "usage": {"inputOther": 20, "inputCacheRead": 30, "inputCacheCreation": 0, "output": 8}},
    ]
    wire.write_text("\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")
    emit({"role": "meta", "type": "session.resume_hint", "session_id": "km1"})
    emit({"role": "assistant", "content": "final kimi", "tool_calls": [
        {"id": "k1", "function": {"name": "bash", "arguments": "{\"cmd\": \"pwd\"}"}}]})
elif mode == "fail":
    sys.stderr.write("boom stderr\n")
    sys.exit(3)
elif mode == "hang":
    import subprocess
    child = subprocess.Popen(["sleep", "30"])
    Path(os.environ["FAKE_CHILD_PID"]).write_text(str(child.pid))
    time.sleep(60)
'''


def pid_dead_or_zombie(pid: int) -> bool:
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
    except FileNotFoundError:
        return True
    return stat.rsplit(")", 1)[1].split()[0] == "Z"


class BuildArgvTests(unittest.TestCase):
    def test_factory_and_aliases(self):
        self.assertIsInstance(create_subharness("claude-code"), ClaudeCodeSubHarness)
        self.assertIsInstance(create_subharness("kimi-code"), KimiCodeSubHarness)
        self.assertIsInstance(create_subharness("CODEX"), CodexSubHarness)
        self.assertIsInstance(create_subharness("pi"), PiSubHarness)
        with self.assertRaises(ValueError):
            create_subharness("unknown")

    def test_claude_argv(self):
        h = ClaudeCodeSubHarness()
        spec = SubAgentSpec(
            agent_id="agent-1", prompt="do the work", workspace="/tmp/ws", model="sonnet",
            system_prompt="be careful",
            mcp_servers={"board": {"command": "python3", "args": ["-m", "selforg.coord"]}},
            session_id="sess-42",
            backend_options={"disallowed_tools": ["WebSearch", "WebFetch"]},
        )
        argv = h.build_argv(spec)
        self.assertNotIn("do the work", argv)
        self.assertIn("--dangerously-skip-permissions", argv)
        self.assertIn("--strict-mcp-config", argv)
        self.assertEqual(argv[argv.index("--resume") + 1], "sess-42")
        self.assertEqual(argv[argv.index("--disallowedTools") + 1], "WebSearch,WebFetch")
        mcp = json.loads(argv[argv.index("--mcp-config") + 1])
        self.assertEqual(mcp["mcpServers"]["board"]["args"], ["-m", "selforg.coord"])

    def test_codex_argv_toml_and_order(self):
        h = CodexSubHarness()
        spec = SubAgentSpec(
            agent_id="agent-1", prompt="do work", workspace="/tmp/ws", model="gpt-5",
            thinking="high",
            mcp_servers={"board": {"command": "python3", "args": ["coord.py"], "env": {"A": "b"}}},
            backend_options={"config": {"model_provider": "custom"}},
        )
        argv = h.build_argv(spec)
        self.assertEqual(argv[-2:], ["--", "-"])
        self.assertIn("--dangerously-bypass-approvals-and-sandbox", argv)
        self.assertIn("--skip-git-repo-check", argv)
        self.assertIn('model_reasoning_effort="high"', argv)
        self.assertIn('mcp_servers.board.env={"A" = "b"}', argv)
        self.assertIn('model_provider="custom"', argv)
        res_argv = h.build_argv(SubAgentSpec(agent_id="a", prompt="p", workspace="/tmp", session_id="s1"))
        self.assertEqual(res_argv[1:4], ["exec", "resume", "s1"])

    def test_pi_argv_session_semantics(self):
        h = PiSubHarness()
        argv = h.build_argv(SubAgentSpec(agent_id="a", prompt="hello pi", workspace="/tmp",
                                        model="qwen/q4", thinking="high"))
        self.assertEqual(argv[-1], "hello pi")
        self.assertIn("--no-session", argv)
        self.assertIn("high", argv)
        argv2 = h.build_argv(SubAgentSpec(agent_id="a", prompt="p", workspace="/tmp", session_id="s9"))
        self.assertIn("--session", argv2)
        self.assertNotIn("--no-session", argv2)
        self.assertNotIn("mcp", h.capabilities)


class EventAndRunTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.fake = self.root / "fake_cli.py"
        self.fake.write_text(FAKE_CLI, encoding="utf-8")
        self.fake.chmod(0o755)
        self.current_mode = ""
        self.workspace = self.root / "ws"
        self.workspace.mkdir()
        self.stdin_file = self.root / "stdin.txt"
        self.env_base = {
            "FAKE_STDIN_OUT": str(self.stdin_file),
            "PYTHONUNBUFFERED": "1",
        }

    def tearDown(self):
        self.tmp.cleanup()

    def harness_for(self, kind: str, mode: str):
        cls = {"claude": ClaudeCodeSubHarness, "codex": CodexSubHarness,
               "pi": PiSubHarness, "kimi": KimiCodeSubHarness}[kind]
        self.current_mode = mode
        return cls(executable=str(self.fake))

    def spec(self, agent_id="a1", timeout=20.0, **kw):
        env = {"FAKE_MODE": self.current_mode, **self.env_base}
        env.update(kw.pop("env", {}))
        return SubAgentSpec(agent_id=agent_id, prompt="PROMPT_BODY", workspace=self.workspace,
                            timeout_sec=timeout, env=env,
                            log_path=self.root / f"{agent_id}.jsonl", **kw)

    async def test_claude_end_to_end_stdin_and_usage(self):
        events = []
        h = self.harness_for("claude", "claude")
        res = await h.run(self.spec(), on_event=events.append)
        self.assertEqual(res.status, "completed")
        self.assertEqual(res.final_text, "final claude")
        self.assertEqual(res.session_id, "csess-1")
        self.assertEqual(res.input_tokens, 120)
        self.assertEqual(res.cache_tokens, 70)
        self.assertEqual(res.output_tokens, 30)
        self.assertAlmostEqual(res.cost_usd, 0.0123)
        self.assertEqual(self.stdin_file.read_text(encoding="utf-8"), "PROMPT_BODY")
        self.assertTrue(any(e.kind == "tool_call" for e in events))
        raw_lines = Path(res.trajectory_path).read_text(encoding="utf-8").strip().splitlines()
        self.assertEqual(len(raw_lines), 3)

    async def test_codex_end_to_end_accumulates_turns(self):
        h = self.harness_for("codex", "codex")
        res = await h.run(self.spec())
        self.assertEqual(res.status, "completed")
        self.assertEqual(res.final_text, "final codex")
        self.assertEqual(res.session_id, "ths-9")
        self.assertEqual(res.input_tokens, 220)
        self.assertEqual(res.cache_tokens, 90)
        self.assertEqual(res.output_tokens, 45)
        self.assertEqual(self.stdin_file.read_text(encoding="utf-8"), "PROMPT_BODY")

    async def test_pi_end_to_end(self):
        h = self.harness_for("pi", "pi")
        res = await h.run(self.spec())
        self.assertEqual(res.status, "completed")
        self.assertEqual(res.final_text, "final pi")
        self.assertEqual(res.session_id, "pisess-7")
        self.assertEqual(res.input_tokens, 80 + 20 + 5 + 60 + 100)
        self.assertEqual(res.output_tokens, 25)
        self.assertAlmostEqual(res.cost_usd, 0.03)
        self.assertEqual(self.stdin_file.read_text(encoding="utf-8"), "")

    async def test_retry_keeps_previous_events_but_new_run_starts_fresh(self):
        h = self.harness_for("pi", "pi")
        spec = self.spec()
        log = Path(spec.log_path)
        await h.run(spec)
        first = log.read_bytes()
        self.assertTrue(first)
        await h.run(self.spec(append_log=True))
        self.assertEqual(log.read_bytes(), first + first)
        await h.run(spec)
        self.assertEqual(log.read_bytes(), first)

    async def test_kimi_end_to_end_wire_usage_and_mcp(self):
        h = self.harness_for("kimi", "kimi")
        spec = self.spec(model="kimi-k3", mcp_servers={"board": {"command": "python3", "args": ["c.py"]}})
        res = await h.run(spec)
        self.assertEqual(res.status, "completed")
        self.assertEqual(res.final_text, "final kimi")
        self.assertEqual(res.session_id, "km1")
        self.assertEqual(res.input_tokens, (40 + 10 + 5) + (20 + 30))
        self.assertEqual(res.output_tokens, 20)
        self.assertEqual(res.cache_tokens, 45)
        mcp = json.loads((Path(res.trajectory_path).parent / f"{spec.agent_id}.state" / "kimi-home" / "mcp.json").read_text())
        self.assertEqual(mcp["mcpServers"]["board"]["args"], ["c.py"])

    async def test_nonzero_exit_marks_error(self):
        h = self.harness_for("claude", "fail")
        res = await h.run(self.spec())
        self.assertEqual(res.status, "error")
        self.assertEqual(res.exit_code, 3)
        self.assertIn("boom stderr", res.stderr_tail)

    async def test_timeout_kills_entire_process_group(self):
        pid_file = self.root / "child.pid"
        h = self.harness_for("claude", "hang")
        res = await h.run(self.spec(timeout=1.0, env={"FAKE_CHILD_PID": str(pid_file)}))
        self.assertEqual(res.status, "timeout")
        child_pid = int(pid_file.read_text())
        self.assertTrue(pid_dead_or_zombie(child_pid), f"child {child_pid} survived timeout cleanup")


if __name__ == "__main__":
    unittest.main()


class RawDeltaFilterTests(unittest.IsolatedAsyncioTestCase):
    async def test_stream_deltas_not_parsed_or_written_but_final_kept(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fake = root / "deltas.py"
            fake.write_text(
                "#!/usr/bin/env python3\n"
                "import json\n"
                "for i in range(50):\n"
                "    print(json.dumps({'type': 'message_update', 'delta': 'x' * 10000}))\n"
                "print(json.dumps({'type': 'message_end', 'message': {'role': 'assistant',"
                " 'content': [{'type': 'text', 'text': 'FINAL'}],"
                " 'usage': {'input': 10, 'output': 5}}}))\n"
                "print(json.dumps({'type': 'agent_end'}))\n",
                encoding="utf-8",
            )
            fake.chmod(0o755)
            log_path = root / "traj.jsonl"
            h = PiSubHarness(executable=str(fake))
            spec = SubAgentSpec(agent_id="a1", prompt="go", workspace=root, log_path=log_path)
            res = await h.run(spec)
            self.assertEqual(res.status, "completed")
            self.assertEqual(res.final_text, "FINAL")
            saved = log_path.read_text(encoding="utf-8")
            self.assertNotIn("message_update", saved)
            self.assertIn("message_end", saved)
            self.assertLess(len(saved), 2000)



class ClaudeNoiseFilterTests(unittest.IsolatedAsyncioTestCase):
    async def test_thinking_tokens_events_filtered_and_not_session_spam(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fake = root / "claude_noise.py"
            fake.write_text(
                "#!/usr/bin/env python3\n"
                "import json, sys\n"
                "sys.stdin.read()\n"
                "print(json.dumps({'type':'system','subtype':'init','session_id':'s1'}), flush=True)\n"
                "for i in range(100):\n"
                "    print(json.dumps({'type':'system','subtype':'thinking_tokens','estimated_tokens':i,'session_id':'s1'}), flush=True)\n"
                "print(json.dumps({'type':'result','subtype':'success','is_error':False,'result':'ok','usage':{'input_tokens':10,'output_tokens':5}}), flush=True)\n",
                encoding="utf-8",
            )
            fake.chmod(0o755)
            events = []
            h = ClaudeCodeSubHarness(executable=str(fake))
            log_path = root / "traj.jsonl"
            res = await h.run(SubAgentSpec(agent_id="a1", prompt="go", workspace=root, log_path=log_path), on_event=events.append)
            self.assertEqual(res.status, "completed")
            self.assertEqual(res.session_id, "s1")
            self.assertEqual(res.input_tokens, 10)
            saved = log_path.read_text(encoding="utf-8")
            self.assertNotIn("thinking_tokens", saved)
            self.assertEqual(sum(1 for e in events if e.kind == "session"), 1)
