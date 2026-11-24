#!/usr/bin/env python3
"""Download the public benchmark source files into ignored local source directories."""
from __future__ import annotations

import hashlib
from pathlib import Path
import sys
import shutil
import subprocess
import tempfile
from urllib.error import URLError
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parent
FILES = [
    {
        "name": "HumanEval",
        "target": ROOT / "humaneval" / "source" / "HumanEval.jsonl.gz",
        "urls": ["https://raw.githubusercontent.com/openai/human-eval/master/data/HumanEval.jsonl.gz"],
        "sha256": "b796127e635a67f93fb35c04f4cb03cf06f38c8072ee7cee8833d7bee06979ef",
    },
    {
        "name": "HotpotQA dev distractor",
        "target": ROOT / "hotpotqa" / "source" / "hotpot_dev_distractor_v1.json",
        "urls": [
            "http://curtis.ml.cmu.edu/datasets/hotpot/hotpot_dev_distractor_v1.json",
            "https://hf-mirror.com/datasets/RAGLAB/data/resolve/main/eval_datasets/HotPotQA/hotpot_dev_distractor_v1.json",
            "https://huggingface.co/datasets/RAGLAB/data/resolve/main/eval_datasets/HotPotQA/hotpot_dev_distractor_v1.json?download=true",
        ],
        # SHA-256 published on the Hugging Face mirror's file page.
        "sha256": "4e9ecb5c8d3b719f624d66b60f8d56bf227f03914f5f0753d6fa1b359d7104ea",
    },
]


def digest(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            hasher.update(block)
    return hasher.hexdigest()


def transfer(url: str, destination: Path):
    request = Request(url, headers={"User-Agent": "selforg-harness-dataset-setup/1.0"})
    try:
        with urlopen(request, timeout=30) as response, destination.open("wb") as stream:
            while block := response.read(1024 * 1024):
                stream.write(block)
    except (OSError, URLError, TimeoutError):
        # curl can use the host's system TLS/proxy configuration when Python's
        # TLS route is unavailable. The caller still verifies the pinned hash.
        executable = shutil.which("curl")
        if not executable:
            raise
        result = subprocess.run([executable, "-fsSL", "--max-time", "90", "--retry", "1",
                                 "--output", str(destination), url], capture_output=True)
        if result.returncode:
            raise ValueError(f"curl download failed with status {result.returncode}")


def fetch(name: str, urls: list[str], target: Path, expected_hash: str | None):
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists() and not target.is_symlink():
        actual = digest(target)
        if expected_hash is None or actual == expected_hash:
            print(f"{name}: already present ({target.stat().st_size} bytes, sha256 {actual})")
            return
        raise ValueError(f"Existing {name} file has an unexpected SHA-256; move it aside before retrying")
    failures = []
    for url in urls:
        temp_path = None
        try:
            with tempfile.NamedTemporaryFile(prefix="dataset-", suffix=".part", dir=target.parent, delete=False) as temp:
                temp_path = Path(temp.name)
            transfer(url, temp_path)
            actual = digest(temp_path)
            if expected_hash is not None and actual != expected_hash:
                raise ValueError(f"downloaded SHA-256 {actual} did not match expected {expected_hash}")
            temp_path.replace(target)
            print(f"{name}: downloaded from {url} ({target.stat().st_size} bytes, sha256 {actual})")
            return
        except (OSError, URLError, TimeoutError, ValueError) as exc:
            failures.append(f"{url}: {exc}")
            if temp_path is not None:
                temp_path.unlink(missing_ok=True)
    raise ValueError(f"Could not fetch {name}: " + "; ".join(failures))


def main():
    try:
        for item in FILES:
            fetch(item["name"], item["urls"], item["target"], item["sha256"])
    except (OSError, ValueError) as exc:
        sys.exit(f"download: {exc}")


if __name__ == "__main__":
    main()
