---
name: execute
description: Produce a concrete deliverable for a bounded task.
---
Read the full contract in mine and its acceptance. Fetch needed sources with read_file/read_files;
use read_artifact for team results. Previously loaded source content is in WORKING CONTEXT.
Solve the task and submit the actual text/JSON/code with concrete evidence. Small work can go directly
in submit(content). For a saved draft use submit(content_path="work/name"). No mandatory progress report,
extra planning task, or private file is needed before submission. Use progress only for meaningful long work.
Submission completes the task without peer review by default. Set request_review=true only when a
separate check adds value or the goal requires it; the returned review_task_id is published on the shared
board. Ask an existing eligible peer first, or spawn one if needed and capacity permits.
If parallel work helps and the mode permits, create bounded tasks and request peers. Centralized workers
instead report the missing work to the coordinator. Keep one claim at a time.
Correct acceptance-check errors before retrying. After a peer rejection, inspect the exact feedback and
sources, then revise and resubmit. Do not invent checks or use unavailable tools. Block only on a real
missing prerequisite; otherwise continue delivery or help with eligible independent review.
