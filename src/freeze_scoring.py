"""Freeze the complete C ledger, including terminal invalid outputs, before joining outcomes."""
import argparse
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
from filelock import FileLock

from pipeline_v2 import PROJECT_DIR, V2, RESTRICTED, digest, json_write, sha256
from stage3_io import digest as request_digest, atomic_file

SAMPLES = V2 / "samples"
LOCK = SAMPLES / "scoring_lock.json"
PANEL = SAMPLES / "C_evaluation_after_lock.csv"
RECEIPT = SAMPLES / "C_evaluation_after_lock.receipt.json"
DIMS = [f"D{i}" for i in range(1, 6)]


def validate(scores, inputs):
    expected = {}
    with inputs.open() as f:
        for line in f:
            doc = json.loads(line)
            rid = doc["report_id"]
            if rid in expected or digest(doc["passages"]) != doc["input_hash"]:
                raise ValueError("Duplicate or corrupt C input: " + rid)
            expected[rid] = doc["input_hash"]
    if scores.report_id.duplicated().any() or dict(zip(scores.report_id, scores.input_hash)) != expected:
        raise ValueError("Each C input and its hash must appear exactly once")
    if any(k.startswith(("alpha_", "actual_", "surprise_")) for k in scores):
        raise ValueError("Outcome field in scores")
    ok = scores.status.eq("ok")
    if not ok.any() or not scores.status.isin(["ok", "invalid_output"]).all() or not scores.group.eq("full").all():
        raise ValueError("Require full group with only completed ok/invalid_output rows")
    values = scores.loc[ok, DIMS]
    if not values.isin(range(1,6)).all().all():
        raise ValueError("Invalid dimension scores")
    hcs = 5*(values.sum(axis=1)-5)
    if not all(scores.loc[ok,k].eq(hcs).all() for k in ["HCS","score"]) or not scores.loc[ok,"warning"].eq(values.max(axis=1)>=3).all():
        raise ValueError("Invalid HCS or warning")
    if scores.loc[~ok, ["score","warning","HCS",*DIMS]].notna().any().any():
        raise ValueError("Failed rows must have empty predictions")
    return dict(n=len(scores), n_ok=int(ok.sum()), coverage=float(ok.mean()),
                failed_report_ids=sorted(scores.loc[~ok,"report_id"]))


def freeze(scores, rules):
    inputs = SAMPLES/"C_scoring_inputs.jsonl"
    params = json.loads(rules.read_text())
    meta = json.loads((scores.parent/"run.json").read_text())
    if (meta["dataset"],meta["group"],meta["rules_hash"]) != ("C","full",request_digest(params)):
        raise ValueError("Score run does not match frozen development rules")
    frozen = RESTRICTED/"scoring_freeze"
    frozen.mkdir(parents=True,exist_ok=True,mode=0o700)
    with FileLock(str(LOCK)+".lck"):
        record = {"inputs_sha256":sha256(inputs)}
        for name, source in [("scores",scores),("rules",rules)]:
            fingerprint = sha256(source)
            dest = frozen/(name+"_"+fingerprint+source.suffix)
            if not dest.exists():
                shutil.copyfile(source,dest)
                dest.chmod(0o444)
            if sha256(dest)!=fingerprint:
                raise ValueError("Frozen copy changed")
            record[name+"_path"] = str(dest.relative_to(PROJECT_DIR))
            record[name+"_sha256"] = fingerprint
        df = pd.read_csv(PROJECT_DIR/record["scores_path"])
        record.update(validate(df,inputs))
        if LOCK.exists():
            old = json.loads(LOCK.read_text())
            if any(old.get(k)!=v for k,v in record.items()):
                raise ValueError("Existing C lock differs; refusing replacement")
        else:
            record["frozen_at"] = datetime.now(timezone.utc).isoformat()
            json_write(LOCK,record)
    print(f"C coverage {record['n_ok']}/{record['n']}; failures in {LOCK}")


def verified_lock():
    if not LOCK.is_file():
        raise ValueError("scoring_lock.json is required before C outcome access")
    lock = json.loads(LOCK.read_text())
    for name,path in [("inputs",SAMPLES/"C_scoring_inputs.jsonl"),
                      ("scores",PROJECT_DIR/lock["scores_path"]),("rules",PROJECT_DIR/lock["rules_path"])]:
        if sha256(path)!=lock[name+"_sha256"]:
            raise ValueError("C lock hash mismatch: "+name)
    return lock


def join_outcomes():
    lock = verified_lock()
    scores = pd.read_csv(PROJECT_DIR/lock["scores_path"]).rename(columns={"status":"prediction_status"})
    outcomes = pd.read_csv(RESTRICTED/"C_outcomes.csv",dtype={"stock_code":str,"sw_l3":str}).rename(columns={"status":"earnings_status"})
    if set(scores.report_id)!=set(outcomes.report_id):
        raise ValueError("Outcome universe differs from frozen C")
    panel = scores.merge(outcomes,on="report_id",validate="one_to_one",suffixes=(False,False))
    with atomic_file(PANEL,"utf-8-sig") as f:
        panel.to_csv(f,index=False)
    json_write(RECEIPT,dict(panel_sha256=sha256(PANEL),lock_sha256=sha256(LOCK)))
    print(PANEL,len(panel))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scores",type=Path,default=Path("results/v2/v1.1.1/scores/C/full/results.csv"))
    parser.add_argument("--rules",type=Path,default=Path("results/v2/development_freeze.json"))
    args=parser.parse_args()
    freeze(PROJECT_DIR/args.scores,PROJECT_DIR/args.rules)


if __name__=="__main__":
    main()
