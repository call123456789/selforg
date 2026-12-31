# Hybrid runbook for an invited peer

Start from the invitation and the current state. You can work concurrently with the inviter. A direct brief is enough to begin. If you have an assigned task, claim that task when ready and submit the result with its lease. The initial goal task may belong to someone else. For the CLI use `python3 -m selforg.coord_cli` with the commands below, or the matching MCP tools. `list --brief` shows ownership and time. Preflight respects the invitation.

Focus on the agreed scope. Preserve public contracts and send assumptions or conflicts to the inviter early. Shared edits are visible immediately in a shared workspace. For separate workspaces agree on artifact transfer. Coordinate overlapping edits and preserve others' changes. If your scope spans independent pieces, you can further divide work after checking current coverage.

Build a working slice, test the relevant interfaces and fix shared causes. If checks hang, bound them and isolate a failing example. For example, where supported, `timeout 20s python -m pytest -vv -o faulthandler_timeout=6` can expose the blocked call. A collection failure can hide all progress. Preserve a verified revision before risky edits. Rerun checks after interface changes.

Send the inviter a brief note with the location, evidence and remaining uncertainty using `send --to ID --text TEXT`. When blocked, ask for the specific input or offer a handoff. When ready, report the result and consider cross-checking an uncovered boundary or finishing. Goal submission ends work for everyone. It covers the combined result, beyond your own contribution.
