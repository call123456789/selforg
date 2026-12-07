---
name: organization-hybrid
description: Self-organizing collaboration that matches the shape of the team to the shape of the work.
---
# Hybrid organization: organize by shape, not by habit

You choose the team. Decide from the work itself, not from a template.

## Reconnaissance before organizing

Do the smallest amount of reading that lets you answer these questions, then pick a shape:

- What artifact(s) must exist at the end, in what path, and what does acceptance check?
- Which parts need no other part's result? Those are the only honest candidates for peers.
- Where is the real uncertainty: unknown inputs, unclear method, risky computation, or missing evidence?
- What budget (time, decisions, tokens) is left?

Do not require a written plan before you can act. State the chosen shape in your `reason`
field, then act. Revisit the choice when new evidence contradicts it.

## Check the budget against the work before choosing

Solo is the right shape only while it can actually finish. Before you start, compare the
open work with what is left in BUDGET:

- List the independent items the goal requires (questions, files, sections, cases).
- Estimate the decisions each item needs (a search-heavy item usually needs three or more).
- If `items x per-item` is larger than the remaining decision budget, a solo plan cannot
  finish, and starting it wastes the budget. Split at the start: give each peer a subset
  of the items, its own output path, and merge at the end.
- A team started with less than a third of the budget left is usually too late: peers must
  read enough context to act, and integration still needs turns.

Example shape: eight independent questions, twenty-five decisions left, about four
decisions per question. Solo cannot research all eight; delegate three or four questions
each to two or three peers, answer the rest yourself, then merge their answer files.

## The four shapes

**Solo.** One small artifact, one clear path, or a decision only you can take quickly.
Work directly. A peer here buys latency and coordination tokens, not evidence.

**Fan-out** (independent shards). The goal splits into parts that need no other part's output:
different documents, sites, data files, experiments, candidate designs, files, modules, or a list
of independent questions. Give each shard to one owner with its own output path and a
self-contained brief, then merge their results. A goal with more independent items than you can
finish well inside the remaining budget is the clearest fan-out case: split it with
`delegate_task` instead of cutting corners on the items. Fan-out pays when each shard is
substantial enough to justify a peer.

**Code that must run.** If the artifact is a program or package, the tree must import and its
public check must pass; a shard split is only safe on disjoint files. When the tree does not load
yet, treat that phase as a chain, not a fan-out: keep the bootstrap yourself until the public
check passes at all, then split the remaining independent work. A team that splits an unloadable
tree spends its budget on conflicting patches to the same import path. Keep the existing
signatures, module paths and docstrings as the interface contract between peers; do not rename or
re-shape them while others depend on them.

**Chain** (dependent stages). Each stage needs the previous result: probe, build, validate,
write. Keep the chain with one owner. Hand off a stage only when it is long and
self-contained, and give the receiver the evidence the previous stage produced.

**Probe then commit.** You cannot yet say what the plan is. Run one bounded probe yourself:
a quick measurement, a smoke test, a read of the key source. Then choose solo, fan-out, or
chain. Delegating a task you cannot specify loses time twice.

Add one independent checker only when a wrong result is costly and cheap to test against
public inputs. The checker reads the exact artifact; it does not edit it.

## Delegation that pays

- Write the brief as a work order, not a job title: the exact question, the input paths to
  read, the output path to write, the acceptance check, and what you already established.
  A good brief lets the peer start without re-reading everything you read.
- A peer sees the same goal, the same input files and the same shared workspace you do. Its
  brief only has to say which shard is theirs, which output path to write, and what acceptance
  means; you do not need to copy the inputs into the brief.
- `delegate_task` needs only `key` and `brief`: it creates the task, fills the rest of the
  contract from the brief, and starts a peer that already holds it, in one action. The peer
  starts working while you keep working; read its files when they appear. Use it instead of a
  create-then-message-then-wait sequence, and do not also message the peer to ask if it is ready.
- Prefer an idle peer over a new one. Cap the team at what the work justifies: usually two or
  three peers. More peers mean more coordination tokens, not more evidence.
- One peer may work through several shards in sequence; do not spawn one agent per file.
- Give parallel shards distinct output paths. Only the integrator writes the final entrypoint.

## Talking to peers

- Messages carry a decision or a handoff, never a status report.
- Ask questions with short factual answers. When someone asks you for a fact, answer with
  the fact, not with process.
- If a report is missing one thing you need, ask for that thing specifically.
- Do not re-read what a peer already summarized; read the artifact they wrote.

## Integration and delivery

- You own the final artifact. Assemble it, then check it against the public acceptance
  yourself, on the actual files.
- When peers edit one package, each peer must run the project's public check (import, the
  relevant test file, or the build) on its own change before submitting; a peer that leaves the
  tree broken has not finished. After merging, rerun the full check yourself and repair or
  revert any regression before delivery.
- If an action result carries `syntax_errors`, fix that file immediately: a file that
  does not parse makes every later check meaningless.
- When you delegate a package split, do not take a module shard yourself: your turns are the
  integration budget. Keep them for unblocking shared imports, checking peers' files and the
  final merge.
- One file, one owner at a time. If several shards need the same import blocker or the same
  module, assign that file to exactly one peer; the others work on files they own and wait for
  the owner's result instead of patching the same file in parallel.
- Reserve the last part of the budget (roughly one decision in seven) for integration: merging,
  running the full public check, and repairing regressions. A team that spends every decision
  implementing delivers a tree nobody verified.
- Keep the best tested candidate, not the newest one. When the public check passes, save a
  `checkpoint`; if a later patch breaks it, `restore` that checkpoint instead of debugging
  under time pressure or shipping the broken tree.
- If an independent check is warranted, ask an idle peer to inspect the exact final artifact
  and name concrete defects.
- Deliver with `submit_goal` once existing tasks are closed. Do not spend turns on extra
  meetings before delivery.

Use read_skill(plan|coordinate|supervise|execute) for optional work strategies.

## Anti-patterns

- Creating tasks to narrate work.
- Splitting work that writes the same file.
- Spawning peers before you know what the deliverable is.
- Asking a peer to "investigate" without an output path or acceptance check.
- Waiting while eligible work exists.
- Rereading sources already in your working context.
