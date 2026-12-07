"""Paired A development review using locked text labels and A-only unblinding."""
import pandas as pd
from scoring_data_v2 import PROJECT_DIR, OUT, V2
from stage3_io import atomic_file


def main():
    cols=["blind_id","report_id","pair_id","arm","stock_name","publish_date","institution","alpha_20","surprise_pct"]
    mapping=pd.read_csv(PROJECT_DIR/"data/restricted/A_mapping.csv",usecols=cols)
    labels=pd.read_csv(V2/"annotations/A_annotations_v1.1.csv").rename(columns={"report_id":"blind_id"})
    df=mapping.merge(labels,on="blind_id",validate="one_to_one")
    if len(df)!=30 or not (df.groupby(["pair_id","arm"]).size().unstack(fill_value=0)==1).all().all():
        raise ValueError("A 配对不完整")
    df["positive"] = df["阳性"].map({"是":1,"否":0})
    stats=df.groupby("arm").agg(n=("HCS","size"), positives=("positive","sum"),
                                 positive_rate=("positive","mean"),mean_HCS=("HCS","mean"))
    folder=OUT/"A_review"
    def save(frame,name):
        with atomic_file(folder/name,"utf-8-sig") as f:
            frame.to_csv(f,index=False)
    evidence="证据（维度｜段号｜逐字引文｜理由，可多行）"
    cols += ["positive","HCS","D1","D2","D3","D4","D5",evidence]
    save(df[cols],"all_cases.csv")
    save(stats.reset_index(),"arm_summary.csv")
    # Deterministic examples include both warnings and missed/false alerts.
    examples=df.sort_values(["HCS","blind_id"],ascending=[False,True]).groupby(["arm","positive"]).head(1)
    save(examples[cols],"examples.csv")
    print(stats.to_string())
    print(examples[["blind_id","arm","stock_name","positive","HCS"]].to_string(index=False))


if __name__=="__main__":
    main()
