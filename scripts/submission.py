"""Stage a minimal course submission and reproduce its paper outputs without credentials."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

import pandas as pd

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"src"))
from analyze_stage4_empirical import prepare,write_results,EARN,ALPHAS
from evaluate_text_v2 import metrics
from freeze_scoring import verified_lock,LOCK,PANEL,RECEIPT
from pipeline_v2 import sha256
from scoring_data_v2 import EXPS,VERSION
from stage3_io import DIMS
from make_paper_figures import generate

RES=Path("results/v2")/VERSION
DATA=Path("data/paper")
TOKEN=re.compile(rb"(?:sk-(?:proj-)?[A-Za-z0-9_-]{20,}|gh[pousr]_[A-Za-z0-9]{30,}|(?i:(?:llm_api_key|deepseek_api_key|api_key|access_token))[\"']?\s*[:=]\s*[\"']?[A-Za-z0-9_\-]{16,})")


def scan(folder):
    for path in folder.rglob("*"):
        if path.is_symlink() or (path.name.startswith(".env") and path.name!=".env.example"):
            raise ValueError(f"Excluded entry: {path.relative_to(folder)}")
        if not path.is_file():
            continue
        if path.suffix.lower()==".pdf" and path.relative_to(folder)!=Path("docs/FINAL_REPORT_DRAFT.pdf"):
            raise ValueError(f"Unexpected PDF: {path.name}")
        if path.suffix.lower() in {".zip",".gz",".tar",".7z",".rar",".textclipping",".pem",".p12"} or path.stat().st_size>15_000_000:
            raise ValueError(f"Unexpected archive, credential file or large file: {path.name}")
        payload=path.read_bytes()
        if payload.startswith(b"%PDF-") and path.relative_to(folder)!=Path("docs/FINAL_REPORT_DRAFT.pdf"):
            raise ValueError(f"Unexpected PDF content: {path.name}")
        if TOKEN.search(payload):
            raise ValueError(f"Potential plaintext credential in {path.name}")


def stage(dst):
    from evaluate_text_v2 import evaluate
    src=ROOT
    if dst.exists():
        raise ValueError("Select a new, empty destination path")
    dst.mkdir(parents=True)
    def copy(rel):
        dest=dst/rel
        dest.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(src/rel,dest)
    for rel in ["README.md","requirements.txt","scripts/submission.py","docs/FINAL_REPORT_DRAFT.md","docs/FINAL_REPORT_DRAFT.pdf",
                "docs/data_quality_report.md","data/processed/v2/annotations/annotation_summary_v1.1.md",
                "config/negative_terms.json","config/stage2.json"]:
        copy(Path(rel))
    for pattern in ["src/*.py","prompts/v1.1.1/*",str(RES/"figures/*.png")]:
        for path in src.glob(pattern):
            if path.is_file():copy(path.relative_to(src))
    (dst/DATA).mkdir(parents=True)
    case=pd.read_csv(src/"results/v2/A_review/examples.csv").query("blind_id=='A023'")
    mapping=pd.read_csv(src/"data/restricted/A_mapping.csv",usecols=["blind_id","rating","last_rating",
                         "maintained_positive","period_end","actual_first_disclosure_date","forecast_value","actual_value"])
    case.merge(mapping,on="blind_id",validate="one_to_one").to_csv(dst/DATA/"case_A023.csv",index=False)
    ratings=pd.read_csv(src/"data/raw/reports_metadata.csv",usecols=["rating"])
    ratings.rating.fillna("缺失").value_counts().to_csv(dst/DATA/"formal_rating_counts.csv")
    member=next((src.parent/"其他小组成员标注数据").glob("03_*.md")).read_text(encoding="utf-8-sig")
    statement=next(line for line in member.splitlines() if "0.776" in line)
    (dst/DATA/"annotation_agreement.md").write_text("# 成员标注汇总报告节选\n\n"+statement.split(" [")[0]+"\n")
    # Revalidate all five B journals against actual sent passages before exporting.
    # evaluate returns False for documented terminal abstentions; check rows below.
    expected=pd.read_csv(src/RES/"evaluation/B/all/metrics.csv")
    evaluate("B","all",None,True)
    vals=pd.read_csv(src/RES/"evaluation/B/all/metrics.csv")
    pd.testing.assert_frame_equal(expected,vals,check_exact=False,rtol=1e-9,atol=1e-12)
    baseline=pd.read_csv(src/RES/"baselines/B.csv")
    gold=pd.read_csv(src/"data/processed/v2/annotations/B_annotations_v1.1.csv",usecols=["report_id","阳性",*DIMS])
    gold=gold.rename(columns={d:"gold_"+d for d in DIMS})
    gold["gold"]=gold.pop("阳性").map({"是":1,"否":0})
    weights=pd.read_csv(src/"data/processed/v2/samples/B_reservation.csv",usecols=["blind_id","design_weight"]).rename(columns={"blind_id":"report_id"})
    gold=gold.merge(weights,validate="one_to_one")
    journals=dst/DATA/"B_predictions.jsonl"
    with journals.open("w") as f:
        for exp in ("b0_rating","b1_dictionary",*EXPS):
            frame=baseline[baseline.group.eq(exp)] if exp.startswith(("b0_","b1_")) else pd.read_csv(src/RES/f"scores/B/{exp}/offline_results.csv")
            if len(frame)!=120 or set(frame.report_id)!=set(gold.report_id) or not frame.status.isin(["ok","invalid_output","missing_rating"]).all():
                raise ValueError("Incomplete B ledger: "+exp)
            joined=frame.merge(gold,on="report_id",validate="one_to_one")
            f.write(joined.to_json(orient="records",lines=True,double_precision=15).rstrip()+"\n")
    lock=verified_lock()
    if json.loads(RECEIPT.read_text())!={"panel_sha256":sha256(PANEL),"lock_sha256":sha256(LOCK)}:
        raise ValueError("C join receipt mismatch")
    c=prepare(pd.read_csv(PANEL,dtype={"stock_code":str,"sw_l3":str}),pd.read_csv(src/RES/"baselines/C.csv"))
    cols=["report_id","stock_code","year","sw_l3","available_date","strict_oos_eligible","role","prediction_status",
          "actual_first_disclosure_date","warning","HCS","b0","b1","band","maintained","single_forecast","divergence",
          "attempts","prompt_tokens","completion_tokens","elapsed_s","total_tokens_est",*ALPHAS,*EARN,"t5_date","t20_date","t60_date"]
    c[cols].to_csv(dst/DATA/"C_events.csv",index=False)
    files=["C_events.csv","B_predictions.jsonl"]
    meta=dict(inputs={n:sha256(dst/DATA/n) for n in files},source_panel_sha256=sha256(PANEL),
              scoring_lock_sha256=sha256(LOCK),n=lock["n"],n_ok=lock["n_ok"])
    (dst/DATA/"manifest.json").write_text(json.dumps(meta,indent=2))
    scan(dst)
    clean={k:v for k,v in os.environ.items() if not any(x in k.upper() for x in ["API_KEY","ACCESS_TOKEN"])}
    clean["PYTHONDONTWRITEBYTECODE"]="1"
    subprocess.run([sys.executable,"scripts/submission.py","--offline"],cwd=dst,env=clean,check=True)
    for rel in [RES/"evaluation/B/all/metrics.csv",*[p.relative_to(src) for p in (src/RES/"empirical").glob("*.csv")]]:
        pd.testing.assert_frame_equal(pd.read_csv(src/rel),pd.read_csv(dst/rel),check_exact=False,rtol=1e-8,atol=1e-11)
    scan(dst)
    print("PASS: paper tables agree with accepted results; four figures rebuilt.",flush=True)


def replay():
    m=json.loads((ROOT/DATA/"manifest.json").read_text())
    for name,digest in m["inputs"].items():
        if sha256(ROOT/DATA/name)!=digest:raise ValueError("Input hash mismatch: "+name)
    scores=pd.read_json(ROOT/DATA/"B_predictions.jsonl",lines=True,precise_float=True)
    scores["unit"]=1.
    stats=[]
    for group,df in scores.groupby("group",sort=False):
        if len(df)!=120 or df.report_id.nunique()!=120:raise ValueError("Incomplete B group")
        # Baseline rows have no operational LLM fields.
        if group.startswith(("b0_","b1_")):
            df=df.drop(columns=["first_json_valid","first_schema_valid","elapsed_s","total_tokens_est","quote_total","first_quote_total"])
        for w in ["unit","design_weight"]:
            stats.append(dict(group=group,weight=w,**metrics(df,w)))
    out=ROOT/RES/"evaluation/B/all"
    out.mkdir(parents=True,exist_ok=True)
    pd.DataFrame(stats).to_csv(out/"metrics.csv",index=False,encoding="utf-8-sig")
    panel=pd.read_csv(ROOT/DATA/"C_events.csv",dtype={"stock_code":str,"sw_l3":str},float_precision="round_trip")
    if len(panel)!=m["n"] or panel.prediction_status.eq("ok").sum()!=m["n_ok"]:raise ValueError("Incomplete C")
    write_results(panel)
    generate()


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    mode=p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--stage",type=Path,help="Create and test a new submission folder")
    mode.add_argument("--offline",action="store_true",help="Recompute B/C tables and figures from saved observations")
    mode.add_argument("--check",action="store_true",help="Scan a staged folder and run a no-key offline rebuild")
    a=p.parse_args()
    if a.stage:stage(a.stage.resolve())
    elif a.check:
        scan(ROOT)
        for k in list(os.environ):
            if "API_KEY" in k.upper():os.environ.pop(k)
        replay()
        scan(ROOT)
    elif (ROOT/DATA/"manifest.json").exists():replay()
    else:
        from evaluate_text_v2 import evaluate
        evaluate("B","all",None,True)
        for group in EXPS:
            statuses=pd.read_csv(ROOT/RES/f"scores/B/{group}/offline_results.csv").status
            if len(statuses)!=120 or not statuses.isin(["ok","invalid_output"]).all():sys.exit("Incomplete B cache")
        subprocess.run([sys.executable,"src/analyze_stage4_empirical.py","--offline","--figures"],cwd=ROOT,check=True)
