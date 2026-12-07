"""生成数据质量报告：docs/data_quality_report.md + data/processed/data_metrics.json。

覆盖：研报元数据、PDF 下载、文本解析、行情、分析面板五部分，
用于报告"数据与样本"章节和组内交接。
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import numpy as np
import pandas as pd

from config import DATA_DIR, DOCS_DIR, PDF_DIR, PROCESSED_DIR, RAW_DIR

CJK = re.compile(r"[\u4e00-\u9fff]")


def fmt_pct(x: float) -> str:
    return f"{x * 100:.1f}%"


def describe(s: pd.Series) -> dict:
    s = s.dropna()
    return {"count": int(s.size), "mean": round(float(s.mean()), 4),
            "p25": round(float(s.quantile(.25)), 4),
            "median": round(float(s.median()), 4),
            "p75": round(float(s.quantile(.75)), 4),
            "min": round(float(s.min()), 4), "max": round(float(s.max()), 4)}


def main() -> None:
    metrics: dict = {}
    reports = pd.read_csv(RAW_DIR / "reports_metadata.csv", dtype={"stock_code": str})
    reports["publish_date"] = pd.to_datetime(reports["publish_date"])
    reports["year"] = reports["publish_date"].dt.year

    # ---------- 1. 研报元数据 ----------
    metrics["reports"] = {
        "n": int(len(reports)),
        "n_stocks": int(reports["stock_code"].nunique()),
        "n_institutions": int(reports["institution"].nunique()),
        "date_min": str(reports["publish_date"].min().date()),
        "date_max": str(reports["publish_date"].max().date()),
        "by_year": reports.groupby("year").size().to_dict(),
        "rating_dist": reports["rating"].fillna("缺失").value_counts().to_dict(),
        "target_price_coverage": round(float(reports["target_price_high"].notna().mean()), 4),
        "eps_fy1_coverage": round(float(reports["eps_fy1"].notna().mean()), 4),
        "pe_fy1_coverage": round(float(reports["pe_fy1"].notna().mean()), 4),
        "pages": describe(reports["pages"]),
        "pdf_size_kb": describe(reports["pdf_size_kb"]),
        "top_institutions": reports["institution"].value_counts().head(10).to_dict(),
        "reports_per_stock": describe(reports.groupby("stock_code").size()),
    }

    # ---------- 2. PDF 下载 ----------
    pdfs = sorted(Path(PDF_DIR).glob("*.pdf"))
    have = {p.stem for p in pdfs}
    total_mb = sum(p.stat().st_size for p in pdfs) / 1024 / 1024
    missing = reports[~reports["report_id"].isin(have)]
    metrics["pdfs"] = {
        "n_downloaded": len(pdfs),
        "coverage": round(len(have) / len(reports), 4),
        "total_mb": round(total_mb, 1),
        "avg_kb": round(total_mb * 1024 / max(len(pdfs), 1), 1),
        "n_missing": int(len(missing)),
        "missing_by_year": missing.groupby("year").size().to_dict(),
        "missing_by_institution": missing["institution"].value_counts().head(8).to_dict(),
    }

    # ---------- 3. 文本解析 ----------
    texts = pd.read_csv(PROCESSED_DIR / "report_texts.csv")
    texts["cjk_ratio"] = texts["text"].fillna("").str.count(CJK) / texts["n_chars"].clip(lower=1)
    matched = texts["report_id"].isin(reports["report_id"])
    metrics["texts"] = {
        "n": int(len(texts)),
        "duplicate_ids": int(texts["report_id"].duplicated().sum()),
        "empty_text": int((texts["n_chars"] == 0).sum()),
        "n_chars": describe(texts["n_chars"]),
        "risk_found": int((texts["risk_chars"] > 0).sum()),
        "risk_coverage": round(float((texts["risk_chars"] > 0).mean()), 4),
        "risk_chars": describe(texts["risk_chars"]),
        "low_cjk_ratio_lt_0.2": int((texts["cjk_ratio"] < 0.2).sum()),
        "matched_to_metadata": int(matched.sum()),
    }

    # ---------- 4. 行情 ----------
    px = pd.read_csv(PROCESSED_DIR / "stock_prices.csv", dtype={"stock_code": str},
                     parse_dates=["trade_date"])
    idx = pd.read_csv(PROCESSED_DIR / "industry_index.csv", dtype={"index_code": str},
                      parse_dates=["trade_date"])
    cal = idx[idx.index_code == "931865"]["trade_date"]
    per_stock = px.groupby("stock_code")["trade_date"].agg(["min", "max", "count"])
    metrics["prices"] = {
        "n_stocks": int(px["stock_code"].nunique()),
        "n_rows": int(len(px)),
        "date_min": str(px["trade_date"].min().date()),
        "date_max": str(px["trade_date"].max().date()),
        "median_days_per_stock": int(per_stock["count"].median()),
        "min_days_per_stock": int(per_stock["count"].min()),
        "index_codes": idx["index_code"].value_counts().to_dict(),
        "index_rows": int(len(idx)),
    }
    pivot = px.pivot_table(index="trade_date", columns="stock_code", values="close")
    pivot = pivot.reindex(pd.DatetimeIndex(cal))
    suspension = (pivot.isna() & pivot.notna().cummax() & pivot.notna()[::-1].cummax()[::-1])
    metrics["prices"]["suspension_rate"] = round(float(suspension.sum().sum() /
                                                      max(int(pivot.notna().sum().sum() +
                                                              suspension.sum().sum()), 1)), 4)

    # ---------- 5. 分析面板 ----------
    panel = pd.read_csv(PROCESSED_DIR / "analysis_panel.csv", dtype={"stock_code": str},
                        parse_dates=["publish_date", "t0_date"])
    panel["year"] = panel["publish_date"].dt.year
    rows = []
    for h in [5, 20, 60]:
        rows.append({"horizon": h,
                     "n": int(panel[f"alpha_{h}"].notna().sum()),
                     "alpha_mean": round(float(panel[f"alpha_{h}"].mean()), 4),
                     "alpha_sd": round(float(panel[f"alpha_{h}"].std()), 4),
                     "alpha_t": round(float(panel[f"alpha_{h}"].mean() /
                                            (panel[f"alpha_{h}"].std() /
                                             np.sqrt(panel[f"alpha_{h}"].notna().sum()))), 2)})
    by_rating = (panel.dropna(subset=["alpha_20"])
                 .groupby("rating")["alpha_20"]
                 .agg(["count", "mean", "std"]).round(4).reset_index())
    metrics["panel"] = {
        "n": int(len(panel)),
        "n_with_t0": int(panel["t0_date"].notna().sum()),
        "by_year": panel.groupby("year").size().to_dict(),
        "horizons": rows,
        "alpha20_by_rating": by_rating.to_dict(orient="records"),
        "t0_delay": panel["t0_delay"].value_counts().sort_index().to_dict(),
    }

    (PROCESSED_DIR / "data_metrics.json").write_text(
        json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8")

    # ---------- Markdown ----------
    r, p, t, q, pl = metrics["reports"], metrics["pdfs"], metrics["texts"], metrics["prices"], metrics["panel"]
    md = [
        "# 数据质量报告",
        "",
        "> 由 `src/make_data_report.py` 自动生成；数据口径见 `docs/DATA_DICTIONARY.md`。",
        "",
        "## 1. 研报元数据",
        f"- 研报 {r['n']} 份，覆盖 {r['n_stocks']} 只股票、{r['n_institutions']} 家机构，"
        f"区间 {r['date_min']} ~ {r['date_max']}。",
        f"- 分年：{r['by_year']}",
        f"- 评级分布：{r['rating_dist']}",
        f"- 目标价覆盖率 {fmt_pct(r['target_price_coverage'])}；EPS(FY1) {fmt_pct(r['eps_fy1_coverage'])}；"
        f"PE(FY1) {fmt_pct(r['pe_fy1_coverage'])}。",
        f"- 页数中位数 {r['pages']['median']:.0f} 页；PDF 大小中位数 {r['pdf_size_kb']['median']:.0f} KB。",
        f"- 机构 Top10：{r['top_institutions']}",
        "",
        "## 2. PDF 全文",
        f"- 已下载 {p['n_downloaded']} 份（覆盖率 {fmt_pct(p['coverage'])}），共 {p['total_mb']} MB，"
        f"平均 {p['avg_kb']} KB。",
        f"- 未下载 {p['n_missing']} 份，分年 {p['missing_by_year']}；缺失集中在 {p['missing_by_institution']}。",
        "",
        "## 3. 文本解析",
        f"- 解析 {t['n']} 份，空文本 {t['empty_text']} 份，重复 ID {t['duplicate_ids']} 份。",
        f"- 正文字数：中位数 {t['n_chars']['median']:.0f}，P25 {t['n_chars']['p25']:.0f}，"
        f"P75 {t['n_chars']['p75']:.0f}，最大 {t['n_chars']['max']:.0f}。",
        f"- 风险提示章节定位成功 {t['risk_found']} 份（{fmt_pct(t['risk_coverage'])}），"
        f"中位数 {t['risk_chars']['median']:.0f} 字。",
        f"- 中文字符占比 <20% 的疑似乱码/扫描件 {t['low_cjk_ratio_lt_0.2']} 份。",
        "",
        "## 4. 行情数据",
        f"- 个股日线 {q['n_rows']} 行，{q['n_stocks']} 只，{q['date_min']} ~ {q['date_max']}，"
        f"前复权；每只中位数 {q['median_days_per_stock']} 个交易日。",
        f"- 基准指数：{q['index_codes']}。",
        f"- 停牌（有行情前后但当日缺行情）占比约 {fmt_pct(q['suspension_rate'])}。",
        "",
        "## 5. 分析面板",
        f"- {pl['n']} 份研报，其中 {pl['n_with_t0']} 份可匹配到事件日 t0；分年 {pl['by_year']}。",
        "- 行业调整 Alpha（个股收益 − 中证半导体 931865）：",
        "",
        "| Horizon | N | Mean | SD | t |",
        "| --- | --- | --- | --- | --- |",
    ]
    for row in pl["horizons"]:
        md.append(f"| {row['horizon']} 日 | {row['n']} | {row['alpha_mean']} | "
                  f"{row['alpha_sd']} | {row['alpha_t']} |")
    md += ["", "### 按评级分组的 20 日 Alpha", "",
           "| 评级 | N | Mean | SD |", "| --- | --- | --- | --- |"]
    for row in pl["alpha20_by_rating"]:
        md.append(f"| {row['rating']} | {row['count']} | {row['mean']} | {row['std']} |")
    md += ["", "## 6. 已知局限",
           "- 目标价字段缺失率高，不能作为主要因变量；建议以评级、EPS/PE 预测和文本信号为主。",
           "- 风险提示章节定位失败的报告（多为 3~5 页的业绩点评）可直接用全文做输入。",
           "- 北交所 920179、920139 无行情，面板中无 t0，分析时剔除即可。",
           "- 研报发布时点未披露具体时刻，事件日统一取发布日之后的首个交易日，属保守处理。",
           ""]
    out = DOCS_DIR / "data_quality_report.md"
    out.write_text("\n".join(md), encoding="utf-8")
    print(f"已保存 {out} 与 {PROCESSED_DIR / 'data_metrics.json'}")
    print(json.dumps({k: metrics[k] for k in ["pdfs", "texts"]}, ensure_ascii=False, indent=2)[:1200])


if __name__ == "__main__":
    main()
