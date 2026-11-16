#!/usr/bin/env python3
"""Install the complete pinned MATH splits; normalize rows without exposing labels."""
from __future__ import annotations

import gzip
import json
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from dataset.download import digest, fetch

REPOSITORY = 'DigitalLearningGmbH/MATH-lighteval'
REVISION = '0530c78699ea5e8eb5530600900e1f328b48acad'
SPLITS = {
    'train': (7500, 'eca6e667f4305dd5e5ba09b4fd55e7f3174a0fbe361cdfd4c44758b593a76933'),
    'test': (5000, '7dca8d6e41af88ecf82f2b5f36eb5530e083aaaa86ee325f62bd5c31535178c6'),
}
SOURCE = Path(__file__).resolve().parent / 'source'


def install():
    try:
        import pyarrow.parquet as parquet
    except ImportError as exc:
        raise SystemExit('MATH download/conversion needs pyarrow; install dataset/math/requirements.txt in a data environment') from exc
    records = []
    for split, (expected_count, checksum) in SPLITS.items():
        filename = f'{split}-00000-of-00001.parquet'
        urls = [f'https://{host}/datasets/{REPOSITORY}/resolve/{REVISION}/data/{filename}'
                for host in ('hf-mirror.com', 'huggingface.co')]
        raw = SOURCE / filename
        fetch(f'MATH {split}', urls, raw, checksum)
        rows = parquet.read_table(raw).to_pylist()
        if len(rows) != expected_count:
            raise ValueError(f'{split}: expected {expected_count} rows, got {len(rows)}')
        target = SOURCE / f'{split}.jsonl.gz'
        with tempfile.NamedTemporaryFile(dir=SOURCE, delete=False) as temp:
            temporary = Path(temp.name)
        try:
            with temporary.open('wb') as stream, gzip.GzipFile(filename='', fileobj=stream, mode='wb', mtime=0) as output:
                for index, row in enumerate(rows):
                    if not all(isinstance(row.get(k), str) and row[k].strip() for k in ('problem', 'solution', 'type', 'level')):
                        raise ValueError(f'{split} row {index}: missing required original fields')
                    item = {'task_id': f'math/{split}/{index:05d}', **{k: row[k] for k in ('problem', 'solution', 'type', 'level')}}
                    output.write((json.dumps(item, ensure_ascii=False, separators=(',', ':')) + '\n').encode())
            temporary.replace(target)
        finally:
            temporary.unlink(missing_ok=True)
        records.append({'split': split, 'count': len(rows), 'parquet_sha256': checksum,
                        'jsonl_sha256': digest(target), 'task_id_format': f'math/{split}/ROW_INDEX_5_DIGITS'})
        print(f'{split}: normalized {len(rows)} rows, sha256 {digest(target)}')
    provenance = {'repository': REPOSITORY, 'revision': REVISION, 'splits': records,
                  'ordering': 'Original pinned default-config parquet row order; no train/test concatenation.'}
    (SOURCE / 'provenance.json').write_text(json.dumps(provenance, indent=2) + '\n', encoding='utf-8')
    return provenance


if __name__ == '__main__':
    try:
        install()
    except (OSError, ValueError) as exc:
        raise SystemExit(f'MATH download: {exc}')
