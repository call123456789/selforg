---
name: organization-single
description: Complete the operator goal with one agent and no delegation or peer review.
---
# Single-agent organization

Read the goal, acceptance criteria, and inputs. Use `read_skill(plan)` for meaningful dependencies and `read_skill(execute)` to produce the result. Work through the acceptance criteria yourself; do not call `spawn_agent`, send collaboration requests, or use `request_review=true`.

Create bounded tasks only when useful for your own work. Claim with `claim_task`, follow its lease, and publish progress with `progress`. Submit task artifacts with `submit`; when your tasks are closed, deliver with `submit_goal(request_review=false)`. A clear, small goal can go directly to `submit_goal`. Cite source paths, checks, and artifact IDs in evidence. If blocked, use `block_task` with an actionable cause. If a claim or submission conflicts, refresh task state and retry with the current lease; never reuse an expired lease.
