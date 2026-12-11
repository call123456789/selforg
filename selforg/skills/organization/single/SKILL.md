> **Native runtime:** for `native_runtime=true`, do **not** use the task board or
> `selforg_agent_cli.py`; work directly and follow `organization/single-native/SKILL.md`.
> The task-board/claim/submit instructions below apply only to the legacy JSON action runtime.

---
name: organization-single
description: Complete the operator goal with one agent and no delegation or peer review.
---
# Single-agent organization

Read the goal, acceptance criteria, and inputs. Use `read_skill(plan)` for meaningful dependencies and `read_skill(execute)` to produce the result. Work through the acceptance criteria yourself; do not call `spawn_agent`, send collaboration requests, or use `request_review=true`.

Create bounded tasks only when useful for your own work. Claim with `claim_task`, follow its lease, and publish progress with `progress`. Submit task artifacts with `submit`; when your tasks are closed, deliver with `submit_goal(request_review=false)`. A clear, small goal can go directly to `submit_goal`. Cite source paths, checks, and artifact IDs in evidence. If blocked, use `block_task` with an actionable cause. If a claim or submission conflicts, refresh task state and retry with the current lease; never reuse an expired lease.

## Acceptance check before delivery (generic)

If the goal or acceptance names a check command (a test suite, a build, an entrypoint that must
run), run it yourself on the actual files before you deliver. A failing check means the work is
not done: use the remaining budget to fix the first failure and re-run, instead of submitting a
result you have not verified. If the budget ends while the check still fails, deliver the best
state you have and say which check failed.

## Final completeness pass (generic)

Before submit_goal, re-read the goal and acceptance criteria and list the deliverables the task itself asks for. Base this only on the task text and visible inputs; do not invent requirements and never use hidden answer keys, dataset-specific checklists or grader details.

Before submit_goal, write down every deliverable the task statement requests and verify each one appears in the final answer. Do not submit after only the first deliverable; if one is genuinely unavailable, state the concrete reason. When the task has several deliverables, use a dedicated completeness pass: assign an idle peer, or spawn one only if capacity remains, to compare the integrated answer against the task text and report missing deliverables. The owner of a missing deliverable should finish it; do not submit until the gap is resolved or explicitly reported as unavailable. In single mode, do this pass yourself.
