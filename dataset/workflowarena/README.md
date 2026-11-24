# WorkflowArena host adapter (OPS / FIN / LAW)

Runs the 56 non-container-dependent WorkflowArena tasks through this harness **without Docker**, using the
released verifiers unchanged (only absolute paths are rewritten). Scope:

| Domain | Tasks | Form | Why it works on a host |
|---|---:|---|---|
| OPS | 18 | `OPS-GOV` / `OPS-XSYS` / `OPS-COORD` | Solver env is a directory + SQLite + a Python CLI; verifier is pure Python (G/P/F replay) |
| FIN | 16 | `FIN-ANA` / `FIN-ACCT` | Frozen SEC HTML / synthetic ledgers; verifier is pure Python |
| LAW | 22 | `LAW-TXN` / `LAW-ADJ` | Agreement text / closed legal corpus; verifier is pure Python |

Everything else in WorkflowArena (SWE, SCI, MATH, CDN, 3D) needs Linux containers, huge images or a Gemini
judge; it is out of scope. See [`docs/workflowarena-assessment.md`](../../docs/workflowarena-assessment.md).

## Deviations from the paper harness

1. **No container isolation.** The solver environment is materialized into a plain directory and the grader
   runs as your user. The evaluator is staged into a private temporary directory after the harness stops and
   is never placed in the agent's workspace.
2. **Paths are rewritten, not mounted.** The released scripts hardcode `/tests`, `/logs/verifier` and
   `/workspace`; `grade.py` rewrites those prefixes and `python3` to local paths. The scoring logic, reward
   files and `normalize_score.py` are untouched.
3. **Dockerfile support is partial.** `COPY`/`ADD`, `ENV`, `WORKDIR` and a whitelist of `RUN` clauses
   (`mkdir`, `ln -s`, `printf > file`, `chmod`) are reproduced. Package installs are skipped; the host
   interpreter must already have the libraries a task uses (pandas, numpy, bs4/lxml for FIN-ANA, …).
4. **Budget is enforced by the harness, not a container.** `max_seconds = 14400` matches the paper budget but
   wall-clock accounting differs.

## Layout

```
dataset/workflowarena/
  catalog.py       # task selection + data directory resolution
  download.py      # fetch solver + evaluator packages (sparse clone or local checkout)
  materialize.py   # rebuild a task /workspace on the host
  grade.py         # run the released verifier and read reward.json
  validate.py      # advisory deliverable pre-checks
  benchmark.py     # suite driver: prepare N cases, run the harness, grade, aggregate
  benchmark.toml   # harness config (shared workspace, commands enabled, 4h budget)
  tasks/           # downloaded packages (gitignored; override with WORKFLOWARENA_DATA)
```

## One-time preparation

```sh
# 1. Data. Either point at an existing checkout, or let the adapter sparse-clone it:
python3 -m dataset.workflowarena.download --source /path/to/WorkflowArena --data-dir /path/to/wa-data
python3 -m dataset.workflowarena.download --clone --data-dir /path/to/wa-data   # ~319 MB, network

# 2. Verify the packages against the recorded hashes:
python3 -m dataset.workflowarena.download --source /path/to/WorkflowArena --data-dir /path/to/wa-data --check

# 3. Harness requirements: Python 3.11+ (3.12 recommended) and a configured backend CLI.
export WORKFLOWARENA_DATA=/path/to/wa-data
```

Expect 18 + 16 + 22 = 56 packages, about 292 MB (OPS 3.2 MB, FIN 200 MB, LAW 89 MB).

## Single-task debugging

```sh
python3 -m dataset.workflowarena.materialize --task WFA-OPS-001 --case-dir /tmp/case-ops001
python3 -m dataset.workflowarena.validate  --task WFA-OPS-001 --workspace /tmp/case-ops001/workspace
python3 -m dataset.workflowarena.grade     --task WFA-OPS-001 --workspace /tmp/case-ops001/workspace
```

An untouched workspace grades to 0 (`WFA-OPS-001`: G 0/79, P 1/1, F 4/4). That is the expected smoke result:
the pipeline runs, the task is simply not done.

## Suite runs

```sh
# Materialize and initialize every case without calling a model:
python3 -m dataset.workflowarena.benchmark --run-dir runs/wa-ops --domains OPS --prepare-only

# Run and score (resumes an existing suite automatically):
python3 -m dataset.workflowarena.benchmark --run-dir runs/wa-ops --domains OPS
python3 -m dataset.workflowarena.benchmark --run-dir runs/wa-fin --domains FIN --limit 4
```

Each case gets `cases/NNNNN/` with the pristine `workspace/`, the run directory, and `input/TASK.md`. The
task's `/workspace` is seeded into `run/work/shared/`, so every agent (single, hybrid, centralized,
decentralized) writes the same tree. Outputs:

- `manifest.json` — selected tasks, organization mode, per-case hashes
- `partial_results.json` / `results.json` — per-task status, reward, score, full_success
- `metrics.json` — per-domain `resolved`, `resolved_rate`, `mean_score`

`resolved` uses the released `reward.json.full_success`; `score` is `100 * reward` exactly as
`normalize_score.py` reports it. A verifier that cannot produce `reward.json` is recorded as
`grading_error` and is **not** counted as a zero.

## Server deployment (prepared on `angli@222.29.136.18`)

Everything below is already in place on the server; nothing has been run against a model yet.

```sh
cd /data/angli/selforg-harness                      # adapter + patched harness
export WORKFLOWARENA_DATA=/data/angli/wa/data       # 56 verified packages (289 MB)
PY=/data/angli/conda/envs/htn-orchestrate/bin/python  # Python 3.12.15

$PY -m dataset.workflowarena.download --check --source /data/angli/wa/repo --data-dir $WORKFLOWARENA_DATA
$PY -m dataset.workflowarena.benchmark --run-dir /data/angli/wa/suites/ops --domains OPS --prepare-only
```

- Task data comes from a sparse checkout at `/data/angli/wa/repo` (solver + evaluator for OPS/FIN/LAW only).
- `claude` lives at `/home/angli/.local/bin/claude` and is **not** on the login `PATH`; uncomment
  `executable` in `benchmark.toml` (or export `PATH="$HOME/.local/bin:$PATH"`) before the first real run.
- `/data` currently has ~6 GB free: a full 56-task suite is fine (workspaces are ~0.1–4 MB each), but keep
  run directories small and prune old suites.

## Notes

- **Commands are enabled** (`tools.allow_commands`). Agents can run `python3`, the task CLI (`erp`/`sys`/`npc`)
  and ordinary shell utilities inside the case workspace. This is real local code execution; run it on a
  machine where that is acceptable.
- **Shared workspace**: `run.shared_workspace = true` (new harness option). It cannot be combined with
  `protect_hidden_answers`.
- **Task data licensing** follows each package (`NOTICE.md` in the WorkflowArena checkout, per-task
  `SOURCE.json`/`CREDITS.md`). Keep `tasks/` out of git.
- **FIN-ANA** parses SEC HTML and needs `beautifulsoup4` + `lxml`; **LAW** needs `lxml`/`pandas`; **OPS** needs
  only the standard library. Install what the target tasks require into the interpreter that runs the harness.
