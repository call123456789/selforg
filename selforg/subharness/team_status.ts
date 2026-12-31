// A read-only reminder. Never rewrite commands or change how long a tool waits.
import { execFile } from "node:child_process"
import { promisify } from "node:util"

const run = promisify(execFile)

export function formatStatus(state, self) {
    const peers = state.agents.filter(a => a.id !== self).map(a => a.id + "=" + a.status)
    const tasks = state.tasks.map(t => t.id + "=" + t.status + "/" + (t.owner || "unclaimed"))
    const fields = ["team time left " + state.seconds_remaining + "s",
                    "free slots " + state.capacity.remaining, "unread " + state.unread]
    if (peers.length) fields.push("peers " + peers.join(", "))
    if (tasks.length) fields.push("open " + tasks.slice(0, 6).join(", ") +
        (tasks.length > 6 ? " (+" + (tasks.length - 6) + ")" : ""))
    return "[SelfOrg | " + fields.join(" | ") + "]"
}

export default function (pi) {
    const self = process.env.SELFORG_AGENT_ID
    if (!self || !process.env.SELFORG_TEAM_DEADLINE) return
    let last = -Infinity
    pi.on("tool_result", async event => {
        const now = performance.now()
        if (now - last < 30000) return
        last = now
        try {
            const {stdout} = await run(process.env.SELFORG_PYTHON || "python3",
                ["-m", "selforg.coord_cli", "list", "--brief"], {timeout: 2000})
            const text = formatStatus(JSON.parse(stdout), self)
            return {content: [...event.content, {type: "text", text}]}
        } catch {
            // Keep the original tool result when the board is temporarily unavailable.
        }
    })
}
