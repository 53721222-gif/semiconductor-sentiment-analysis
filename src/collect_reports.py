"""采集东方财富研报中心的半导体行业研报元数据（不下载正文）。

输出：
  data/raw/reports_metadata.csv            个股研报（qType=0，半导体行业 1036）
  data/raw/industry_reports_metadata.csv   行业研报（qType=1，半导体行业 1036）

用法：
  python src/collect_reports.py            # 采集两类研报
  python src/collect_reports.py --stock    # 只采个股研报
"""
from __future__ import annotations

import argparse
import math
import time
from datetime import datetime

import pandas as pd

from config import (BEGIN_DATE, END_DATE, INDUSTRY_CODE, INDUSTRY_NAME,
                    PAGE_SIZE, QTYPE_INDUSTRY, QTYPE_STOCK, RAW_DIR,
                    REPORT_API, REPORT_REFERER)
from http_utils import get_json

# 保留字段（按业务含义命名，便于后续直接使用）
COLUMN_MAP = {
    "infoCode": "report_id",
    "title": "title",
    "stockCode": "stock_code",
    "stockName": "stock_name",
    "orgCode": "org_code",
    "orgName": "org_full_name",
    "orgSName": "institution",
    "publishDate": "publish_date",
    "researcher": "analyst",
    "emRatingName": "rating",
    "emRatingValue": "rating_value",
    "sRatingName": "rating_raw",
    "ratingChange": "rating_change",
    "lastEmRatingName": "last_rating",
    "indvAimPriceT": "target_price_high",
    "indvAimPriceL": "target_price_low",
    "predictThisYearEps": "eps_fy0",
    "predictThisYearPe": "pe_fy0",
    "predictNextYearEps": "eps_fy1",
    "predictNextYearPe": "pe_fy1",
    "predictNextTwoYearEps": "eps_fy2",
    "predictNextTwoYearPe": "pe_fy2",
    "industryName": "industry_name",
    "indvInduCode": "industry_code",
    "indvInduName": "industry_subname",
    "reportType": "report_type",
    "attachPages": "pages",
    "attachSize": "pdf_size_kb",
    "newListingDate": "listing_date",
    "market": "market",
    "orgType": "org_type",
}


def fetch_page(qtype: int, page_no: int) -> dict:
    params = {
        "industryCode": INDUSTRY_CODE,
        "pageSize": PAGE_SIZE,
        "industry": "*",
        "rating": "",
        "ratingChange": "",
        "beginTime": BEGIN_DATE,
        "endTime": END_DATE,
        "pageNo": page_no,
        "fields": "",
        "qType": qtype,
        "orgCode": "",
        "code": "*",
        "rcode": "",
        "p": 1,
        "pageNum": page_no,
        "pageNumber": page_no,
    }
    return get_json(REPORT_API, params=params, referer=REPORT_REFERER)


def collect(qtype: int) -> pd.DataFrame:
    first = fetch_page(qtype, 1)
    hits = int(first["hits"])
    pages = math.ceil(hits / PAGE_SIZE)
    label = "个股研报" if qtype == QTYPE_STOCK else "行业研报"
    print(f"[{label}] 命中 {hits} 条，共 {pages} 页")

    rows: list[dict] = list(first.get("data") or [])
    for page_no in range(2, pages + 1):
        payload = fetch_page(qtype, page_no)
        rows.extend(payload.get("data") or [])
        if page_no % 5 == 0 or page_no == pages:
            print(f"  [{label}] 已取 {page_no}/{pages} 页，累计 {len(rows)} 条")

    df = pd.DataFrame(rows)
    df = df.rename(columns={k: v for k, v in COLUMN_MAP.items() if k in df.columns})
    keep = [v for v in COLUMN_MAP.values() if v in df.columns]
    df = df[keep].copy()

    df["publish_date"] = pd.to_datetime(df["publish_date"], errors="coerce").dt.normalize()
    for col in ("eps_fy0", "eps_fy1", "eps_fy2", "pe_fy0", "pe_fy1", "pe_fy2",
                "target_price_high", "target_price_low", "rating_change"):
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")
    for col in ("pages", "pdf_size_kb"):
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce").astype("Int64")

    if "report_id" in df.columns:
        df = df.drop_duplicates("report_id").sort_values("publish_date").reset_index(drop=True)
    return df


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--stock", action="store_true", help="只采个股研报")
    parser.add_argument("--industry", action="store_true", help="只采行业研报")
    args = parser.parse_args()

    t0 = time.time()
    run_all = not (args.stock or args.industry)

    if run_all or args.industry:
        ind = collect(QTYPE_INDUSTRY)
        out = RAW_DIR / "industry_reports_metadata.csv"
        ind.to_csv(out, index=False, encoding="utf-8-sig")
        print(f"行业研报已保存：{out}，{len(ind)} 条")

    if run_all or args.stock:
        stk = collect(QTYPE_STOCK)
        out = RAW_DIR / "reports_metadata.csv"
        stk.to_csv(out, index=False, encoding="utf-8-sig")
        print(f"个股研报已保存：{out}，{len(stk)} 条")
        print(f"  覆盖股票 {stk['stock_code'].nunique()} 只，"
              f"机构 {stk['institution'].nunique()} 家，"
              f"时间 {stk['publish_date'].min().date()} ~ {stk['publish_date'].max().date()}")
        print(f"  评级缺失 {(stk['rating'].isna() | (stk['rating'] == '')).sum()} 条，"
              f"目标价缺失 {(stk['target_price_high'].isna()).sum()} 条")

    print(f"完成，用时 {time.time()-t0:.1f}s，采集时间 {datetime.now():%Y-%m-%d %H:%M:%S}")


if __name__ == "__main__":
    main()
