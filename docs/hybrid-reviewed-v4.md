# Independent final review v4

Parallel branch `hybrid-reviewed-v4` retains the v2/v3 history. Live v3 runs showed
that a model could claim completion with invalid files or request review and then
wait without assigning a reviewer. This version adds the operator setting
`require_peer_review = true` for hybrid/decentralized runs with at least two agents.

When enabled, final submissions always enter peer review. The runner assigns an
existing waiting peer or creates one with the exact review task already claimed.
Review rejection reopens the candidate for repair. A reused peer is woken through
the durable task board and a task-scoped message. The reviewer checks real files,
required entrypoints and generated reports against public requirements. The scheduler
never checks benchmark answer fields or calls hidden graders on behalf of the model.

The option defaults to false so other organization modes and old experiments retain
existing behavior. Review scheduling cannot guarantee correctness: the model may
approve incorrectly. No approval is invented if capacity or budgets run out.

The v4 five-task protocol caps the roster at two agents to reduce duplicate inspection
and idle third-worker polling observed in v3. It keeps the same shared time, decision
and token budgets, explicit thinking-off control and fresh grading protocol. This is
a complete configuration comparison, not an isolated ablation. Tests cover automatic
reviewer creation, rejection/repair and reuse of the same peer for the next candidate.
