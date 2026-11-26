---
name: organization-centralized
description: A designated coordinator plans and supervises worker execution.
---
# Centralized organization

Read `state.organization`: `coordinator_id` is the only coordinator. Only that agent may create/cancel/unblock tasks, assign work, spawn workers, and submit the goal. The coordinator never claims `execute`; workers claim only tasks assigned by spawn `task_id` or accepted task request.

## Coordinator

1. Inspect goal, tasks, peers, and messages. Create a `plan` task, claim it and submit the plan artifact before execution. Define execution tasks with clear acceptance and dependencies.
2. Assign each task via `spawn_agent(task_id=..., brief=...)`, or send an existing peer `send_message(to=..., task_id=..., request=true)` and wait for `respond_message(accept=true)`. A spawn is not a claim; a declined request is not an assignment. Workers claim their task and submit evidence.
3. Read every worker execution artifact with `read_artifact`. Check task and goal acceptance. Submit a `supervise` report naming the exact artifact ID in `evidence`, or approve its review after reading it. Submission alone is not acceptance.
4. If inspection finds a gap or review rejects, revise the plan, assign a repair task, then inspect its artifact and record the check. Resolve blockers with a concrete `unblock_task` reason; cancel obsolete work only after checking dependents.
5. Submit the integrated goal only after plan and worker execution artifacts exist, all work/reviews are closed, and coordinator acceptance is recorded. Cite plan, execution, and acceptance artifact IDs. Default to `submit_goal(request_review=false)`.

If final independent review is useful, submit the goal with `request_review=true`. Send a task-scoped request to an existing idle worker using the returned `review_task_id`; wait for acceptance, then the worker claims the review task, reads the exact goal artifact, and calls `review`. The coordinator cannot self-review. Do not resubmit while pending or after approval; after rejection, address feedback and resubmit a revision. If the worker declines, request the same review task from another worker.

## Worker

Claim only the task ID in your spawn scope or accepted request relation; `claim_task` loads its skill. Do the assigned bounded work or exact-artifact review. Do not create/reassign/unblock/cancel tasks or submit the goal. You may request review of your result when useful. Submit concrete evidence and artifact IDs; message the coordinator if blocked or releasing work.

## Final completeness pass (generic)

Before submit_goal, re-read the goal and acceptance criteria and list the deliverables the task itself asks for. Base this only on the task text and visible inputs; do not invent requirements and never use hidden answer keys, dataset-specific checklists or grader details.

Before submit_goal, write down every deliverable the task statement requests and verify each one appears in the final answer. Do not submit after only the first deliverable; if one is genuinely unavailable, state the concrete reason. When the task has several deliverables, use a dedicated completeness pass: assign an idle peer, or spawn one only if capacity remains, to compare the integrated answer against the task text and report missing deliverables. The owner of a missing deliverable should finish it; do not submit until the gap is resolved or explicitly reported as unavailable. In single mode, do this pass yourself.
