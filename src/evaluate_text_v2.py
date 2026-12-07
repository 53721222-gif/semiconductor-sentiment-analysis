"""Evaluate cached v2 scores. B evaluation requires frozen rules. C has no text gold."""
import argparse

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from run_llm_eval_v2 import run
from scoring_data_v2 import EXPS, OUT, VERSION, SAMPLES, V2
from stage3_io import DIMS, atomic_file

BASELINES = ("b0_rating", "b1_dictionary")


def ratio(x, y):
    return x / y if y else np.nan


def midranks(values, weights):
    mass = weights.groupby(values).sum().sort_index()
    return values.map(mass.cumsum() - mass / 2)


def metrics(frame, weight):
    w = frame[weight]
    ok = frame.status.eq("ok")
    out = dict(n=len(frame), n_ok=int(ok.sum()), coverage=ratio(w[ok].sum(), w.sum()))
    for col, name in (("first_json_valid","first_json_rate"),("first_schema_valid","first_schema_rate"),
                      ("elapsed_s","mean_elapsed_s"),("total_tokens_est","mean_tokens_est")):
        if col in frame:
            use = frame[col].notna()
            out[name] = ratio((frame.loc[use,col]*w[use]).sum(),w[use].sum())
            out[name+"_n"] = int(use.sum())
    if "quote_total" in frame:
        out["quote_match_rate"] = ratio((frame.quote_matched*w).sum(),(frame.quote_total*w).sum())
        out["quotes_checked"] = frame.quote_total.sum()
    if "first_quote_total" in frame:
        out["first_quote_match_rate"] = ratio((frame.first_quote_matched*w).sum(),(frame.first_quote_total*w).sum())
    if "gold" not in frame or not ok.any():
        return out
    f = frame.loc[ok]
    w = w[ok]
    y, pred = f.gold, f.warning
    if not (pred.isin([0,1]).all() and y.isin([0,1]).all()):
        raise ValueError("Invalid binary label")
    tp, fp, fn, tn = (w[y.eq(a)&pred.eq(b)].sum() for a,b in ((1,1),(0,1),(1,0),(0,0)))
    def zero_div(x,y):
        return x/y if y else 0.
    f1 = zero_div(2*tp,2*tp+fp+fn)
    out.update(accuracy=(tp+tn)/w.sum(),precision=zero_div(tp,tp+fp),recall=zero_div(tp,tp+fn),
               f1=f1,macro_f1=(f1+zero_div(2*tn,2*tn+fp+fn))/2)
    for d in DIMS:
        if f[d].isna().all():
            continue
        x, y = f[d], f["gold_"+d]
        out[d+"_mae"] = np.average(abs(x-y),weights=w)
        a, b = midranks(x,w), midranks(y,w)
        a, b = a-np.average(a,weights=w), b-np.average(b,weights=w)
        out[d+"_spearman"] = ratio((w*a*b).sum(),np.sqrt((w*a*a).sum()*(w*b*b).sum()))
    return out


def evaluate(ds, exp, limit, offline, workers=1):
    tag = ds if limit is None else f"{ds}-n{limit}"
    if ds in "BC" and not (OUT/"development_freeze.json").exists():
        raise ValueError("B/C 评测前须冻结规则")
    groups = (*BASELINES,*EXPS) if exp=="all" else BASELINES if exp=="baselines" else [exp]
    gold = None
    if ds in "AB":
        gold = pd.read_csv(V2/f"annotations/{ds}_annotations_v1.1.csv",usecols=["report_id","阳性",*DIMS])
        gold["gold"] = gold.pop("阳性").map({"是":1,"否":0})
        gold = gold.rename(columns={d:"gold_"+d for d in DIMS})
    if ds=="B":
        design = pd.read_csv(SAMPLES/"B_reservation.csv",usecols=["blind_id","design_weight"]).rename(columns={"blind_id":"report_id"})
    records = []
    complete = True
    for group in groups:
        if group in BASELINES:
            df = pd.read_csv(OUT/VERSION/f"baselines/{ds}.csv")
            df = df[df.group.eq(group)].sort_values("report_id").iloc[:limit].copy()
        else:
            if offline:
                complete = run(ds,group,limit=limit,workers=workers,offline=True) and complete
            filename = "offline_results.csv" if offline else "results.csv"
            df = pd.read_csv(OUT/VERSION/"scores"/tag/group/filename)
            complete = df.status.eq("ok").all() and complete
        if gold is not None:
            df = df.merge(gold,how="left",validate="one_to_one",on="report_id")
            if df.gold.isna().any():
                raise ValueError("Missing gold label")
        df["unit"] = 1.
        if ds=="B":
            df = df.merge(design,how="left",validate="one_to_one",on="report_id")
            if not (np.isfinite(df.design_weight)&df.design_weight.gt(0)).all():
                raise ValueError("Invalid design weights")
        for weight in (["unit","design_weight"] if ds=="B" else ["unit"]):
            records.append(dict(group=group,weight=weight,**metrics(df,weight)))
    table = pd.DataFrame(records)
    folder = OUT/VERSION/"evaluation"/tag/exp
    with atomic_file(folder/"metrics.csv","utf-8-sig") as f:
        table.to_csv(f,index=False)
    if "f1" in table:
        ax = table.pivot(index="group",columns="weight",values="f1").plot.barh(xlim=(0,1),xlabel="F1",ylabel="")
        ax.figure.tight_layout()
        ax.figure.savefig(folder/"f1.png",dpi=180)
        plt.close(ax.figure)
    print(folder)
    return complete


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset",choices=list("ABC"),required=True)
    parser.add_argument("--exp",choices=["all","baselines",*EXPS],default="all")
    parser.add_argument("--limit",type=int)
    parser.add_argument("--workers",type=int,default=1)
    parser.add_argument("--offline",action="store_true")
    a=parser.parse_args()
    if a.workers<1 or (a.limit is not None and a.limit<1):
        parser.error("workers and limit must be positive")
    raise SystemExit(0 if evaluate(a.dataset,a.exp,a.limit,a.offline,a.workers) else 2)
