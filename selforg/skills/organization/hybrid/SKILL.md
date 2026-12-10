---
name: organization-hybrid
description: Executable runbook for self-organizing solo or hybrid work.
---
# Hybrid runbook

You are not assigned a coordinator or worker role. Every agent runs this same checklist.
The Store task board and its gates are authoritative.
Optional work strategies: read_skill(plan|coordinate|supervise|execute).

Set the CLI prefix in every shell command:

```bash
python /opt/selforg/selforg_agent_cli.py --root /runstate --agent "$SELFORG_AGENT"
```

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
- you can write a brief with exact input paths, output path and check.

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
3. Never give two peers the same output path.
4. Return to Step 0.

## Step 3 - Execute the claimed task

1. Read the task description and acceptance.
2. Do the work with native tools.
3. Run the acceptance check.
4. Run `list` and confirm the task is still `mine` with the same lease.
5. If the check fails, fix it or `release` the task with a concrete reason.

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

## Step 5 - Goal delivery

1. Run `list`. If any task is not `done`/`cancelled`, return to Step 0.
2. Run:
   ```bash
   goal-submit --summary "<one line>" --content "<final report>"
   ```
3. If the gate rejects because a task is unfinished, claim/submit/release/cancel it first.
4. Retry `goal-submit` once after fixing the concrete error.

## Stop rules

- Do not create a peer just to narrate work.
- Do not split work that writes the same file.
- Do not claim a second task while one is `mine`.
- Do not stop with a claimable/claimed task if you can still make progress.
