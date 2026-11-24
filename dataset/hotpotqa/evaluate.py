#!/usr/bin/env python3
"""Score HotpotQA answer and supporting-fact predictions; print aggregate metrics only."""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import re
import string


DEFAULT_GOLD = Path(__file__).resolve().parent / "source" / "hotpot_dev_distractor_v1.json"


def normalize_answer(value: str) -> str:
    value = "".join(char for char in value.lower() if char not in set(string.punctuation))
    value = re.sub(r"\b(a|an|the)\b", " ", value)
    return " ".join(value.split())


def answer_scores(prediction: str, gold: str) -> tuple[float, float, float, float]:
    pred, target = normalize_answer(prediction), normalize_answer(gold)
    em = float(pred == target)
    if (pred in {"yes", "no", "noanswer"} and pred != target) or \
            (target in {"yes", "no", "noanswer"} and pred != target):
        return em, 0.0, 0.0, 0.0
    predicted, expected = pred.split(), target.split()
    common = Counter(predicted) & Counter(expected)
    same = sum(common.values())
    if not same:
        return em, 0.0, 0.0, 0.0
    precision, recall = same / len(predicted), same / len(expected)
    f1 = 2 * precision * recall / (precision + recall)
    return em, f1, precision, recall


def fact_scores(prediction, gold) -> tuple[float, float, float, float]:
    predicted, expected = set(map(tuple, prediction)), set(map(tuple, gold))
    same = len(predicted & expected)
    precision = same / len(predicted) if predicted else 0.0
    recall = same / len(expected) if expected else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    em = float(predicted == expected)
    return em, f1, precision, recall


def valid_facts(value) -> bool:
    return isinstance(value, list) and all(
        isinstance(pair, list) and len(pair) == 2 and isinstance(pair[0], str)
        and isinstance(pair[1], int) and not isinstance(pair[1], bool)
        for pair in value)


def evaluate(gold_path: Path, prediction_path: Path, *, task_ids=None) -> dict:
    gold_rows = json.loads(gold_path.read_text(encoding="utf-8"))
    predictions = json.loads(prediction_path.read_text(encoding="utf-8"))
    if not isinstance(gold_rows, list) or not isinstance(predictions, dict):
        raise ValueError("Expected a gold JSON array and prediction JSON object")
    if task_ids is not None:
        if not isinstance(task_ids, (list, tuple)) or not task_ids or any(not isinstance(task_id, str) or not task_id for task_id in task_ids):
            raise ValueError("task_ids must be a nonempty list of nonempty IDs")
        if len(set(task_ids)) != len(task_ids):
            raise ValueError("task_ids must be unique")
        by_id = {row.get("_id"): row for row in gold_rows if isinstance(row, dict)}
        missing = [task_id for task_id in task_ids if task_id not in by_id]
        if missing:
            raise ValueError("Requested task_ids are absent from gold")
        gold_rows = [by_id[task_id] for task_id in task_ids]
    answers, facts = predictions.get("answer"), predictions.get("sp")
    if not isinstance(answers, dict) or not isinstance(facts, dict):
        raise ValueError("Predictions must contain answer and sp dictionaries")
    names = ("em", "f1", "prec", "recall")
    metrics = {key: 0.0 for key in (
        "em", "f1", "prec", "recall", "sp_em", "sp_f1", "sp_prec", "sp_recall",
        "joint_em", "joint_f1", "joint_prec", "joint_recall")}
    missing_answer = missing_facts = 0
    for row in gold_rows:
        task_id = row["_id"]
        has_answer = task_id in answers and isinstance(answers[task_id], str)
        has_facts = task_id in facts and valid_facts(facts[task_id])
        if not has_answer:
            missing_answer += 1
        else:
            scores = answer_scores(answers[task_id], row["answer"])
            for name, score in zip(names, scores):
                metrics[name] += score
        if not has_facts:
            missing_facts += 1
        else:
            scores = fact_scores(facts[task_id], row["supporting_facts"])
            for name, score in zip(names, scores):
                metrics[f"sp_{name}"] += score
        if has_answer and has_facts:
            em, _, precision, recall = answer_scores(answers[task_id], row["answer"])
            sp_em, _, sp_precision, sp_recall = fact_scores(facts[task_id], row["supporting_facts"])
            joint_precision, joint_recall = precision * sp_precision, recall * sp_recall
            metrics["joint_em"] += em * sp_em
            metrics["joint_prec"] += joint_precision
            metrics["joint_recall"] += joint_recall
            metrics["joint_f1"] += (2 * joint_precision * joint_recall /
                                    (joint_precision + joint_recall)
                                    if joint_precision + joint_recall else 0.0)
    count = len(gold_rows)
    if count == 0:
        raise ValueError("Gold file contains no records")
    for key in metrics:
        metrics[key] /= count
    return {"count": count, "missing_answers": missing_answer,
            "missing_supporting_facts": missing_facts, **metrics}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("predictions", type=Path, help="HotpotQA answer/sp JSON")
    parser.add_argument("--gold", type=Path, default=DEFAULT_GOLD)
    args = parser.parse_args(argv)
    try:
        print(json.dumps(evaluate(args.gold, args.predictions), indent=2))
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
        parser.exit(1, f"evaluate: {exc}\n")


if __name__ == "__main__":
    main()
