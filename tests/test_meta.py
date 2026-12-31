from __future__ import annotations

import asyncio
from pathlib import Path
import tempfile
import unittest

from selforg.coord import Board
from selforg.meta import MetaRunner
from selforg.state_port import InMemoryStateBackend, SQLiteStateBackend
from selforg.subharness import SubAgentEvent, SubAgentResult
from selforg.subharness.claude import ClaudeCodeSubHarness
from selforg.subharness.pi import PiSubHarness


class FakeHarness:
    def __init__(self, script, kind="fake", capabilities=frozenset()):
        self.kind = kind
        self.capabilities = capabilities
        self.script = script

    def build_argv(self, spec):
        return []

    async def run(self, spec, on_event=None):
        return await self.script(self, spec, on_event)


def ok_result(spec, text="done"):
    return SubAgentResult(status="completed", exit_code=0, final_text=text, session_id=f"s-{spec.agent_id}")


def usage_ev(inp, out, cost=None):
    return SubAgentEvent("usage", {"input_tokens": inp, "output_tokens": out, "cost_usd": cost})


class MetaRunnerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    async def test_single_writes_workspace_without_task_board(self):
        calls = []

        async def script(h, spec, on_event):
            calls.append(spec)
            (spec.workspace / "answer.txt").write_text("42", encoding="utf-8")
            return ok_result(spec)

        backend = InMemoryStateBackend()
        runner = MetaRunner(self.base / "single", backend,
                            {"goal": "2+2", "acceptance": "4", "organization": "single",
                             "subharness": "fake", "max_seconds": 5, "shared_workspace": True},
                            subharness_factory=lambda kind: FakeHarness(script, kind="fake",
                                                                       capabilities=frozenset({"mcp"})))
        summary = await runner.run()
        self.assertEqual(summary["reason"], "completed")
        self.assertEqual(summary["status"], "completed")
        self.assertEqual(summary["agents_started"], 1)
        self.assertEqual((self.base / "single" / "work" / "shared" / "answer.txt").read_text(), "42")
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0].mcp_servers, {})
        self.assertIn("Single native agent", calls[0].prompt)

    async def test_single_transient_crash_is_retried_and_recovers(self):
        calls = []

        async def script(h, spec, on_event):
            self.assertEqual(spec.append_log, bool(calls))
            calls.append(spec.prompt)
            if len(calls) == 1:
                on_event(usage_ev(1000, 50, 0.01))
                return SubAgentResult(status="error", exit_code=1, stderr_tail="temporary disconnect")
            on_event(usage_ev(2000, 80, 0.02))
            return SubAgentResult(status="completed", exit_code=0, final_text="recovered")

        backend = InMemoryStateBackend()
        runner = MetaRunner(self.base / "retry-ok", backend, {
            "goal": "g", "acceptance": "a", "organization": "single", "subharness": "fake",
            "max_seconds": 10, "subharness_retries": 1, "subharness_retry_delay": 0,
        }, subharness_factory=lambda kind: FakeHarness(script, kind="fake"))
        summary = await runner.run()
        self.assertEqual(summary["reason"], "completed")
        self.assertEqual(summary["status"], "completed")
        self.assertEqual(len(calls), 2)
        self.assertIn("Recovery notice", calls[1])
        self.assertEqual(summary["usage"]["input_tokens"], 3000)
        self.assertEqual(summary["usage"]["output_tokens"], 130)
        self.assertAlmostEqual(summary["cost_usd"], 0.03)

    async def test_single_crash_is_not_labeled_completed_and_logs_stderr(self):
        async def script(h, spec, on_event):
            return SubAgentResult(status="error", exit_code=1, final_text="", stderr_tail="Traceback: fatal socket error")

        backend = InMemoryStateBackend()
        run_dir = self.base / "single-crash"
        runner = MetaRunner(run_dir, backend, {
            "goal": "g", "acceptance": "a", "organization": "single", "subharness": "fake", "max_seconds": 5, "subharness_retries": 0,
        }, subharness_factory=lambda kind: FakeHarness(script, kind="fake"))
        summary = await runner.run()
        self.assertEqual(summary["reason"], "subharness_error")
        self.assertEqual(summary["status"], "paused")
        self.assertEqual(summary["agent_results"]["agent-1"]["exit_code"], 1)

    async def test_subharness_exit_event_records_stderr_on_sqlite(self):
        async def script(h, spec, on_event):
            return SubAgentResult(status="error", exit_code=1, stderr_tail="boom stderr detail")

        from selforg.state_port import SQLiteStateBackend
        run_dir = self.base / "sqlite-crash"
        run_dir.mkdir(parents=True, exist_ok=True)
        store_backend = SQLiteStateBackend(run_dir)
        store_backend.initialize("g", "a", max_agents=1, organization="single")
        runner = MetaRunner(run_dir, store_backend, {
            "goal": "g", "acceptance": "a", "organization": "single", "subharness": "fake", "max_seconds": 5, "subharness_retries": 0,
        }, subharness_factory=lambda kind: FakeHarness(script, kind="fake"))
        summary = await runner.run()
        self.assertEqual(summary["reason"], "subharness_error")
        with store_backend.store.tx() as c:
            rows = c.execute("SELECT data FROM events WHERE kind='subharness_exit'").fetchall()
        import json as _json
        data = _json.loads(rows[-1]["data"])
        self.assertEqual(data["exit_code"], 1)
        self.assertIn("boom stderr detail", data["stderr_tail"])

    async def test_hybrid_spawn_and_goal_delivery_on_both_ports(self):
        for label, backend in [("sqlite", SQLiteStateBackend(self.base / "s-run")),
                               ("memory", InMemoryStateBackend())]:
            backend.initialize("Implement feature", "all tests pass", max_agents=4, organization="hybrid")
            spawned = []

            async def script(h, spec, on_event):
                b = Board(backend, spec.agent_id)
                if spec.agent_id == "agent-1":
                    task = b.create_task("shard-a", "Shard A", "do shard A", "done", kind="execute")
                    b.spawn("peer-a", "need parallel shard", "Work on shard A and submit", task_id=task["id"])
                    for _ in range(60):
                        snap = backend.snapshot("agent-1")
                        t = next(x for x in snap["tasks"] if x["id"] == task["id"])
                        if t["status"] == "done":
                            break
                        await asyncio.sleep(0.05)
                    for t in backend.snapshot("agent-1")["tasks"]:
                        if t["status"] in ("ready", "claimed") and t.get("owner") in (None, "agent-1"):
                            c = b.claim(t["id"]) if t["status"] != "claimed" else t
                            b.submit(t["id"], c["lease"], "integrated", summary="integrated done")
                    b.goal_submit(content="final integrated answer", summary="all done",
                                  evidence=["shard A done"])
                    on_event(usage_ev(50, 10, 0.05))
                    return ok_result(spec, "goal delivered")
                spawned.append((spec.agent_id, spec.prompt, spec.mcp_servers))
                snap = b.list_tasks()
                target = next((t for t in snap["tasks"] if t.get("claimable") and t["title"] == "Shard A"), None)
                if target is None:
                    target = next((t for t in snap["tasks"] if t.get("claimable")), None)
                if target:
                    c = b.claim(target["id"])
                    b.submit(target["id"], c["lease"], "peer deliverable", summary="shard done")
                return ok_result(spec, "peer finished")

            factory = lambda kind: FakeHarness(script, kind=kind, capabilities=frozenset())
            run_dir = self.base / f"hyb-{label}"
            runner = MetaRunner(run_dir, backend, {
                "goal": "Implement feature", "acceptance": "all tests pass", "organization": "hybrid",
                "subharness": "fake", "max_seconds": 8.0, "shared_workspace": True,
            }, subharness_factory=factory)
            summary = await runner.run()
            self.assertEqual(summary["reason"], "completed", f"{label}: {summary}")
            self.assertEqual(summary["agents_started"], 2)
            self.assertEqual(len(spawned), 1)
            self.assertIn("Work on shard A", spawned[0][1])
            self.assertEqual(spawned[0][2], {})
            self.assertTrue((run_dir / "submitted" / "READY").is_file())
            self.assertTrue((run_dir / "submitted" / "work" / "shared").is_dir())
            self.assertAlmostEqual(summary["cost_usd"], 0.05)

    async def test_shutdown_grace_lets_agent_emit_final_usage_after_goal_done(self):
        async def script(h, spec, on_event):
            b = Board(self._current_backend, spec.agent_id)
            # Close initial task and submit goal to set goal status done.
            for t in b.list_tasks()["tasks"]:
                c = b.claim(t["id"])
                b.submit(t["id"], c["lease"], "body", summary="ok")
            b.goal_submit(content="goal done", summary="delivered")
            # Simulate the brief post-tool summary generation before final usage event arrives.
            await asyncio.sleep(0.25)
            on_event(usage_ev(120, 30, 0.02))
            return ok_result(spec)

        self._current_backend = InMemoryStateBackend()
        runner = MetaRunner(self.base / "grace", self._current_backend, {
            "goal": "g", "acceptance": "a", "organization": "hybrid", "subharness": "fake",
            "max_seconds": 10, "shutdown_grace_seconds": 2.0, "subharness_retries": 0,
        }, subharness_factory=lambda kind: FakeHarness(script, kind="fake"))
        summary = await runner.run()
        self.assertEqual(summary["reason"], "completed")
        self.assertEqual(summary["agent_results"]["agent-1"]["status"], "completed")
        self.assertEqual(summary["usage"]["input_tokens"], 120)

    async def test_unfinished_agents_do_not_produce_fake_snapshot(self):
        async def script(h, spec, on_event):
            return ok_result(spec, "exited early without goal submit")

        backend = InMemoryStateBackend()
        run_dir = self.base / "incomplete"
        runner = MetaRunner(run_dir, backend, {
            "goal": "g", "acceptance": "a", "organization": "hybrid",
            "subharness": "fake", "max_seconds": 5.0,
        }, subharness_factory=lambda kind: FakeHarness(script, kind="fake"))
        summary = await runner.run()
        self.assertEqual(summary["reason"], "native_finished_incomplete")
        self.assertFalse((run_dir / "submitted").exists())
        self.assertEqual(summary["status"], "paused")

    async def test_token_budget_cancels_running_agents(self):
        cleaned = []

        async def script(h, spec, on_event):
            try:
                for i in range(100):
                    on_event(usage_ev(100 * (i + 1), 0))
                    await asyncio.sleep(0.05)
                return ok_result(spec)
            except asyncio.CancelledError:
                cleaned.append(spec.agent_id)
                raise

        backend = InMemoryStateBackend()
        run_dir = self.base / "budget"
        runner = MetaRunner(run_dir, backend, {
            "goal": "g", "acceptance": "a", "organization": "hybrid",
            "subharness": "fake", "max_seconds": 20.0, "max_tokens": 150,
        }, subharness_factory=lambda kind: FakeHarness(script, kind="fake"))
        summary = await runner.run()
        self.assertEqual(summary["reason"], "budget_exhausted")
        self.assertEqual(cleaned, ["agent-1"])
        self.assertGreaterEqual(summary["usage"]["input_tokens"], 150)
        self.assertFalse((run_dir / "submitted").exists())

    async def test_time_budget_stops_agents(self):
        async def script(h, spec, on_event):
            await asyncio.sleep(60)
            return ok_result(spec)

        backend = InMemoryStateBackend()
        runner = MetaRunner(self.base / "time", backend, {
            "goal": "g", "acceptance": "a", "organization": "hybrid",
            "subharness": "fake", "max_seconds": 0.4,
        }, subharness_factory=lambda kind: FakeHarness(script, kind="fake"))
        summary = await runner.run()
        self.assertEqual(summary["reason"], "time_budget_exhausted")
        self.assertEqual(summary["status"], "paused")

    def test_prompt_and_mcp_config_by_capability(self):
        backend = InMemoryStateBackend()
        runner = MetaRunner(self.base / "prompt", backend, {
            "goal": "g", "acceptance": "a", "organization": "hybrid", "subharness": "claude",
        })
        mcp_prompt = runner.build_prompt({"id": "agent-1", "brief": "do it"})
        self.assertIn("MCP tools from server `board`", mcp_prompt)
        cfg = runner.mcp_servers_for("agent-1", ClaudeCodeSubHarness())
        self.assertEqual(cfg["board"]["env"]["SELFORG_AGENT_ID"], "agent-1")
        self.assertEqual(cfg["board"]["args"], ["-m", "selforg.mcp_board"])

        runner.kind = "pi"
        cli_prompt = runner.build_prompt({"id": "agent-2", "brief": "do part"})
        self.assertIn("selforg.coord_cli", cli_prompt)
        self.assertIn("SELFORG_AGENT_ID=agent-2", cli_prompt)
        self.assertEqual(runner.mcp_servers_for("agent-2", PiSubHarness()), {})

    async def test_hybrid_guide_follows_invitation_and_shared_deadline(self):
        calls = {}

        async def script(h, spec, on_event):
            calls[spec.agent_id] = spec
            return ok_result(spec)

        backend = InMemoryStateBackend()
        runner = MetaRunner(self.base / "hybrid", backend, {
            "goal": "combine outputs", "organization": "hybrid",
            "subharness": "fake", "shared_workspace": False,
        }, subharness_factory=lambda kind: FakeHarness(script, capabilities={"mcp"}))
        runner.prepare()
        Board(backend, "agent-1").spawn("scope", "independent", "Check component B")
        await runner.run()
        initial, invited = calls["agent-1"], calls["agent-2"]
        self.assertIn("Find work that can begin now", initial.prompt)
        self.assertNotIn("Find work that can begin now", invited.prompt)
        self.assertIn("invited peer", invited.prompt)
        self.assertIn("Check component B", invited.prompt)
        self.assertIn("private to you", invited.prompt)
        deadline = initial.env["SELFORG_TEAM_DEADLINE"]
        self.assertEqual(invited.env["SELFORG_TEAM_DEADLINE"], deadline)
        self.assertEqual(invited.mcp_servers["board"]["env"]["SELFORG_TEAM_DEADLINE"], deadline)

    def test_pi_status_does_not_enable_discovery_or_override_user_extensions(self):
        from selforg.subharness import SubAgentSpec
        spec = SubAgentSpec("agent-1", "goal", self.base)
        pi = PiSubHarness(no_extensions=True, extensions=["user.ts"])
        self.assertNotIn("team_status.ts", " ".join(pi.build_argv(spec)))
        spec.env["SELFORG_TEAM_DEADLINE"] = "1000"
        self.assertNotIn("team_status.ts", " ".join(pi.build_argv(spec)))
        spec.backend_options["hybrid_status"] = True
        argv = pi.build_argv(spec)
        self.assertIn("--no-extensions", argv)
        self.assertIn("user.ts", argv)
        self.assertEqual(sum(arg.endswith("team_status.ts") for arg in argv), 1)
        self.assertTrue(next(Path(a) for a in argv if a.endswith("team_status.ts")).is_file())
        spec.backend_options["hybrid_status"] = False
        self.assertNotIn("team_status.ts", " ".join(PiSubHarness().build_argv(spec)))


if __name__ == "__main__":
    unittest.main()
