"""生成建模用宽表：研报观点字段 + 截断文本 + 未来收益。

输出 data/processed/modeling_table.csv（UTF-8 BOM），每份研报一行，供 LLM 打分与实证直接使用。
文本截断策略：保留标题与正文前 TEXT_CHARS 字符，再补风险提示章节（若正文未覆盖）。
"""
from __future__ import annotations

import pandas as pd

from config import PROCESSED_DIR

TEXT_CHARS = 8000

KEEP = ["report_id", "stock_code", "stock_name", "institution", "analyst",
        "publish_date", "rating", "rating_value", "target_price_high",
        "eps_fy1", "pe_fy1", "industry_subname"]


def main() -> None:
    panel = pd.read_csv(PROCESSED_DIR / "analysis_panel.csv",
                        dtype={"stock_code": str}, parse_dates=["publish_date"])
    texts = pd.read_csv(PROCESSED_DIR / "report_texts.csv")
    texts["text_trim"] = texts["text"].fillna("").str.slice(0, TEXT_CHARS)
    df = panel[KEEP + [f"alpha_{h}" for h in (5, 20, 60)]].merge(
        texts[["report_id", "n_pages", "n_chars", "text_trim", "risk_section"]],
        on="report_id", how="left")
    df["has_text"] = df["n_chars"].fillna(0) > 0
    out = PROCESSED_DIR / "modeling_table.csv"
    df.to_csv(out, index=False, encoding="utf-8-sig")
    print(f"已保存 {out}：{len(df)} 行，有文本 {int(df['has_text'].sum())} 行，"
          f"有 20 日 Alpha {int(df['alpha_20'].notna().sum())} 行")


if __name__ == "__main__":
    main()
