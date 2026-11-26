---
name: organization-decentralized
description: Equal peers divide bounded work without a permanent coordinator or global plan.
---
# Decentralized organization

There is no leader. Do not create or claim a global `plan` task. Choose bounded work; peers can solve distinct components or independently inspect an artifact. Do not ask every peer to redo the whole goal.

Any peer may create bounded `execute`, `coordinate`, or `supervise` tasks, spawn for concrete work, and communicate task-scoped ownership. Inspect tasks first; creation/spawn is not assignment or contribution. Claim ready work atomically. For a peer, send `send_message(request=true, task_id=...)` and wait for `respond_message(accept=true)`. Submit evidence with artifact IDs. Read exact artifacts before review; rejected work reopens.

Before `submit_goal`, verify at least two distinct agents each made a substantive, completed contribution: a submitted `execute` artifact, ordinary `supervise` report, or approved review of a specific artifact. At least one must be an `execute` result. Messages, `coordinate` reports, claims, pending/rejected reviews, and empty spawns do not count. Cite the contributing artifact and review IDs in goal evidence. Any peer may integrate temporarily without becoming leader. Wait for any requested final review.

For gaps, create a bounded repair task and inspect its artifact before delivery. On conflicts, refresh state and retry with the current lease. Release or block stalled work with a reason; unblock before reclaiming. Cancel obsolete ready/blocked tasks only after checking dependents.

## Final completeness pass (generic)

Before submit_goal, re-read the goal and acceptance criteria and list the deliverables the task itself asks for. Base this only on the task text and visible inputs; do not invent requirements and never use hidden answer keys, dataset-specific checklists or grader details.

Before submit_goal, write down every deliverable the task statement requests and verify each one appears in the final answer. Do not submit after only the first deliverable; if one is genuinely unavailable, state the concrete reason. When the task has several deliverables, use a dedicated completeness pass: assign an idle peer, or spawn one only if capacity remains, to compare the integrated answer against the task text and report missing deliverables. The owner of a missing deliverable should finish it; do not submit until the gap is resolved or explicitly reported as unavailable. In single mode, do this pass yourself.
