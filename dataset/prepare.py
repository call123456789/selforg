#!/usr/bin/env python3
"""Create answer-free, chunked benchmark inputs for a selforg run."""
from __future__ import annotations

import argparse
import gzip
import json
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parent
SOURCES = {
    "humaneval": ROOT / "humaneval" / "source" / "HumanEval.jsonl.gz",
    "math": ROOT / "math" / "source" / "test.jsonl.gz",
    "hotpotqa": ROOT / "hotpotqa" / "source" / "hotpot_dev_distractor_v1.json",
}
CHUNK_SIZE = 100


def _load_rows(dataset: str):
    source = SOURCES[dataset]
    if source.is_symlink() or not source.is_file():
        raise ValueError(f"Missing local source file: {source}; see dataset/README.md")
    if dataset in {"humaneval", "math"}:
        with gzip.open(source, "rt", encoding="utf-8") as stream:
            for line_number, line in enumerate(stream, 1):
                if line.strip():
                    try:
                        yield json.loads(line)
                    except json.JSONDecodeError as exc:
                        raise ValueError(f"Invalid HumanEval JSONL at line {line_number}") from exc
    else:
        try:
            rows = json.loads(source.read_text(encoding="utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("HotpotQA source is not valid UTF-8 JSON") from exc
        if not isinstance(rows, list):
            raise ValueError("HotpotQA source must contain a JSON array")
        yield from rows


def project(dataset: str, row: dict) -> dict:
    """Whitelist only fields the agent needs; never copy a source row wholesale."""
    if not isinstance(row, dict):
        raise ValueError("Dataset row must be an object")
    if dataset == "math":
        task_id, problem = row.get("task_id"), row.get("problem")
        if not isinstance(task_id, str) or not task_id or not isinstance(problem, str) or not problem.strip():
            raise ValueError("MATH row is missing task_id or problem")
        return {"task_id": task_id, "problem": problem}
    if dataset == "humaneval":
        task_id, prompt, entry_point = row.get("task_id"), row.get("prompt"), row.get("entry_point")
        if not all(isinstance(value, str) and value for value in (task_id, prompt, entry_point)):
            raise ValueError("HumanEval row is missing task_id, prompt, or entry_point")
        return {"task_id": task_id, "prompt": prompt, "entry_point": entry_point}
    task_id, question, context = row.get("_id"), row.get("question"), row.get("context")
    if not isinstance(task_id, str) or not task_id or not isinstance(question, str) or not isinstance(context, list):
        raise ValueError("HotpotQA row is missing _id, question, or context")
    return {"task_id": task_id, "question": question, "context": context}


def prepare(dataset: str, output_dir: Path, limit: int | None = None) -> int:
    output_dir = output_dir.expanduser().resolve()
    if output_dir.is_relative_to(ROOT):
        raise ValueError("Prepared inputs must be outside dataset/; keep the answer key separate")
    if output_dir.exists() and any(output_dir.iterdir()):
        raise ValueError("Output directory must be new or empty")
    output_dir.mkdir(parents=True, exist_ok=True)
    cases_root = output_dir / dataset / "cases"
    manifest_path = output_dir / dataset / "manifest.json"
    if manifest_path.exists():
        raise ValueError("Output manifest already exists")
    ids: set[str] = set()
    count = 0
    entries = []
    part_dir: Path | None = None
    for row in _load_rows(dataset):
        item = project(dataset, row)
        if item["task_id"] in ids:
            raise ValueError(f"Duplicate task id in source: {item['task_id']}")
        ids.add(item["task_id"])
        part_number, item_number = divmod(count, CHUNK_SIZE)
        if item_number == 0:
            part_dir = cases_root / f"part-{part_number:04d}"
            part_dir.mkdir(parents=True, exist_ok=True)
        target = part_dir / f"{item_number:03d}.json"
        target.write_text(json.dumps(item, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
        entries.append({"task_id": item["task_id"], "path": str(target.relative_to(manifest_path.parent))})
        count += 1
        if limit is not None and count >= limit:
            break
    if count == 0:
        raise ValueError("No rows found")
    manifest = {
        "dataset": dataset,
        "count": count,
        "cases": entries,
        "chunk_size": CHUNK_SIZE,
        "parts": (count + CHUNK_SIZE - 1) // CHUNK_SIZE,
        "case_pattern": f"{dataset}/cases/part-NNNN/NNN.json",
    }
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    instructions = (
        "# Agent benchmark input\n\n"
        "This directory contains answer-free filtered cases. Use every case required by the operator goal; "
        "if the goal requests all cases, cover every `task_id` rather than stopping after one. Read only the fields in these inputs. "
        "The dataset answer key remains outside the run. If a file read reports truncation, continue from its offset before producing predictions.\n\n"
    )
    if dataset == "humaneval":
        instructions += (
            "Each case has `task_id`, `prompt`, and `entry_point`. Write a function completion for the prompt. "
            "Predictions use one JSONL object per case: `task_id` and `completion`; `completion` must not repeat the prompt. "
            "No test or reference solution is included in this input.\n"
        )
    elif dataset == "math":
        instructions += (
            "Each case has only `task_id` and `problem`. Solve the problem, including any supplied Asymptote diagram code. "
            'Return exactly one JSON object: {"answer": {"task-id": "final mathematical answer"}}. '
            "Each answer must be a nonempty string containing only the final answer in LaTeX or plain mathematical notation. "
            "A final \\boxed{...} wrapper is accepted; place any derivation in task evidence, not the answer string. "
            "For one independent case, cover exactly that task_id. Do not look for reference solutions or use another case's context. "
            "No reference solution, boxed reference answer, difficulty or subject label is included.\n"
        )
    else:
        instructions += (
            "Each case has `task_id`, `question`, and `context` (paragraph title plus sentence list). "
            "Return one JSON object with exactly two maps: `answer` and `sp`, both keyed by every requested `task_id`. "
            "Each `answer` value must be a string. Each `sp` value must be an array of two-item arrays: `[title, sentence_index]`. "
            "`sentence_index` is zero-based within that title's sentence list, not the paragraph's position in `context`. "
            "Use only titles and sentences present in the supplied context; do not return objects such as `{title, index}`. "
            "No answer or supporting-fact label is included in this input.\n"
        )
    (manifest_path.parent / "AGENT.md").write_text(instructions, encoding="utf-8")
    return count


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", choices=sorted(SOURCES))
    parser.add_argument("--output-dir", type=Path, required=True,
                        help="New directory outside dataset/; pass it to selforg init --input")
    parser.add_argument("--limit", type=int, help="Prepare the first N cases for a small run")
    args = parser.parse_args(argv)
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be at least 1")
    try:
        count = prepare(args.dataset, args.output_dir, args.limit)
    except (OSError, ValueError) as exc:
        parser.exit(1, f"prepare: {exc}\n")
    print(json.dumps({"dataset": args.dataset, "cases": count,
                      "input_dir": str(args.output_dir.expanduser().resolve()),
                      "agent_fields": (["task_id", "prompt", "entry_point"] if args.dataset == "humaneval"
                                       else (["task_id", "problem"] if args.dataset == "math" else ["task_id", "question", "context"]))}))


if __name__ == "__main__":
    main()
