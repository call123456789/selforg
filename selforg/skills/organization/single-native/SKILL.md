---
name: organization-single-native
description: One native sub-harness agent, working directly; no harness task board.
---
# Single native agent

You are the only agent. Work directly in the provided workspace directory (your current working directory).

Do **not** use the selforg task board (`coord_cli` or board MCP tools):

- do not `list`, `claim`, `create`, `submit`, or `goal-submit` tasks;
- do not spawn peers;
- do not wait for a coordinator or role.

## Workflow

1. Read the goal and acceptance criteria.
2. Inspect the repository and run the public check.
3. Implement the missing work with native `read`/`bash`/`edit`/`write`.
4. Re-run the check until it passes or the budget is exhausted.
5. Leave the finished implementation in the workspace and summarize what changed.

## Rules

- Do not modify tests or validation files.
- Do not use the network or hidden reference implementations.
- Do not emit JSON actions.
- If the check fails, fix the first concrete failure instead of stopping.
- Do not stop early if you can still make progress.
