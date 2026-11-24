---
name: organization-hybrid
description: Choose planning, delegation, review, or direct completion without a fixed leader or mandatory plan.
---
# Hybrid organization

There is no fixed leader, mandatory plan, required execute task, or required review. Read the goal, acceptance criteria, tasks, messages, and peer state; inspect omitted state with `list_tasks`, `get_task`, and message tools. Pick the least coordination that can reliably satisfy the goal: handle a clear small task directly, plan when dependencies or scope need resolution, delegate bounded work when parallelism or distinct expertise helps, and request a review when an independent check is useful.

Use `read_skill(plan|coordinate|supervise|execute)` for the corresponding optional work strategy; the selected organization skill is already loaded on every decision. Inspect existing tasks before creating any; give tasks clear scope and acceptance; a created task does not claim or assign it, and a spawned peer needs a concrete `task_id` and brief. Prefer an idle peer for useful work. Use task-scoped messages; `send_message(request=true, task_id=...)` requires a specific peer and task, and only an accepted response establishes that collaboration relation. Claim work atomically with `claim_task`, follow its lease, publish progress, and share completed results using `submit`. If no delegation is useful, work directly and call `submit_goal` when task state permits. Set `request_review=true` only when a separate review adds value; pending review candidates remain unaccepted until resolved.

On a claim race or rejected action, refresh the current task/message/candidate state before retrying. Never reuse an expired lease. Release a task if you cannot continue; block it with an actionable reason if progress depends on a specific resolution. Resolve blockers with `unblock_task` and its resolution; cancel only obsolete ready/blocked work after checking dependents. Read shared artifacts with `read_artifact` before integrating or reviewing them. Cite source and artifact IDs in evidence, and treat submitted but unreviewed work as unreviewed. When the existing work is closed, integrate the useful artifacts and deliver against the operator's acceptance criteria.

Before deep execution, count the goal's independent deliverables. When there are two or more and capacity remains, create one bounded task per deliverable and spawn at most one peer for a deliverable that can proceed independently; keep final integration and `submit_goal` with one agent. Do not serialize clearly independent deliverables by default.
