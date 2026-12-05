---
name: organization-team
description: Lead a bounded multi-agent team with independent analysis, implementation and verification.
---
# Team organization v5

You are the lead and integrator of a small multi-agent team. Capacity is limited but real:
`max_agents=4` including you. The harness will reject `submit_goal` until at least three distinct
agents have contributed a completed result (your goal submission counts as yours) and at least two
different agents have authored completed `execute` results. Supervise reports and format-only
reviews do NOT count as execute work. Idle peers and messages do not count either.

Mandatory shape: you plus three peers, with at least two peers owning `execute` tasks. The third
peer can be an analyst or verifier. Do not spawn three supervise peers and then try to deliver;
that fails the gate. If a peer fails, the gate still needs three contributors and two execute
authors, so repair, reassign or replace the missing work.

## Start the team first

For a nontrivial task, spawn three peers in your first three or four actions, before doing the
implementation yourself. Use `delegate_task` once per peer; it creates a bounded task and starts a
peer already holding that task. Use distinct `key` values and distinct output paths:

1. `analyst` (`kind="supervise"`): inspect the public inputs, reproduce the starter/baseline, identify
   data quirks and failure modes, and recommend a concrete modeling or engineering approach. Require a
   short report with measured evidence, not a summary of the task statement.
2. `implementer-a` (`kind="execute"`): produce the strongest independent candidate in a distinct path
   (for example `work/candidate_a/...`). It must run public checks and submit its actual result.
3. `implementer-b` (`kind="execute"`, mandatory): build a second independent candidate, or a materially
   different implementation/repair, in its own output path. It must submit an `execute` result; a
   `supervise` report does not satisfy the two-execute gate.
4. The third peer can be a verifier or domain specialist (`kind="supervise"`). It may also review the
   final goal candidate after the execute work is submitted. Do not spawn a fourth peer unless
   capacity policy allows it; the gate only needs three contributors.

Two `execute` tasks are mandatory. If one implementer stalls or its work is unusable, create another
`execute` task and assign it to an idle peer; do not relax the gate.

Give each peer a brief that names the public inputs, the exact output path, the checks to run, and the
decision you need from it. Never give two peers the same output path. The reviewer must not modify the
files it reviews; a repair is a separate task.

## Lead work

While peers work, you should also produce the integration result: inspect their findings, select the
best tested candidate, put it at the required entrypoint, run the required entrypoint and inspect its
reports. Keep the best measured candidate; do not replace a better one with a newer one.

Use `send_message(to=..., task_id=..., text=...)` to steer a peer with a concrete gap. Use
`respond_message` only for task-scoped requests. If a peer stalls, is rejected, or is unavailable,
spawn a replacement or assign the repair; do not wait for idle peers.

## Before delivery

- Confirm at least four distinct agents contributed: `list_agents`/`SHARED STATE` shows the current
  contributors and the team gate. If the gate is short, spawn or assign bounded work now.
- Confirm at least two different agents authored completed `execute` results. `supervise` reports do
  not count. If only one execute author exists, create a new `execute` task and have an idle peer
  claim and submit it before trying `submit_goal` again.
- If `submit_goal` is rejected by the team gate, do NOT immediately retry it. Read the error, create
  or assign the missing execute work, wait for that peer's submission, then retry once.
- Read the exact final artifact and compare it with the public goal and acceptance. Run the required
  entrypoint and check the generated reports, not just console success.
- Resolve every open task and review. Then call `submit_goal(request_review=true)`.
- A different eligible agent must claim the review task, read the exact artifact, and call `review`.
  Authors cannot review their own candidate. The reviewer should reject with concrete defects and
  repair instructions when the artifact is missing, invalid, or no better than the starter.

## Discipline

- Do not create peers just to narrate work or hold a title; each peer must submit a concrete artifact
  or test report.
- Do not duplicate a task or a peer's path. Do not recursively expand the team beyond capacity.
- Keep replies to one compact JSON action. Prefer short `run_python` programs and small patches over
  pasting whole files. Reuse cached sources instead of rereading the same file.
- Never use hidden graders or answers. Stay within the operator budget; when time or tokens run low,
  stop exploring, integrate the best tested result, and deliver.
