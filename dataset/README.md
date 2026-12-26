# Benchmark data

This directory keeps benchmark raw sources, answer-free public input preparation, format validators, and offline scorers separate from `selforg/`. Raw files under `source/` contain answer keys and are ignored by Git. Never copy `source/` into an agent-visible input directory.

The legacy local per-question run drivers (`dataset/runner.py` and `dataset/*/benchmark.py`) were retired together with the old JSON action loop. Run benchmarks now either:
- as Harbor tasks with `SelforgAgent` (`evals/harbor/`), which grades in a separate verifier container, or
- directly with `python3 -m selforg init` / `python3 -m selforg run` (`MetaRunner`).

## Included datasets

- **HumanEval**: OpenAI's 164-task function-completion benchmark (MIT; see `humaneval/LICENSE`). Source contains `canonical_solution` and `test` fields.
- **HotpotQA dev distractor**: 7,405 development questions (CC BY-SA 4.0). `hotpotqa/evaluate.py` is a standard-library implementation of the published EM/F1/supporting-fact formulas.
- **MATH**: full 7,500/5,000 splits from `DigitalLearningGmbH/MATH-lighteval` (MIT; pinned revision and checksums). See `math/README.md` and `math/vendor/`.

## Prepare answer-free agent inputs

`prepare.py` uses strict field allowlists and writes small JSON files grouped into parts of at most 100 cases. Output must be outside `dataset/`.

```bash
python3 dataset/download.py
python3 dataset/prepare.py humaneval --output-dir runs/humaneval-input --limit 20
python3 dataset/prepare.py hotpotqa --output-dir runs/hotpotqa-input --limit 20
python3 dataset/prepare.py math --output-dir runs/math-input --limit 10
```

HumanEval agents see only `task_id`, `prompt`, and `entry_point`. HotpotQA agents see only `task_id`, `question`, and `context`. MATH agents see only `task_id` and `problem`. Layout: `input/<dataset>/cases/part-NNNN/NNN.json` plus `manifest.json`.

Example protected run:

```bash
python3 -m selforg init runs/he-run \
  --goal 'For each assigned HumanEval case, produce a completion and report its task_id.' \
  --acceptance 'Submit prediction JSONL with one task_id and completion per assigned case.' \
  --input runs/humaneval-input \
  --config dataset/protected.toml
python3 -m selforg run runs/he-run
```

`dataset/protected.toml` sets `protect_hidden_answers = true`, which makes `init` and `run` reject input JSON/JSONL files containing known answer/test field names or `source/` directories. In the new native sub-harness architecture, agents use their inner CLI's native tools, so **filesystem/network isolation must come from an outer container (Harbor Docker or cloud sandbox) and grading in a separate verifier**, not from `protect_hidden_answers` alone.

## Score predictions after the run

HotpotQA predictions:

```bash
python3 dataset/hotpotqa/evaluate.py predictions.json
```

MATH predictions (`{"answer": {"math/test/00000": "..."}}`):

```bash
python3 dataset/math/evaluate.py predictions.json --input-dir runs/math-input
```

HumanEval completions (untrusted code; runs only inside Docker with no network and resource limits):

```bash
docker pull python:3.11-slim
python3 dataset/humaneval/evaluate.py predictions.jsonl
```

Run scoring only as operator, outside agent-visible directories.
