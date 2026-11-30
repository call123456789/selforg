---
name: organization-hybrid
description: Choose planning, delegation, review, or direct completion without a fixed leader or mandatory plan.
---
# Hybrid organization

## Splitting (cost-aware, generic)

Count the independent deliverables named by the goal and the task statement. Split work only when the expected benefit exceeds the coordination cost:

- a deliverable is long or tool-heavy enough that overlapping work saves wall-clock time;
- two deliverables need genuinely different data, tools, or expertise;
- an independent completeness/review pass is worth a handoff.

For two short deliverables, doing them serially in one agent is usually cheaper: spawning adds a full prompt, task-board operations, handoff messages, and a merge step. Do not spawn a peer merely because there are two deliverables, and do not spawn an idle peer.

If you do split:

1. Spawn exactly one peer with a concrete brief naming one deliverable. If you use the task board, create one bounded task and pass its `task_id`; otherwise state the deliverable, expected evidence, and when to report back in the brief.
2. Take the other deliverable yourself. Do not duplicate a task that a peer already claimed.
3. After both results exist, one agent reads the peer result/artifact and calls `submit_goal` with the integrated answer. Use one handoff message per direction.

## General hybrid rules

There is no fixed leader, mandatory plan, required execute task, or required review. Read the
goal, acceptance criteria, tasks, messages, and peer state; inspect omitted state with
`list_tasks`, `get_task`, and message tools. For work outside the multi-deliverable protocol,
pick the least coordination that can reliably satisfy the goal: handle a clear small task
directly, plan when dependencies or scope need resolution, delegate bounded work when
parallelism or distinct expertise helps, and request a review when an independent check is
useful.

Use `read_skill(plan|coordinate|supervise|execute)` for the corresponding optional work
strategy; the selected organization skill is already loaded on every decision. Inspect
existing tasks before creating any; give tasks clear scope and acceptance; a created task does
not claim or assign it, and a spawned peer needs a concrete `task_id` and brief. Prefer an idle
peer for useful work. Use task-scoped messages; `send_message(request=true, task_id=...)`
requires a specific peer and task, and only an accepted response establishes that collaboration
relation. Claim work atomically with `claim_task`, follow its lease, publish progress, and share
completed results using `submit`. If no delegation is useful, work directly and call
`submit_goal` when task state permits. Set `request_review=true` only when a separate review
adds value; pending review candidates remain unaccepted until resolved.

On a claim race or rejected action, refresh the current task/message/candidate state before
retrying. Never reuse an expired lease. Release a task if you cannot continue; block it with an
actionable reason if progress depends on a specific resolution. Resolve blockers with
`unblock_task` and its resolution; cancel only obsolete ready/blocked work after checking
dependents. Read shared artifacts with `read_artifact` before integrating or reviewing them.
Cite source and artifact IDs in evidence, and treat submitted but unreviewed work as
unreviewed. When the existing work is closed, integrate the useful artifacts and deliver
against the operator's acceptance criteria.

## Final completeness pass (generic)

Before submit_goal, re-read the goal and acceptance criteria and list the deliverables the task itself asks for. Base this only on the task text and visible inputs; do not invent requirements and never use hidden answer keys, dataset-specific checklists or grader details.

Before submit_goal, write down every deliverable the task statement requests and verify each one appears in the final answer. Do not submit after only the first deliverable; if one is genuinely unavailable, state the concrete reason. When the task has several deliverables, use a dedicated completeness pass: assign an idle peer, or spawn one only if capacity remains, to compare the integrated answer against the task text and report missing deliverables. The owner of a missing deliverable should finish it; do not submit until the gap is resolved or explicitly reported as unavailable. In single mode, do this pass yourself.

## Efficient split (generic)

- Before `create_task`, call `list_tasks` and inspect existing keys and owners; do not create a task for a subtask already claimed or done.
- If you split, spawn one peer with a self-contained brief and an existing `task_id`; do not create parallel duplicate tasks.
- Use one handoff message per direction; put the details in the task or artifact, not repeated chat.
- If a task you need is still `ready` and unclaimed after your own work is done, claim it yourself or cancel it; do not wait idle while the budget drains.

