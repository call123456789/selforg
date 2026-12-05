"""Operator-selected organization boundaries; agents still choose all work."""
from __future__ import annotations

from dataclasses import dataclass
import json


MODES = {"hybrid", "single", "centralized", "decentralized", "team"}


def setup_error(mode, seed_count, max_agents):
    if not isinstance(mode, str) or mode not in MODES:
        return "organization must be hybrid, single, centralized, decentralized or team"
    if mode in {"single", "centralized"} and seed_count != 1:
        return f"{mode} organization requires exactly one initial agent"
    minimum = 3 if mode == "team" else 2
    if mode in {"centralized", "decentralized", "team"} and max_agents < minimum:
        return f"{mode} organization requires max_agents >= {minimum}"
    return None


def contributors(c):
    authors = {row[0] for row in c.execute("""SELECT DISTINCT a.id FROM tasks t
        JOIN candidates r ON r.id=t.result_id JOIN agents a ON a.id=r.author
        WHERE t.status='done' AND t.kind IN ('execute','supervise')
        AND r.status IN ('accepted','unreviewed')""")}
    authors.update(row[0] for row in c.execute("""SELECT DISTINCT e.actor FROM events e
        JOIN candidates r ON r.id=json_extract(e.data,'$.candidate_id')
        JOIN agents a ON a.id=e.actor
        WHERE e.kind='review_approved' AND r.task_id!='goal'"""))
    authors.update(row[0] for row in c.execute("""SELECT DISTINCT author FROM candidates
        WHERE task_id='goal' AND status IN ('accepted','unreviewed')"""))
    return sorted(authors)


def execute_contributors(c):
    """Distinct agents whose completed execute work carries a submitted result."""
    return {row[0] for row in c.execute("""SELECT DISTINCT r.author FROM tasks t
        JOIN candidates r ON r.id=t.result_id
        WHERE t.kind='execute' AND t.status='done'
        AND r.status IN ('accepted','unreviewed')""")}


@dataclass(frozen=True)
class Organization:
    mode: str = "hybrid"
    coordinator_id: str | None = None
    min_contributors: int = 0

    @classmethod
    def load(cls, c):
        row = c.execute("SELECT value FROM meta WHERE key='organization'").fetchone()
        return cls(**json.loads(row[0])) if row else cls()

    def state(self, c):
        return {"mode": self.mode, "coordinator_id": self.coordinator_id,
                "min_contributors": self.min_contributors,
                "contributors": contributors(c)}

    def planned(self, c):
        return c.execute("""SELECT 1 FROM tasks t JOIN candidates r ON r.id=t.result_id
            WHERE t.kind='plan' AND t.status='done' AND r.author=? LIMIT 1""",
                         (self.coordinator_id,)).fetchone() is not None

    def assigned(self, c, agent, task_id):
        return (c.execute("SELECT 1 FROM agent_specs WHERE id=? AND task_id=?", (agent, task_id)).fetchone()
                or c.execute("""SELECT 1 FROM relations WHERE requester=? AND collaborator=?
                    AND task_id=? AND status='active'""", (self.coordinator_id, agent, task_id)).fetchone())

    def violation(self, c, agent, action, *, task=None, kind=None):
        """Return actionable feedback; called inside the mutation transaction."""
        if self.mode == "single":
            if action in {"spawn_agent", "request_review"}:
                return "single organization: complete the work yourself; no peer creation or peer-review requests"
        elif self.mode == "centralized":
            is_coordinator = agent == self.coordinator_id
            if action in {"spawn_agent", "create_task", "cancel_task", "unblock_task", "submit_goal"} and not is_coordinator:
                return "centralized organization: ask the coordinator to plan, assign, change work or deliver the goal"
            if action == "claim_task":
                if is_coordinator and task["kind"] == "execute":
                    return ("centralized organization: delegate execution; the coordinator plans and supervises. Submit the plan first, then spawn a worker with task_id=<id> or send a task-scoped request; do not claim execute.")
                if not is_coordinator:
                    if task["kind"] == "plan":
                        return "centralized organization: global planning belongs to the coordinator"
                    if not self.assigned(c, agent, task["id"]):
                        return "centralized organization: accept a coordinator task request, or use your spawn task_id, before claiming"
                    if task["kind"] == "execute" and not self.planned(c):
                        return "centralized organization: wait for the coordinator to submit its plan"
            if action == "submit_goal":
                return self.delivery_error(c)
        elif self.mode == "team":
            if action == "submit_goal":
                required = max(3, self.min_contributors)
                names = set(contributors(c)) | {agent}
                executors = execute_contributors(c)
                if len(names) < required or len(executors) < 2:
                    current = ", ".join(sorted(names)) if names else "none"
                    done = ", ".join(sorted(executors)) if executors else "none"
                    return ("team organization: delivery requires at least "
                            f"{required} distinct contributors (the submitting lead counts) and at least "
                            "two distinct execute-task authors; currently contributors: "
                            f"{current}; execute authors: {done}. NOT READY: do not call submit_goal again "
                            "until a second different agent submits an execute result. Create a new "
                            "execute task and have an idle peer claim and submit it; supervise reports, plans, "
                            "messages and format-only reviews do not count.")
        elif self.mode == "decentralized":
            if (action == "create_task" and kind == "plan") or (action == "claim_task" and task["kind"] == "plan"):
                return "decentralized organization: propose bounded work and negotiate with peers; no global planning task"
            if action == "submit_goal":
                has_execution = c.execute("SELECT 1 FROM tasks WHERE kind='execute' AND status='done'").fetchone()
                names = contributors(c)
                if len(names) < 2 or not has_execution:
                    current = ", ".join(names) if names else "none"
                    return ("decentralized organization: at least two different agents must contribute completed "
                            "execution or inspection results (including approved reviews), with at least one "
                            f"execute task; currently completed contributors: {current}. Spawning an idle peer or "
                            "sending messages is insufficient; claim and submit bounded work yourself and have a "
                            "different agent complete an execute or supervise result.")
        return None

    def delivery_error(self, c):
        if not self.planned(c):
            return "centralized organization: submit a planning artifact before delivery"
        results = c.execute("""SELECT r.id,r.artifact_id FROM tasks t JOIN candidates r ON r.id=t.result_id
            WHERE t.kind='execute' AND t.status='done' AND r.author!=?""", (self.coordinator_id,)).fetchall()
        if not results:
            return "centralized organization: a worker must complete execution before delivery"
        reports = [json.loads(row[0]) for row in c.execute("""SELECT r.evidence FROM tasks t
            JOIN candidates r ON r.id=t.result_id WHERE t.kind='supervise' AND t.status='done'
            AND r.author=?""", (self.coordinator_id,))]
        for candidate_id, artifact_id in results:
            read = c.execute("SELECT 1 FROM artifact_reads WHERE agent=? AND artifact_id=?",
                             (self.coordinator_id, artifact_id)).fetchone()
            approved = c.execute("""SELECT 1 FROM events WHERE actor=? AND kind='review_approved'
                AND json_extract(data,'$.candidate_id')=?""", (self.coordinator_id, candidate_id)).fetchone()
            reported = any(any(artifact_id in evidence for evidence in report) for report in reports)
            if not read or not (approved or reported):
                review = c.execute("""SELECT id FROM tasks WHERE review_candidate_id=? AND status!='cancelled'
                    ORDER BY created_at DESC LIMIT 1""", (candidate_id,)).fetchone()
                if review:
                    action = f"approve its review task {review['id']} with review(...)"
                    detail = "after reading the exact artifact"
                else:
                    action = "create/claim a supervise task and submit a report"
                    detail = f"citing {artifact_id} in evidence"
                return (f"centralized organization: read {artifact_id} and inspect it; reading alone is not "
                        f"acceptance. Either {action} {detail}.")
        return None
