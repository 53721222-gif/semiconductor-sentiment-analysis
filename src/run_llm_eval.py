"""Run, resume or replay one prompt condition. Cache one line per HTTP attempt."""
import argparse
import json
import os
import re
import time
from collections import defaultdict
from contextlib import nullcontext
from datetime import datetime, timezone

import requests
from filelock import FileLock
from jsonschema import Draft202012Validator

from config import PROJECT_DIR
from llm_client import complete, settings
from prepare_llm_inputs import forbidden
from stage3_io import (OUTPUT_DIR, RESULT_FIELDS, atomic_file, canonical, digest, load_inputs,
                       sample_args, scope, write_csv)
from verify_outputs import verify

PROMPTS = PROJECT_DIR / "prompts"
CACHE = PROJECT_DIR / "data/cache/llm"
EXTRA_FIELDS = ["cache_key", "attempts", "retries", "first_json_valid", "first_schema_valid",
                "quote_total", "quote_matched", "prompt_tokens", "completion_tokens", "elapsed_s"]


def condition(manifest, group):
    spec = manifest["groups"][group]
    parts = [(PROMPTS / (name + ".txt")).read_text(encoding="utf-8").strip() for name in spec["parts"]]
    schema = json.loads((PROMPTS / (spec["schema"] + ".schema.json")).read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    parts.append("只返回符合以下 JSON Schema 的一个 JSON 对象。\n" + canonical(schema))
    return spec, "\n\n".join(parts), schema


def model_document(row, include_sections):
    view = row["view"]
    if set(view) != {"company", "passages"} or not isinstance(view["company"], str):
        raise ValueError("底稿含非白名单字段或公司名称无效")
    tags = row["sections"]
    if len(tags) != len(view["passages"]) or set(tags) - {"operations", "forecast", "risk", "legal", "other"}:
        raise ValueError("底稿章节标签异常")
    for p in view["passages"]:
        if (set(p) != {"paragraph_id", "text"} or not re.fullmatch(r"P\d{3,}", p["paragraph_id"])
                or not p["text"].strip() or forbidden(p["text"])):
            raise ValueError(f"{row['report_id']} 段落包含非白名单字段、敏感表述或无效段号；请重建底稿")
    return dict(view, sections=tags) if include_sections else view


def cache_history(path, writable):
    """Accept an interrupted final append only. Never silently skip a damaged full line."""
    records = defaultdict(list)
    if not path.exists():
        return records
    with path.open("r+b" if writable else "rb") as f:
        while True:
            pos = f.tell()
            line = f.readline()
            if not line:
                break
            if not line.endswith(b"\n"):
                if writable:
                    f.seek(pos)
                    f.truncate()
                break
            rec = json.loads(line)
            if rec["key"] != digest(rec["identity"]):
                raise ValueError(f"缓存标识损坏：{path.name} byte {pos}")
            records[rec["key"]].append(rec)
    return records


def append_record(path, record):
    with path.open("ab") as f:
        f.write((canonical(record) + "\n").encode())
        f.flush()
        os.fsync(f.fileno())


def validate_record(rec, schema, passages):
    if "content" not in rec:
        return None
    result = verify(rec["content"], schema, passages)
    if rec.get("finish_reason") not in ("stop", None):
        result.update(valid=False)
        for k in ("scores", "warning", "HCS"):
            result.pop(k, None)
        result["errors"].append("finish_reason=" + str(rec["finish_reason"]))
    return result


def result_row(r, group, key, history, check):
    base = dict(report_id=r["report_id"], input_hash=r["input_hash"], group=group, cache_key=key)
    if not r["view"]["passages"]:
        return dict(base, status="empty_input")
    if not history:
        return dict(base, status="missing_cache")
    first = next((a.get("validation") for a in history if a.get("validation") is not None), None)
    row = dict(base, attempts=len(history), retries=len(history)-1,
               elapsed_s=round(sum(a["elapsed_s"] for a in history), 4),
               first_json_valid=int(first["json_valid"]) if first else None,
               first_schema_valid=int(first["schema_valid"]) if first else None)
    for metric in ("prompt_tokens", "completion_tokens"):
        usages = [a["usage"][metric] for a in history if metric in (a.get("usage") or {})]
        row[metric] = sum(usages) if usages else None
    if check is None:
        return dict(row, status="api_error")
    row.update(quote_total=check["quote_total"], quote_matched=check["quote_matched"])
    if not check["valid"]:
        return dict(row, status="invalid_output")
    return dict(row, status="ok", score=check["HCS"], HCS=check["HCS"],
                warning=check["warning"], **check["scores"])


def run(args, manifest):
    label = scope(args.split, args.limit)
    reports = load_inputs(args.split, args.limit)
    spec, system, schema = condition(manifest, args.group)
    run_dir = OUTPUT_DIR / label / args.group
    meta_path = run_dir / "run.json"
    prior = {}
    if args.offline and meta_path.exists():
        prior = json.loads(meta_path.read_text(encoding="utf-8"))["parameters"]
    params = settings(prior, args.temperature, args.max_tokens)
    cache = CACHE / (args.group + ".jsonl")
    if not args.offline:
        CACHE.mkdir(parents=True, exist_ok=True)
    # A single writer per experiment also prevents paying twice for one key.
    lock = nullcontext() if args.offline else FileLock(str(cache) + ".lock")
    common = dict(group=args.group, prompt_version=manifest["version"], schema_version=manifest["schema_version"],
                  prompt_hash=digest(system), schema_hash=digest(schema), parameters=params)
    rows = []
    with lock, (nullcontext() if args.offline else requests.Session()) as session:
        histories = cache_history(cache, writable=not args.offline)
        if not args.offline:
            with atomic_file(meta_path) as f:
                json.dump(common, f, ensure_ascii=False, indent=2)
        abort = None
        for r in reports:
            view = r["view"]
            user = model_document(r, spec["sections"])
            messages = [{"role":"system","content":system},{"role":"user","content":canonical(user)}]
            ident = dict(common, report_id=r["report_id"], input_hash=r["input_hash"],
                         message_hash=digest(messages))
            key = digest(ident)
            history = histories[key]
            check = validate_record(history[-1], schema, view["passages"]) if history else None
            if view["passages"] and not args.offline and not abort and not (check and check["valid"]):
                api_key = os.getenv("LLM_API_KEY", "").strip()
                if not api_key:
                    raise SystemExit("LLM_API_KEY 缺失；请填写本地 .env 或使用 --offline")
                for attempt in range(args.max_retries + 1):
                    rec = complete(session, params, messages, api_key)
                    check = validate_record(rec, schema, view["passages"])
                    rec.update(key=key, identity=ident, attempt=len(history)+1, retries=len(history),
                               utc=datetime.now(timezone.utc).isoformat(), validation=check)
                    append_record(cache, rec)
                    history.append(rec)
                    if check and check["valid"]:
                        break
                    if not check and not rec["retryable"]:
                        abort = rec.get("error", "服务拒绝请求")
                        break
                    if attempt < args.max_retries:
                        time.sleep(max(min(2 ** attempt, 30), rec["retry_after"]))
            row = result_row(r, args.group, key, history, check)
            if abort and not history and row["status"] == "missing_cache":
                row["status"] = "not_attempted"
            rows.append(row)
            print(r["report_id"], row["status"], flush=True)
    # First-pass JSON syntax and schema rates are over reports returning model content.
    # Coverage and status counts expose absent responses and failed requests separately.
    statuses = {s:sum(row["status"] == s for row in rows) for s in sorted({r["status"] for r in rows})}
    firsts = [r for r in rows if r.get("first_schema_valid") is not None]
    summary = dict(reports=len(rows), statuses=statuses, first_response_count=len(firsts),
                   first_json_valid_rate=sum(r["first_json_valid"] for r in firsts)/len(firsts) if firsts else None,
                   first_schema_valid_rate=sum(r["first_schema_valid"] for r in firsts)/len(firsts) if firsts else None,
                   missing_report_ids=[r["report_id"] for r in rows if r["status"] == "missing_cache"])
    # Offline misses never overwrite the successful run's configuration.
    with atomic_file(run_dir / ("offline_summary.json" if args.offline else "summary.json")) as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)
    write_csv(run_dir / ("offline_results.csv" if args.offline else "results.csv"),
              RESULT_FIELDS + EXTRA_FIELDS, rows)
    print(canonical(summary))
    if abort:
        print(f"批次提前停止：{abort}。请核对模型、账户与端点配置。")
    return 0 if all(r["status"] == "ok" for r in rows) and rows else 2


def main():
    manifest = json.loads((PROMPTS / "experiments.json").read_text(encoding="utf-8"))
    parser = sample_args(argparse.ArgumentParser(description=__doc__))
    parser.add_argument("--group", choices=manifest["groups"], default="full")
    parser.add_argument("--temperature", type=float)
    parser.add_argument("--max-tokens", type=int)
    parser.add_argument("--max-retries", type=int, default=2)
    parser.add_argument("--offline", action="store_true")
    args = parser.parse_args()
    if args.max_retries < 0:
        parser.error("--max-retries 必须为非负整数")
    raise SystemExit(run(args, manifest))


if __name__ == "__main__":
    main()
