# Benchmark data

Both MATH and HotpotQA accept `--config examples/organization.toml`. Set `[run].organization` to `hybrid`, `single`, `centralized`, or `decentralized` and use a fresh suite directory for each comparison. Every question retains the chosen mode on resume; agents create all tasks and peers through normal harness actions.

This directory keeps benchmark sources and scoring code separate from `selforg/`. The raw files under each `source/` directory contain the answer key and are intentionally ignored by Git. Do not copy those files into a run's `input/` directory.

## Included datasets

- **HumanEval**: OpenAI's 164-task function-completion benchmark. The source contains `canonical_solution` and executable `test` fields. The HumanEval project is MIT licensed; see `humaneval/LICENSE`.
- **HotpotQA dev distractor**: the 7,405-question development split, with answers and supporting-fact labels. The dataset is CC BY-SA 4.0; cite Yang et al., *HotpotQA: A Dataset for Diverse, Explainable Multi-hop Question Answering* (EMNLP 2018). The project's baseline/evaluator code is Apache 2.0, but this directory contains a small standard-library reimplementation of the published scoring formulas rather than copied evaluator code.

HumanEval source: [OpenAI HumanEval repository](https://github.com/openai/human-eval). HotpotQA's canonical dataset URL and schema are documented in the [official repository](https://github.com/hotpotqa/hotpot#json-format). The HotpotQA data is [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/). If the original CMU host is unreachable, `download.py` tries public mirrors and checks the SHA-256 published for the byte-identical Hugging Face artifact before accepting the file. Both local source checksums are recorded in `SHA256SUMS`.

## MATH

The complete MATH train/test splits (7,500 / 5,000 problems), original normalization scorer and an independent-per-question harness entry are deployed under [`math/`](math/README.md). The source revision and checksums are pinned; agents see only task IDs and problems.

```bash
python3 dataset/math/download.py
python3 dataset/math/benchmark.py --run-dir runs/math-10 --limit 10 --prepare-only
# Start or resume the real harness only when ready:
python3 dataset/math/benchmark.py --run-dir runs/math-10 --limit 10
```

Both HotpotQA and MATH drivers create one independent run per question under `cases/00000/`, `cases/00001/`, etc., with separate agents, logs and final artifacts. HotpotQA aggregates both `answer` and `sp` maps and scores only the requested IDs. Agents decide whether to split work, create peers or request review. Full MATH scoring conventions are in [math/README.md](math/README.md).

## Prepare agent-visible inputs

`prepare.py` uses strict field allowlists and emits one small JSON file per case, grouped into directories of at most 100 cases. It does not copy complete source rows.

```bash
python3 dataset/download.py
python3 dataset/prepare.py humaneval --output-dir runs/humaneval-input --limit 20
python3 dataset/prepare.py hotpotqa --output-dir runs/hotpotqa-input --limit 20
python3 dataset/prepare.py math --output-dir runs/math-input --limit 10
```

HumanEval agents see only `task_id`, `prompt`, and `entry_point`. HotpotQA agents see only `task_id`, `question`, and `context`; the `answer`, `supporting_facts`, `type`, and `level` fields are excluded. The prepared directory must be outside `dataset/` and can be passed to `selforg init --input`.

Use the protected config when initializing a benchmark run:

```bash
python3 -m selforg init runs/he-run \
  --goal 'For each assigned HumanEval case, produce a completion and report its task_id.' \
  --acceptance 'Submit answer-free prediction JSONL artifacts with one task_id and completion per assigned case.' \
  --input runs/humaneval-input \
  --config dataset/protected.toml
python3 -m selforg run runs/he-run
```

`dataset/protected.toml` defaults to Pi, with Pi, Claude, and Codex available as named profiles. Change the default backend if needed, but keep `run.protect_hidden_answers = true`, `tools.allow_commands = false`, and `tools.allowed_commands = []`. Before initialization and every run, the harness rejects answer/test fields in JSON/JSONL inputs and any dataset `source/` directory; it also rejects command backends and local command tools. Codex gets a strict permission profile that denies filesystem access outside minimal runtime files and disables network and web search; Pi and Claude run without model tools/MCP. Pi also uses a neutral system prompt and disables native context files, skills, and prompt templates. The harness only gives agents the filtered run input through its own file tool. Claims can omit lease arguments; Store fencing still prevents stale owners from writing. Claims automatically load the skill for the task kind. Harness-owned `AgentContext` deduplicates sources and preserves parameterized action history across backend changes and restart.

The case layout is `input/<dataset>/cases/part-NNNN/NNN.json`; `input/<dataset>/manifest.json` gives the case count and chunk layout. Use `--limit N` for bounded experiments; the dataset is prepared in full when `--limit` is omitted.

HotpotQA can also run through the normal harness with `--run-dir`; this uses ordinary tools, optional tasks and peers, and review when an agent requests it. The benchmark script scores only after the overall goal is completed:

```bash
python3 dataset/hotpotqa/benchmark.py --run-dir runs/hotpotqa-run --limit 10
```

This command is an evaluation workflow, not a reported result; a run still in progress has not been scored as a successful benchmark.

## Score predictions after the run

HotpotQA prediction JSON follows the official shape:

```json
{"answer":{"task-id":"predicted answer"},"sp":{"task-id":[["Page title",0]]}}
```

```bash
python3 dataset/hotpotqa/evaluate.py predictions.json
```

HumanEval prediction JSONL has one `{"task_id":"...","completion":"..."}` object per task:

```bash
docker pull python:3.11-slim
python3 dataset/humaneval/evaluate.py predictions.jsonl
```

HumanEval completions are untrusted code. The evaluator refuses to run them on the host; it requires a locally available Docker image and runs each task with no network, a read-only root filesystem, no capabilities, a non-root UID, memory/CPU/process limits, and a time limit. It pipes each test program into the container without mounting benchmark files. It prints aggregate metrics only, not failing assertions or expected outputs. Use a trusted, preferably rootless Docker installation.

Evaluation scripts should be run by the operator only after model work is complete. Keep score output and predictions outside the agent-visible input directory. Benchmark isolation prevents direct access to local answer files; it cannot prevent a model from recalling a benchmark answer learned during training.
