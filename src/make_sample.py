"""生成人工标注/预实验用的分层样本（固定随机种子，保证可复现）。

分层维度：发布年份 × 评级组（买入 / 增持 / 其他）。
默认抽取 120 份，输出 data/processed/sample_annotation.csv，附空白标注列，
可直接交给标注同学填写五维隐性保守打分。
"""
from __future__ import annotations

import pandas as pd

from config import PROCESSED_DIR

SEED = 42
N_TOTAL = 120
DIMS = ["D1_经营风险", "D2_盈利压力", "D3_增长不确定", "D4_估值谨慎", "D5_预期转弱"]


def main() -> None:
    df = pd.read_csv(PROCESSED_DIR / "modeling_table.csv", dtype={"stock_code": str})
    df = df[df["has_text"]].copy()
    df["year"] = df["publish_date"].str[:4]
    df["rating_grp"] = df["rating"].map({"买入": "买入", "增持": "增持"}).fillna("其他")
    strata = df.groupby(["year", "rating_grp"], dropna=False)
    parts = []
    for _, g in strata:
        n = max(1, round(N_TOTAL * len(g) / len(df)))
        parts.append(g.sample(n=min(n, len(g)), random_state=SEED))
    sample = pd.concat(parts).drop_duplicates("report_id").head(N_TOTAL)
    sample = sample.sort_values("publish_date").reset_index(drop=True)
    for d in DIMS:
        sample[d] = ""
    sample["HCS_manual"] = ""
    sample["标注人"] = ""
    sample["备注"] = ""
    out = PROCESSED_DIR / "sample_annotation.csv"
    sample.to_csv(out, index=False, encoding="utf-8-sig")
    print(f"已保存 {out}：{len(sample)} 份")
    print(sample.groupby(["year", "rating_grp"]).size().to_dict())


if __name__ == "__main__":
    main()
