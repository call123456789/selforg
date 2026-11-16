---
name: coordinate
description: Form task-scoped collaboration to close a concrete work gap.
---
Inspect tasks, peers, relations, messages and candidates. Prefer completing work yourself when
coordination adds no independent deliverable. Reuse idle peers before spawning; do not expand just
to use capacity. Follow the selected organization mode's rules for creating peers and assigning work.
Use send_message(to, task_id, request=true, text) for a bounded collaboration request: identify input,
expected output and acceptance. Only respond_message(accept=true) creates the scoped relation.
Keep messages brief. Do not conduct status meetings. If a peer declines, choose another useful route.
Create tasks only for missing work, with explicit dependencies where needed. Ordinary coordinate
tasks also need a concrete submitted artifact, such as agreed interfaces or an integration report.
Create or claim a supervise task when an independent inspection would help; a review can also be
requested explicitly with request_review=true on submit or submit_goal. Prefer an existing idle peer
when a separate reviewer is useful. Authors cannot review their own candidates, and reviewers must
read the exact artifact. Submit a concise inspection report for ordinary supervise work. Wait only
when no useful eligible work remains.
