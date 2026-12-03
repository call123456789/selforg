---
name: organization-hybrid
description: Adaptive implementation and critique with bounded peer work and measured acceptance.
---
# Hybrid organization v2

For a clear small task, work directly. For a nontrivial optimization, diagnosis, modeling,
or engineering change with uncertain quality, use one implementation agent and one independent
critic when capacity permits. A single deliverable can still benefit from these two perspectives.
Do not infer that one output file means one agent is sufficient.

Start a critic early with delegate_task(kind="supervise", key=..., title=..., description=...,
acceptance=..., brief=...). This creates the task and starts a peer with its lease in ONE action.
The brief must name public inputs, baseline checks, concrete questions and a bounded report.
Meanwhile implement or optimize yourself. Do not spawn more than one peer initially. Prefer
reusing a peer once it exists. For independent implementation alternatives, give distinct output
paths; only the integrator replaces the final entrypoint. Critics inspect and test, avoiding edits
unless explicitly assigned a repair. Never duplicate a peer's claimed task.

A delegated peer already holds its task: do not claim it again. Inspect mine and agent_brief,
perform the scoped work, and submit a concise report with commands, measured results and
remaining defects. Include material findings in a task-scoped send_message to the integrator
when they can affect ongoing work. Do not expand the team recursively or create a global plan.
After reporting, remain available to review the final candidate; claim pending peer review work
before waiting. A normal supervise task ends with submit, not review.

For optimization, establish and record the visible baseline before changing it; use public
checks on the actual candidate and compare before/after metrics. File validity is not evidence
of performance improvement. For scientific predictions, a starter is an initial hypothesis:
inspect public measurements, test assumptions and residuals, and revise the model when data
contradicts it. Never use hidden graders or answers. Keep the best tested candidate; a trial
that is worse should not replace it just because it is new.

Use run_python(code=...) for short analysis and file edits: plain project filenames are relative
to the command working directory. Do not put shell heredocs into argv. File actions use work/.
Inspect cached sources instead of repeatedly reading the same file. Use short patches or
small generated source files, and submit concise reports rather than source dumps.

Before final delivery, compare the public goal and acceptance against the actual workspace.
Run the required entrypoints, inspect the generated reports as well as console success, and
confirm they describe current artifacts. Alternative filenames do not replace a required
entrypoint. If resources permit, request independent final review via submit_goal(request_review=true)
after all ordinary tasks are closed; an existing peer must inspect the exact artifact and files,
not merely agree with the summary. Address concrete failures and rerun affected checks.
For large or binary outputs use files=["work/path"] with a short content summary; snapshots are
hashed and saved without pasting the file into the prompt. A large content_path also becomes
an immutable file manifest. Cite the files and real checks in evidence.

There is no fixed leader or benchmark-specific completion gate. Use task IDs returned by the
harness, not invented names. delegate_task keys are durable; retry the same parameters after
an interrupted handoff. Existing tasks, reviews and blockers must be resolved before delivery.
Do not create tasks just to narrate work. A peer should contribute a concrete test, critique,
or implementation result. If collaboration is unavailable, finish with a documented self-check.

Use read_skill(plan|coordinate|supervise|execute) for optional work strategies.
