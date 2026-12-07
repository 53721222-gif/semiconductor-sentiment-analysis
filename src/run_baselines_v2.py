"""Apply rating and dictionary baselines without loading labels or C outcomes."""
import argparse
import json
import re
import pandas as pd

from run_baselines import B0
from scoring_data_v2 import PROJECT_DIR, OUT, VERSION, SAMPLES, documents, passages
from stage3_io import RESULT_FIELDS, write_csv


def run(dataset):
    sources = {"A":PROJECT_DIR/"data/restricted/A_mapping.csv",
               "B":SAMPLES/"B_reservation.csv","C":SAMPLES/"C_features.csv"}
    id_col = "report_id" if dataset=="C" else "blind_id"
    ratings = pd.read_csv(sources[dataset], usecols=[id_col,"rating"], dtype=str).set_index(id_col, verify_integrity=True).rating
    cfg = json.loads((PROJECT_DIR/"config/negative_terms.json").read_text())
    pattern = re.compile("|".join(map(re.escape, sorted(cfg["terms"],key=len,reverse=True))))
    rows = []
    for rid, sha, raw in documents(dataset):
        base = dict(report_id=rid,input_hash=sha)
        rating = B0.get(ratings.loc[rid])
        rows.append(dict(base,group="b0_rating",status="ok" if rating is not None else "missing_rating",
                         score=rating,warning=int(rating>=2) if rating is not None else None))
        text = [p["text"] for p in passages(raw,True)]
        length = sum(len(re.sub(r"\s","",s)) for s in text)
        hits = sum(len(pattern.findall(s)) for s in text)
        density = 1000*hits/length if length else None
        rows.append(dict(base,group="b1_dictionary",status="ok" if length else "empty_input",
                         score=density,warning=int(density>=cfg["threshold_per_1000"]) if length else None,
                         hits=hits,chars=length))
    if len(rows)!=2*len(ratings) or len({r['report_id'] for r in rows})!=len(ratings):
        raise ValueError("输入覆盖不完整")
    write_csv(OUT/VERSION/"baselines"/(dataset+".csv"),RESULT_FIELDS+["hits","chars"],rows)
    print(dataset,len(ratings),pd.DataFrame(rows).groupby(["group","status"]).size().to_dict(),flush=True)


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--dataset",choices=list("ABC"))
    args=p.parse_args()
    for ds in args.dataset or "ABC":
        run(ds)
