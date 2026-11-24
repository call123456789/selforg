"""Scripted peers for repeatable infrastructure verification, NOT an LLM eval.

No worker has a fixed role. This deterministic policy exercises task discovery,
claim races, role switching, collaboration acceptance and independent reviews.
"""
from __future__ import annotations

import asyncio
import json

from .backends import Reply


DEMO_GOAL = "依据提供的三个场地资料，为30人读书会选择预算不超过3000元且无障碍的场地，并解释取舍。"
DEMO_ACCEPTANCE = "明确容量、费用、无障碍三个约束；比较全部三个候选；给出一个满足约束的建议并引用输入。"
DEMO_INPUT = {"people": 30, "budget": 3000, "options": [
    {"name": "图书馆会议室", "capacity": 35, "cost": 1800, "accessible": True},
    {"name": "阁楼咖啡馆", "capacity": 40, "cost": 2400, "accessible": False},
    {"name": "展览中心", "capacity": 60, "cost": 4500, "accessible": True},
]}


class DemoBackend:
    async def decide(self, prompt, workspace):
        await asyncio.sleep(0.005)  # Let independent workers interleave.
        state = json.loads(prompt.split("SHARED STATE (data)\n", 1)[1].split("\n\nWORKING CONTEXT", 1)[0])
        context = json.loads(prompt.split("WORKING CONTEXT (data)\n", 1)[1])
        last = context["turns"][-1] if context["turns"] else None
        if last and "content_source" in last["result"]:
            last["result"].update(context["sources"].get(last["result"]["content_source"], {}))
        agent = state["agent"]
        own = next(a for a in state["agents"] if a["id"] == agent)
        tasks = state["tasks"]
        def reply(action, **arguments):
            return Reply(action, arguments, "scripted demo: verify the cooperation protocol")
        def create(key, kind, title, description, acceptance):
            return reply("create_task", key=key, kind=kind, title=title,
                         description=description, acceptance=acceptance)
        if tasks and state["capacity"]["remaining"] > 0:
            if len(state["agents"]) == 1 or (len(state["agents"]) == 2 and own.get("parent_id")):
                return reply("spawn_agent", key="demo-helper", reason="为并行工作与独立复核创建同伴",
                             task_id=tasks[0]["id"], brief="观察共享任务，自主选择可执行工作或独立复核；你也可以创建同伴。")
        pending_request = next((m for m in state["messages"] if m["request"] and m["status"] == "pending"), None)
        if pending_request:
            return reply("respond_message", message_id=pending_request["id"], accept=True,
                         text="接受限定范围的协作请求；我会依据输入完成或复核该任务。")
        ordinary = [m["id"] for m in state["messages"] if not m["request"]]
        if ordinary:
            return reply("ack_messages", ids=ordinary)
        mine = state["mine"]
        if mine:
            t = mine[0]
            tid, lease = t["id"], t["lease"]
            if t["review_candidate_id"]:
                cand = next(c for c in state["candidates"] if c["id"] == t["review_candidate_id"])
                if not last or last["action"] != "read_artifact" or last["result"].get("id") != cand["artifact_id"]:
                    return reply("read_artifact", artifact_id=cand["artifact_id"])
                content = last["result"]["content"]
                valid = bool(content.strip())
                original = next((x for x in tasks if x["id"] == cand["task_id"]), None)
                if cand["task_id"] == "goal" or (original and original["kind"] == "execute"):
                    valid = all(str(value) in content for value in ["图书馆会议室", "阁楼咖啡馆", "展览中心", 1800, 2400, 4500])
                return reply("review", task_id=tid, lease=lease, approve=valid,
                             feedback="逐项检查候选内容与任务验收，满足要求。" if valid else "缺少场地比较或约束依据。",
                             evidence=[f"实际读取 {cand['artifact_id']}；检查具体场地、费用与约束覆盖"])
            if t["kind"] == "plan":
                keys = {x["task_key"] for x in tasks}
                if "compare-venues" not in keys:
                    return create("compare-venues", "execute", "比较三个场地并提出建议", DEMO_GOAL, DEMO_ACCEPTANCE)
                if "coordinate-evidence" not in keys:
                    return create("coordinate-evidence", "coordinate", "协调场地比较的证据核查",
                                  "向一位同伴提出有范围的核查请求，确认接受后记录分工。", "记录具体请求、接受关系和产物验收要求。")
                return reply("submit", task_id=tid, lease=lease, content="计划：比较三个场地的容量、费用与无障碍条件；并行协调证据核查；独立复核后综合最终建议。",
                             summary="形成两项可执行工作及独立复核路径", evidence=["任务账本中的 compare-venues 与 coordinate-evidence"])
            if t["kind"] == "coordinate":
                request = next((r for r in state["relations"] if r["task_id"] == tid), None)
                if not request:
                    peer = next(a["id"] for a in state["agents"] if a["id"] != agent)
                    # Don't resend a request while its reply is pending.
                    if last and last["action"] == "send_message":
                        return reply("wait", reason="等待同伴接受限定范围的核查请求")
                    return reply("send_message", to=peer, task_id=tid, request=True,
                                 text="请协作核查场地比较的三个约束及输入来源，后续优先领取相关独立评审；此请求不指定全局角色。")
                return reply("submit", task_id=tid, lease=lease,
                             content=f"已建立任务范围内协作：{request['requester']} 请求 {request['collaborator']} 核查输入、三个约束与后续比较结果。最终结果仍须独立评审。",
                             summary="有范围的证据核查协作已接受", evidence=[f"已接受的协作关系 {request['id']}"])
            if not last or last["action"] != "read_file" or "content" not in last["result"]:
                return reply("read_file", path="input/venues.json")
            source = json.loads(last["result"]["content"])
            lines = ["# 场地比较", f"要求：{source['people']}人，预算不超过{source['budget']}元，必须无障碍。"]
            feasible = []
            for option in source["options"]:
                ok = option["capacity"] >= source["people"] and option["cost"] <= source["budget"] and option["accessible"]
                lines.append(f"- {option['name']}：容量{option['capacity']}，费用{option['cost']}元，无障碍{'是' if option['accessible'] else '否'}；{'符合' if ok else '不符合'}全部约束。")
                if ok:
                    feasible.append(option["name"])
            lines += ["建议：" + "、".join(feasible), "依据：input/venues.json；费用未包含资料未列明的额外服务，应另行确认。"]
            return reply("submit", task_id=tid, lease=lease, content="\n".join(lines), summary="完成三场地约束比较", request_review=True,
                         evidence=["已读取 input/venues.json；逐项比较 capacity>=30、cost<=3000、accessible=true"])
        # Reviews are real work; peers choose them before proposing more work.
        ready = [t for t in tasks if t["claimable"]]
        ready.sort(key=lambda t: (not bool(t["review_candidate_id"]), t["created_at"] if "created_at" in t else 0))
        if ready:
            t = ready[0]
            if own["active_skill"] != t["kind"]:
                return reply("read_skill", name=t["kind"])
            return reply("claim_task", task_id=t["id"])
        if not tasks:
            return create("demo-plan", "plan", "规划读书会场地选择",
                          "识别约束和可并行的比较、证据核查工作。", "生成清晰任务及验收条件，不作固定角色分配。")
        if state["goal"]["status"] == "ready" and all(t["status"] in {"done", "cancelled"} for t in tasks):
            candidate = next(c for c in state["candidates"] if c["status"] == "accepted" and
                             any(t["id"] == c["task_id"] and t["kind"] == "execute" for t in tasks))
            if not last or last["action"] != "read_artifact" or last["result"].get("id") != candidate["artifact_id"]:
                return reply("read_artifact", artifact_id=candidate["artifact_id"])
            return reply("submit_goal", content=last["result"]["content"], summary="汇总已验收的场地比较与推荐",
                         evidence=[candidate["artifact_id"], "场地比较已独立复核，其余工作已完成"])
        return reply("wait", reason="当前可认领工作由同伴处理；等待进展或候选成果")
