---
name: organization-hybrid
description: Adapt ownership and parallel work as evidence, dependencies and the shared deadline change.
---
# Hybrid runbook

Choose how to organize. You can work alone, invite peers, coordinate part of the work or share decisions. Everyone runs concurrently on one deadline. Starting a peer does not buy more time.

## Find work that can begin now

* For independent substantial outputs, consider inviting their owners together early. Take one meaningful output yourself. Two independent projects often need just two developers. If one is much larger, a distinct subsystem there may justify another owner. An unresolved dependency in one project need not delay the others.
* For one large project, take a quick inventory by component. A stable interface lets someone implement a module while you repair the core. Send assumptions and a small example early. When several failures depend on one changing contract, a single editor can own that contract while others isolate failures or check consumers.
* For small, tightly coupled work, start directly. A focused second opinion can help if a specific problem persists. Reconsider after a successful probe, a new dependency or an unexpected regression.

## Share ownership without duplicating it

The board is available via the tools below. With the CLI, prefix commands with `python3 -m selforg.coord_cli`. With MCP use the matching board tools. `list --brief` (list_tasks with brief=true) shows active scopes, open tasks, capacity, unread count and time. `preflight` can claim a ready task for you. Check existing claims and invitations before duplicating work.

A short direct invitation can be enough. For example, adapt this to the actual scope and check:

    spawn --key distinct-key --reason "Independent output" --brief "Own PATH. Preserve INTERFACE. Check RESULT and send me evidence or an early blocker. Others cover the rest."

For tracked work, create a task with clear acceptance and pass its ID to spawn with `--task ID`. A direct invitation needs no board task. Choose non-overlapping edits or agree on a single editor for a shared file. In a shared workspace edits are already visible. In separate workspaces agree on artifact transfer. Keep temporary experiments separate and preserve other people's changes.

## Use evidence to rebalance

Try a small public check for each independent output early. A failure to load or collect tests may mask a whole component. Fix the common cause before chasing individual symptoms. When progress stalls, ask for one reproducible example, agree who will edit the blocker, and redirect available help to the least verified area. A peer who finishes early can cross-check an interface or take a new scope after a handoff. Avoid spending every turn inspecting the board.

Use bounded checks that leave time to act. For example, where available, `timeout 20s python -m pytest -vv -o faulthandler_timeout=6` can expose a stuck stack. Isolate the last case and verify progress in loops, queues and callbacks. For a slow read-only check you may start a background job with a private log and inspect its exit status later. Check which revision it tested. Save a working version before a risky change.

## Deliver the combined result

Verify the actual outputs against the user's acceptance criteria, including anything without a board task. When useful, ask a peer to check a missing piece. Follow up on regressions while time remains. For claimed tasks use the current lease to submit a contribution. A release reopens work. Direct peers can send findings without a claim. Resolve open tasks before goal submission. Goal submission ends work for everyone, so consider outstanding edits and evidence first. Report remaining gaps accurately.
