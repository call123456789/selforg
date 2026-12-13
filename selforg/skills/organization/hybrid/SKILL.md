---
name: organization-hybrid
description: Executable runbook for self-organizing solo or hybrid work, with shape and budget rules.
---
# Hybrid runbook: organize by shape, then execute

You are not assigned a coordinator or worker role. Every agent runs this same checklist.
The Store task board and its gates are authoritative.
Optional work strategies: read_skill(plan|coordinate|supervise|execute).

## Before Step 0 - reconnaissance and shape

Read only enough to answer:

- What artifact(s) must exist, in what path, and what does acceptance check?
- Which parts need no other part's result? Those are the only honest candidates for peers.
- Where is the real uncertainty: unknown inputs, unclear method, risky computation or missing evidence?
- What budget remains?

Do not require a written plan before acting. Revisit the shape when evidence changes.

### Check the budget before choosing

Solo is right only while it can actually finish. List the independent items the goal requires,
estimate the decisions each needs, and compare `items * per-item` with the remaining budget.
If that exceeds the budget, split at the start: give each peer a subset, its own output path
and a merge point. A team started with less than a third of the budget left is usually too late.

### The four shapes

- **Solo**: one small artifact, one clear path, or a decision only you can take quickly.
- **Fan-out**: independent shards with different output paths and self-contained briefs.
  Use it only when each shard is substantial enough to justify a peer.
- **Chain**: each stage needs the previous result: probe, build, validate, write. Keep it with
  one owner unless a stage is long and self-contained.
- **Probe then commit**: run one bounded probe first when you cannot yet specify the plan.

### Code that must run

If the artifact is a program or package, the tree must import and its public check must pass.
When the tree does not load yet, treat that phase as a chain, not a fan-out: keep the bootstrap
yourself until the public check passes, then split remaining independent work. A team that splits
an unloadable tree spends its budget on conflicting patches to the same import path. Keep existing
signatures, module paths and docstrings as the interface contract between peers.

## CLI prefix

Every command in this runbook uses:

```bash
python /opt/selforg/selforg_agent_cli.py --root /runstate --agent "$SELFORG_AGENT"
```

## Step -1 - Preflight (required)

Run:

```bash
python /opt/selforg/selforg_agent_cli.py --root /runstate --agent "$SELFORG_AGENT" preflight --mode hybrid --lease-seconds 7200
```

This returns the skill text and claims a ready task. Read the returned skill before acting.
If no task is returned, run `list`, create or choose a ready task, and claim it. Do not edit
or write files until a task is claimed.

## Step 0 - Read the state

1. Run `list` and read its JSON:
   - `goal.status`
   - `tasks[]` with `id`, `status`, `claimable`, `owner`, `kind`
   - `mine[]`
   - `agents[]` and `capacity.remaining`
2. If `goal.status` is `done`, stop.
3. If `mine[]` is non-empty, go to Step 3 with that task.

## Step 1 - Claim work

1. Pick a task with `claimable: true`.
2. Run:
   ```bash
   claim --task <TASK_ID> --lease-seconds 1800
   ```
3. If the output has `error`, run `list` again. Do not invent task IDs.
4. If there is no claimable task:
   - If another agent owns the only task, wait 10 seconds and repeat Step 0.
   - If every task is done, go to Step 5.
   - If the board has no execute task, create one from the goal (Step 2).

## Step 2 - Decide: solo or parallel

Spawn peers only when ALL of these are true:

- the goal has at least two independent outputs;
- each output can be written to a different path;
- each output has a concrete acceptance check;
- you can write a brief with exact input paths, output path and check;
- the tree already imports (or the split is only on disjoint files).

If any condition is false: work solo and skip to Step 3.

If parallel:

1. Create one task per independent output:
   ```bash
   create --key <unique-key> --title "<short title>" \
     --description "<exact work order: inputs, output path, constraints>" \
     --acceptance "<exact command/check>" --kind execute
   ```
2. Spawn one peer per created task:
   ```bash
   spawn --key <unique-key> --reason "<why this shard is independent>" \
     --brief "<same work order + output path + check>" --task <TASK_ID>
   ```
   In the legacy JSON runtime, the equivalent action is `delegate_task`; use one peer per
   substantial shard, not one per file.
3. Never give two peers the same output path. One file has one owner at a time.
4. Do not take a module shard yourself if you are also integrating; keep turns for unblocking
   shared imports, checking peers' files and the final merge.
5. Return to Step 0.

## Step 3 - Execute the claimed task

1. Read the task description and acceptance.
2. Do the work with native tools.
3. Run the project's public check (import, relevant test file, build or full check).
4. If an action result carries `syntax_errors`, fix that file immediately; a file that does not
   parse makes every later check meaningless.
5. Run `list` and confirm the task is still `mine` with the same lease.
6. If the check fails, fix it or `release` the task with a concrete reason.

## Step 4 - Submit

```bash
submit --task <TASK_ID> --lease <LEASE> \
  --summary "<one line>" \
  --content "<what changed, which checks passed, what remains>"
```

If submit fails:

- `not owned` or lease mismatch: run `list`, re-claim, retry.
- `content required`: put the result in `--content` or a file via `--content-file`.
- Never leave a finished task in `ready` or `claimed`.

When peers edit one package, each peer must run the public check on its own change before
submitting. After merging, rerun the full check and repair or revert regressions.

## Step 5 - Integrate and deliver the goal

1. Run `list`. If any task is not `done`/`cancelled`, return to Step 0.
2. Assemble the final artifact yourself and check it against public acceptance on the actual files.
3. Reserve roughly the last one-seventh of the budget for merging, full checks and repairs.
4. Keep the best tested candidate, not the newest. If the runtime supports `checkpoint`/`restore`,
   save a passing checkpoint and restore it instead of shipping a broken tree.
5. Run:
   ```bash
   goal-submit --summary "<one line>" --content "<final report>"
   ```
6. If the gate rejects because a task is unfinished, claim/submit/release/cancel it first.
7. Retry `goal-submit` once after fixing the concrete error.

## Stop rules

- Do not create a peer just to narrate work.
- Do not split work that writes the same file.
- Do not claim a second task while one is `mine`.
- Do not leave a claimable/claimed task if you can still make progress.
- Do not spend every turn implementing: delivery needs a verified artifact, not activity.
