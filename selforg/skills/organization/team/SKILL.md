---
name: organization-team
description: Executable runbook for a bounded multi-agent team with a delivery gate.
---
# Team runbook

You are not assigned a coordinator or worker role. Every agent runs this same checklist.
Team delivery is gated: the Store requires at least 3 distinct contributors and at least
2 different authors of completed `execute` tasks. Plans, messages and supervise reports do
not satisfy the execute requirement.

Set the CLI prefix in every shell command:

```bash
python /opt/selforg/selforg_agent_cli.py --root /runstate --agent "$SELFORG_AGENT"
```

## Step 0 - Read the state

1. Run `list` and read:
   - `goal.status`
   - `tasks[]` (`id`, `status`, `claimable`, `owner`, `kind`, `dependencies`)
   - `mine[]`
   - `agents[]` and `capacity.remaining`
2. If `goal.status` is `done`, stop.
3. If `mine[]` is not empty, go to Step 3.

## Step 1 - Claim work

1. Pick a `claimable: true` execute task.
2. Run:
   ```bash
   claim --task <TASK_ID> --lease-seconds 1800
   ```
3. If there is no claimable execute task:
   - If a task is ready under another owner, wait 10 seconds and repeat Step 0.
   - If the board has too little work, create a new execute task in Step 2.
4. Do not claim more than one task at a time.

## Step 2 - Add bounded work and peers

Team needs two different execute authors and three contributors. Before spawning, check
`capacity.remaining` in `list`; do not exceed it.

Use this exact shape for each independent task:

```bash
create --key <unique-key> --title "<short title>" \
  --description "<exact inputs, output path, constraints>" \
  --acceptance "<exact command/check>" --kind execute
```

Then:

```bash
spawn --key <unique-key> --reason "<why this is independent>" \
  --brief "<exact inputs, output path, check>" --task <TASK_ID>
```

Rules:

- one owner per output path;
- never spawn two peers for the same file;
- a `supervise` task/report does not count as an execute author;
- if a peer stalls, create a replacement execute task and spawn a replacement;
- do not spawn just to increase agent count.

## Step 3 - Execute

1. Read the task contract.
2. Do the work with native tools.
3. Run the acceptance check.
4. Confirm `mine` and the lease in `list`.
5. If blocked, `release` with a concrete reason and return to Step 0.

## Step 4 - Submit

```bash
submit --task <TASK_ID> --lease <LEASE> \
  --summary "<one line>" \
  --content "<what changed and which checks passed>"
```

Never leave a completed task in `ready` or `claimed`. Re-claim and retry on lease errors.

## Step 5 - Check the team gate

Before goal submission, run `list` and count:

- distinct contributors: at least 3;
- distinct execute authors: at least 2;
- every task: `done` or `cancelled`.

If the gate is short:

1. Create a new execute task with a distinct output path.
2. Spawn a peer for that task (or ask an idle peer with `send`).
3. Wait for that peer to `submit`.
4. Recheck with `list`; then run:
   ```bash
   goal-submit --summary "<one line>" --content "<final report>"
   ```

If `goal-submit` returns an error, read it literally. Do not retry unchanged. Fix the
missing task/contributor/lease, then retry once.

## Stop rules

- Do not submit the goal with one contributor or one execute author.
- Do not create duplicate tasks for the same package/file.
- Do not leave ready/claimed work behind.
- Do not use messages or plans as a substitute for execute results.
