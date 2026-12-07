"""Common sample selection, reproducible serialization and atomic artifacts."""
import argparse
import csv
import hashlib
import json
import os
import tempfile
from contextlib import contextmanager
from pathlib import Path

from config import PROCESSED_DIR, RESULTS_DIR

INPUT_DIR = PROCESSED_DIR / "llm_inputs"
OUTPUT_DIR = RESULTS_DIR / "stage3"
DIMS = tuple(f"D{i}" for i in range(1, 6))
RESULT_FIELDS = ["report_id", "group", "status", "input_hash", "score", "warning", "HCS", *DIMS]


def canonical(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(obj):
    return hashlib.sha256(canonical(obj).encode()).hexdigest()


def sample_args(parser):
    parser.add_argument("--split", choices=["dev", "all"], default="dev")
    parser.add_argument("--limit", type=int)
    return parser


def scope(split, limit):
    if limit is not None and limit <= 0:
        raise ValueError("--limit 必须为正数")
    return split if limit is None else f"{split}-n{limit}"


def candidate_ids():
    with (PROCESSED_DIR / "sample_annotation.csv").open(encoding="utf-8-sig", newline="") as f:
        ids = [r["report_id"] for r in csv.DictReader(f)]
    if len(ids) != 120 or len(set(ids)) != 120 or not all(ids):
        raise ValueError("候选清单应有 120 个唯一非空 report_id，请检查来源")
    return set(ids)


def select(ids, split, limit):
    scope(split, limit)
    pool = set(ids)
    if split == "dev":
        pool -= candidate_ids()
    # Hash ordering with seed 42 is independent of CSV row order.
    return sorted(pool, key=lambda rid: digest([42, rid]))[:limit]


@contextmanager
def atomic_file(path, encoding="utf-8"):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", encoding=encoding,
                                     newline="", delete=False) as f:
        temp = Path(f.name)
        try:
            yield f
            f.flush()
            os.fsync(f.fileno())
            f.close()
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)


def load_inputs(split, limit):
    path = INPUT_DIR / (scope(split, limit) + ".jsonl")
    if not path.exists() and limit:
        path = INPUT_DIR / (split + ".jsonl")
    if not path.exists():
        raise SystemExit(f"缺少 {path.name}，请先用相同 --split / --limit 生成底稿")
    rows = {}
    with path.open(encoding="utf-8") as f:
        for line in f:
            r = json.loads(line)
            rid = r["report_id"]
            if rid in rows or r["input_hash"] != digest(r["view"]):
                raise ValueError(f"底稿重复或哈希失配：{rid}")
            rows[rid] = r
    selected = select(rows, split, limit)  # Repeat the exclusion at the point of use.
    if limit and len(selected) < limit:
        raise ValueError(f"可用样本不足 {limit}，请重建底稿")
    return [rows[rid] for rid in selected]


def write_csv(path, fields, rows):
    with atomic_file(path, "utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)
