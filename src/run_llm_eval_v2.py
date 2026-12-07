"""Concurrent v2 scoring with attempt journals and pre-blind rule lock."""
import argparse
import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from datetime import datetime, timezone
from itertools import islice

import requests
from filelock import FileLock
from jsonschema import Draft202012Validator

from llm_client import complete, settings
from run_llm_eval import append_record, cache_history, validate_record, result_row, EXTRA_FIELDS
from scoring_data_v2 import EXPS, OUT, VERSION, PROMPTS, documents, passages, rules, write_json
from stage3_io import RESULT_FIELDS, canonical, digest, write_csv


def condition(exp):
    spec = json.loads((PROMPTS/"experiments.json").read_text())["groups"][exp]
    schema = json.loads((PROMPTS/(spec["schema"]+".schema.json")).read_text())
    Draft202012Validator.check_schema(schema)
    parts = [(PROMPTS/(part+".txt")).read_text().strip() for part in spec["parts"]]
    parts.append("仅输出符合此 JSON Schema 的对象。\n"+canonical(schema))
    return spec, schema, "\n\n".join(parts)


class RateLimit:
    def __init__(self,rpm):
        self.interval = 60/rpm
        self.next_start = 0
        self.lock = threading.Lock()

    def wait(self):
        with self.lock:
            delay = self.next_start-time.monotonic()
            if delay>0:
                time.sleep(delay)
            self.next_start = time.monotonic()+self.interval

    def defer(self,seconds):
        with self.lock:
            self.next_start = max(self.next_start,time.monotonic()+seconds)


def run(dataset, exp, limit=None, workers=1, offline=False, rpm=30, freeze=False):
    tag = dataset if limit is None else f"{dataset}-n{limit}"
    folder = OUT/VERSION/"scores"/tag/exp
    meta = folder/"run.json"
    lockpath = OUT/"development_freeze.json"
    prior = json.loads(meta.read_text())["parameters"] if meta.exists() else {}
    params = prior if offline and prior else settings(prior,None,None)
    signature = rules(params)
    if freeze:
        if dataset!="A" or limit is not None:
            raise ValueError("规则冻结应使用完整 A 组")
        if lockpath.exists() and json.loads(lockpath.read_text())!=signature:
            raise ValueError("已有不同的冻结版本，请将新研究版本独立归档")
        for name in EXPS:
            metadata = OUT/VERSION/"scores"/"A"/name/"run.json"
            if not metadata.exists() or json.loads(metadata.read_text())["parameters"] != params:
                raise ValueError(f"A {name} 缺少当前模型的完整运行记录")
            if not run("A", name, workers=workers, offline=True):
                raise ValueError(f"A {name} 当前配置缓存未全部通过")
        write_json(lockpath,signature)
        return True
    if dataset in ("B","C") and (not lockpath.exists() or json.loads(lockpath.read_text())!=signature):
        raise ValueError("B/C 需要与当前模型和代码一致的开发规则冻结文件")
    spec,schema,system = condition(exp)
    cache = OUT/"cache"/f"{VERSION}-{dataset}-{exp}.jsonl"
    if not offline:
        cache.parent.mkdir(parents=True,exist_ok=True)
    serial = threading.Lock()
    stop = threading.Event()
    gate = RateLimit(rpm)
    batch_lock = nullcontext() if offline else FileLock(str(cache)+".lock")
    with batch_lock:
        histories = cache_history(cache,not offline)
        common = dict(dataset=dataset, group=exp, parameters=params, prompt_version=VERSION,
                      prompt_hash=digest(system),schema_hash=digest(schema),rules_hash=digest(signature))
        if not offline:
            write_json(meta,common)

        def score(doc):
            rid,source_sha,raw = doc
            ps = passages(raw,spec["sections"])
            messages = [dict(role="system",content=system),dict(role="user",content=canonical({"passages":ps}))]
            ident = dict(common,report_id=rid,input_hash=source_sha,message_hash=digest(messages))
            key = digest(ident)
            history = histories[key]
            check = validate_record(history[-1],schema,ps) if history else None
            if ps and not offline and not (check and check["valid"]):
                token = os.environ.get("LLM_API_KEY","").strip()
                if not token:
                    raise ValueError("缺少 LLM_API_KEY")
                with requests.Session() as session:
                    for attempt in range(3):
                        if stop.is_set():
                            break
                        gate.wait()
                        if stop.is_set():
                            break
                        rec = complete(session,params,messages,token)
                        check = validate_record(rec,schema,ps)
                        if check and check["schema_valid"]:
                            rec["parsed"] = json.loads(rec["content"])
                        rec.update(key=key,identity=ident,attempt=len(history)+1,retries=len(history),
                                   utc=datetime.now(timezone.utc).isoformat(),validation=check)
                        with serial:
                            append_record(cache,rec)
                            history.append(rec)
                        if check and check["valid"]:
                            break
                        if not check and not rec["retryable"]:
                            stop.set()
                            break
                        if rec.get("http_status")==429:
                            gate.defer(max(2**attempt,rec["retry_after"]))
                        elif attempt<2:
                            time.sleep(max(2**attempt,rec["retry_after"]))
            r = result_row(dict(report_id=rid,input_hash=source_sha,view={"passages":ps}),exp,key,history,check)
            first_check = next((h["validation"] for h in history if h.get("validation") is not None), {})
            r["first_quote_total"] = first_check.get("quote_total")
            r["first_quote_matched"] = first_check.get("quote_matched")
            if stop.is_set() and not history and not offline:
                r["status"]="not_attempted"
            if "content" in (history[-1] if history else {}):
                # Rough fallback only for calls lacking usage. One token per CJK char,
                # about four other characters per token. Sum all attempts.
                estimates = []
                for h in history:
                    if h.get("http_status")!=200:
                        continue
                    usage=h.get("usage") or {}
                    if usage.get("total_tokens") is not None:
                        estimates.append(usage["total_tokens"])
                    else:
                        s=system+messages[1]["content"]+str(h.get("content",""))
                        chinese=sum('\u4e00'<=c<='\u9fff' for c in s)
                        estimates.append(round(chinese+(len(s)-chinese)/4))
                r["total_tokens_est"]=sum(estimates)
            return r

        docs = islice(documents(dataset),limit)
        with ThreadPoolExecutor(max_workers=workers) as pool:
            rows = list(pool.map(score,docs))
        expected = {"A": 30, "B": 120, "C": 2763}[dataset]
        if len(rows) != min(limit or expected, expected) or len({r["report_id"] for r in rows}) != len(rows):
            raise ValueError("样本数或唯一报告编号与 v2 协议不符")
        suffix="offline_" if offline else ""
        write_csv(folder/(suffix+"results.csv"),RESULT_FIELDS+EXTRA_FIELDS+["total_tokens_est","first_quote_total","first_quote_matched"],rows)
        missing=[r["report_id"] for r in rows if r["status"]=="missing_cache"]
        statuses={s:sum(r["status"]==s for r in rows) for s in sorted({r["status"] for r in rows})}
        write_json(folder/(suffix+"summary.json"),dict(statuses=statuses,missing_report_ids=missing))
        print(tag,exp,statuses,missing)
        return bool(rows) and all(r["status"]=="ok" for r in rows)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset",choices=list("ABC"),required=True)
    parser.add_argument("--exp",choices=EXPS,default="full")
    parser.add_argument("--limit",type=int)
    parser.add_argument("--workers",type=int,default=2)
    parser.add_argument("--rpm",type=int,default=30)
    parser.add_argument("--offline",action="store_true")
    parser.add_argument("--freeze-rules",action="store_true")
    a=parser.parse_args()
    if min(a.workers,a.rpm,a.limit if a.limit is not None else 1)<1:
        parser.error("limit/workers/rpm 必须为正数")
    raise SystemExit(0 if run(a.dataset,a.exp,a.limit,a.workers,a.offline,a.rpm,a.freeze_rules) else 2)
