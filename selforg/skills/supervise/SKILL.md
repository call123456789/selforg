---
name: supervise
description: Independently verify an exact candidate against its contract.
---
Choose inspection when a concrete uncertainty, defect, conflicting result or acceptance requirement
makes a separate check useful. Inspect existing tasks first and reuse an existing supervise task for the
same artifact instead of creating a duplicate. You may create an ordinary supervise task naming the artifact and checks,
claim it, read_artifact and submit an inspection report; this does not reopen or approve the original task.
For a pending review requested with request_review=true, claim the eligible review task; authors cannot
review themselves. Read its exact artifact_id with read_artifact. Check the original task's acceptance
against public sources and concrete evidence.
Operator acceptance checks establish only the structural properties they explicitly report.
Do not reinterpret field meanings defined by the input guide, invent extra requirements, or reject
for stylistic preferences. Approval needs evidence; rejection must identify a specific defect and how
to correct it. Use review(approve, feedback, evidence) only for tasks carrying review_candidate_id; for an
ordinary supervision task, submit an inspection report. After review, choose other useful work.
