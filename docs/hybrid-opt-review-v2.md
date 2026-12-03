# Hybrid optimization and critique v2

Parallel branch: `hybrid-opt-review-v2`, based on server `improve-madd` at `c3de5f6`.
The existing branch remains available. This version is task-neutral: it contains no task
IDs, grader rules, expected result fields, reference implementations or hidden answers.

The five-run audit showed early completion without checking reports, unmeasured optimization,
an incorrect executable entrypoint, large-file submission failure, protocol overhead and empty
length-limited responses. The changes address these classes of failure:

- Hybrid asks for a bounded implementer/critic split for nontrivial optimization or engineering,
  even when there is only one output. Peers use distinct ownership and reuse the existing roster.
- `delegate_task` combines task creation, peer creation and initial lease acquisition in one action.
  Stable task/spawn keys support replay; a failed handoff leaves an inspectable durable task.
- `run_python` uses the same operator command permission and overridden sandbox as `run_command`.
  It eliminates shell/heredoc quoting for short programs, without adding native backend tools.
- Submissions accept `files` with a short summary. Large `content_path` submissions automatically
  create manifests. Files up to 32 MiB each are saved by hash as immutable snapshots outside model
  workspaces. Reviewers must check the referenced files as well as the submitted summary.
- Parse failures retain returned usage and native stop reasons. Length-limited failures receive
  a specific instruction to reduce action size, rather than only a JSON syntax reminder.
- Skills require public baseline measurements, checking actual entrypoints and generated reports,
  and using existing peers for independent final inspection. These are behavioral instructions,
  not dataset-dependent submission gates or guarantees that a model will follow them.

The accompanying `selforg-benchmarks-v2` adapter is independently versioned. It resets only LH1's
generated `intermediates/` and `output/` in the grader copy, retains source/attestation unchanged,
and uses the unmodified upstream grader. It also runs Pi with a private model registry configured
for 16384 output tokens instead of the observed 4096, preserves global settings, and logs usage
and content-block lengths without logging reasoning text or credentials.

The adapter uses bounded working context (48000 source characters, eight history turns, 10000
history characters). New and old results therefore compare complete configurations, not an
isolated causal ablation of the hybrid skill. Corrected LH1 scores must be recomputed under the
same fresh-replay protocol. MAC remains a four-file hidden subset, TeamBench remains task-only.

Validation: run `python3 -m unittest discover -s tests`. New tests cover live delegated execution
and idempotent handoff replay, file snapshot integrity/path boundaries, Python sandbox routing,
and usage/stop-reason preservation on invalid output. The shared-workspace path assertion now
resolves the macOS `/var` symlink before comparing paths.
