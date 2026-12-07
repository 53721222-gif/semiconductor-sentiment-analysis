"""采集个股日度行情与行业/市场基准指数。

数据源：
  * 个股：BaoStock 前复权日线（adjustflag=2），字段含开高低收、成交量额、换手率
  * 行业基准：中证半导体产业指数 931865（中证指数官网，40 只成分股）
            申万半导体指数 801081（申万宏源研究官网，稳健性检验用）
  * 市场基准：沪深300 000300、上证指数 000001（BaoStock）

输出：
  data/processed/stock_prices.csv    长表：stock_code, stock_name, trade_date, ...
  data/processed/industry_index.csv  长表：index_code, index_name, trade_date, ...
  data/processed/stock_list.csv      股票清单（含上市日期、研报数、是否有行情）

说明：
  * 前复权价格用于计算收益率，避免除权除息造成的伪跳空。
  * 北交所代码（920xxx）BaoStock/腾讯均不支持，会在 stock_list 中标记 has_price=False。
  * 若 BaoStock 不可用，个股行情自动回退到腾讯行情（qfq，按 640 根 K 线分段请求）。

用法：
  python src/collect_prices.py
"""
from __future__ import annotations

import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd
import requests

from config import (BENCHMARKS, CSI_API, PRICE_BEGIN, PRICE_END, PROCESSED_DIR,
                    PROJECT_DIR, RAW_DIR, SW_API, TENCENT_KLINE_API, USER_AGENT)

try:
    import baostock as bs
except ImportError:  # 本地把 baostock 装在 vendor/ 下（见 README）
    sys.path.insert(0, str(PROJECT_DIR / "vendor"))
    import baostock as bs

PRICE_COLS = ["trade_date", "open", "close", "high", "low", "volume", "amount", "turnover"]
_session = requests.Session()
_session.headers.update({"User-Agent": USER_AGENT})
_BS_READY = False


def _bs_login() -> None:
    global _BS_READY
    if not _BS_READY:
        lg = bs.login()
        if lg.error_code != "0":
            raise RuntimeError(f"BaoStock 登录失败：{lg.error_msg}")
        _BS_READY = True


def _bs_prefix(stock_code: str) -> str | None:
    code = str(stock_code).zfill(6)
    if code.startswith(("6", "9")):
        return "sh"
    if code.startswith(("4", "8")) or code.startswith("92"):
        return None  # 北交所，BaoStock 不支持
    return "sz"


def fetch_baostock(stock_code: str) -> pd.DataFrame:
    prefix = _bs_prefix(stock_code)
    if prefix is None:
        return pd.DataFrame(columns=PRICE_COLS)
    _bs_login()
    rs = bs.query_history_k_data_plus(
        f"{prefix}.{stock_code}",
        "date,open,high,low,close,volume,amount,turn",
        start_date=f"{PRICE_BEGIN[:4]}-{PRICE_BEGIN[4:6]}-{PRICE_BEGIN[6:]}",
        end_date=f"{PRICE_END[:4]}-{PRICE_END[4:6]}-{PRICE_END[6:]}",
        frequency="d", adjustflag="2")
    rows = []
    while rs.next():
        rows.append(rs.get_row_data())
    if not rows:
        return pd.DataFrame(columns=PRICE_COLS)
    df = pd.DataFrame(rows, columns=["trade_date", "open", "high", "low", "close",
                                     "volume", "amount", "turnover"])
    for col in PRICE_COLS[1:]:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df = df.rename(columns={"turn": "turnover"})
    df["trade_date"] = pd.to_datetime(df["trade_date"], errors="coerce")
    df = df.dropna(subset=["trade_date", "close"]).reset_index(drop=True)
    df["pct_chg"] = df["close"].pct_change() * 100
    return df


def fetch_tencent(stock_code: str, market: str | None) -> pd.DataFrame:
    """腾讯前复权日线，按 640 根上限分段请求（BaoStock 不可用时的回退）。"""
    code = str(stock_code).zfill(6)
    sym = ("sh" if (market == "SHANGHAI" or code.startswith(("6", "9"))) else "sz") + code
    start = datetime.strptime(PRICE_BEGIN, "%Y%m%d")
    end = datetime.strptime(PRICE_END, "%Y%m%d")
    frames: list[pd.DataFrame] = []
    while start <= end:
        chunk_end = min(start + timedelta(days=600), end)
        param = (f"{sym},day,{start:%Y-%m-%d},{chunk_end:%Y-%m-%d},640,qfq")
        resp = _session.get(TENCENT_KLINE_API, params={"param": param}, timeout=30)
        data = (resp.json().get("data") or {}).get(sym) or {}
        rows = data.get("qfqday") or data.get("day") or []
        if rows:
            df = pd.DataFrame([r[:6] for r in rows],
                              columns=["trade_date", "open", "close", "high", "low", "volume"])
            frames.append(df)
        start = chunk_end + timedelta(days=1)
    if not frames:
        return pd.DataFrame(columns=PRICE_COLS)
    df = pd.concat(frames, ignore_index=True).drop_duplicates("trade_date")
    for col in ["open", "close", "high", "low", "volume"]:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df["trade_date"] = pd.to_datetime(df["trade_date"], errors="coerce")
    df = df.dropna(subset=["trade_date", "close"]).sort_values("trade_date").reset_index(drop=True)
    df["amount"] = pd.NA
    df["turnover"] = pd.NA
    df["pct_chg"] = df["close"].pct_change() * 100
    return df[PRICE_COLS + ["pct_chg"]]


def fetch_baostock_index(bs_code: str) -> pd.DataFrame:
    _bs_login()
    rs = bs.query_history_k_data_plus(
        bs_code, "date,open,high,low,close,volume,amount,pctChg",
        start_date=f"{PRICE_BEGIN[:4]}-{PRICE_BEGIN[4:6]}-{PRICE_BEGIN[6:]}",
        end_date=f"{PRICE_END[:4]}-{PRICE_END[4:6]}-{PRICE_END[6:]}",
        frequency="d", adjustflag="3")
    rows = []
    while rs.next():
        rows.append(rs.get_row_data())
    if not rows:
        return pd.DataFrame()
    df = pd.DataFrame(rows, columns=["trade_date", "open", "high", "low", "close",
                                     "volume", "amount", "pct_chg"])
    for col in ["open", "high", "low", "close", "volume", "amount", "pct_chg"]:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df["trade_date"] = pd.to_datetime(df["trade_date"], errors="coerce")
    return df.dropna(subset=["trade_date", "close"])


def fetch_csindex(index_code: str) -> pd.DataFrame:
    """中证指数官网日行情；首行可能是区间起始日（非交易日）的重复行，去重。"""
    resp = _session.get(CSI_API, params={
        "indexCode": index_code, "startDate": PRICE_BEGIN, "endDate": PRICE_END,
    }, timeout=30)
    resp.raise_for_status()
    rows = resp.json().get("data") or []
    if not rows:
        return pd.DataFrame()
    df = pd.DataFrame(rows)
    df["trade_date"] = pd.to_datetime(df["tradeDate"], format="%Y%m%d", errors="coerce")
    df = df.rename(columns={"tradingVol": "volume", "tradingValue": "amount",
                            "changePct": "pct_chg"})
    return (df.drop_duplicates("trade_date", keep="last")
              .sort_values("trade_date").reset_index(drop=True)
              [["trade_date", "open", "high", "low", "close", "volume", "amount", "pct_chg"]])


def fetch_sw(index_code: str) -> pd.DataFrame:
    """申万宏源研究指数日行情（官网证书链在部分环境不完整，关闭校验）。"""
    resp = _session.get(SW_API, params={
        "swindexcode": index_code, "period": "DAY",
        "startdate": f"{PRICE_BEGIN[:4]}-{PRICE_BEGIN[4:6]}-{PRICE_BEGIN[6:]}",
        "enddate": f"{PRICE_END[:4]}-{PRICE_END[4:6]}-{PRICE_END[6:]}",
    }, timeout=60, verify=False)
    resp.raise_for_status()
    rows = resp.json().get("data") or []
    if not rows:
        return pd.DataFrame()
    df = pd.DataFrame(rows).rename(columns={
        "bargaindate": "trade_date", "openindex": "open", "maxindex": "high",
        "minindex": "low", "closeindex": "close", "bargainsum": "amount",
        "markup": "pct_chg"})
    df["trade_date"] = pd.to_datetime(df["trade_date"], errors="coerce")
    df = df.sort_values("trade_date").drop_duplicates("trade_date").reset_index(drop=True)
    df["volume"] = pd.NA
    return df[["trade_date", "open", "high", "low", "close", "volume", "amount", "pct_chg"]]


def main() -> None:
    reports = pd.read_csv(RAW_DIR / "reports_metadata.csv")
    reports["stock_code"] = reports["stock_code"].astype(str).str.zfill(6)

    # 同一代码可能因更名出现多个 stock_name（如 603501 韦尔股份→豪威集团），
    # 以最近一期研报中的名称为准，按代码唯一。
    latest_name = (reports.sort_values("publish_date")
                   .groupby("stock_code")["stock_name"].last())
    stocks = (reports.groupby("stock_code")
              .agg(report_count=("report_id", "size"),
                   first_report=("publish_date", "min"),
                   last_report=("publish_date", "max"),
                   market=("market", "first"),
                   listing_date=("listing_date", "first"))
              .reset_index())
    stocks["stock_name"] = stocks["stock_code"].map(latest_name)
    stocks = stocks.sort_values("report_count", ascending=False)
    print(f"个股研报覆盖 {len(stocks)} 只股票")

    frames: list[pd.DataFrame] = []
    failed: list[str] = []
    t0 = time.time()
    for i, row in enumerate(stocks.itertuples(index=False), 1):
        df = pd.DataFrame(columns=PRICE_COLS)
        try:
            df = fetch_baostock(row.stock_code)
        except Exception as exc:  # noqa: BLE001
            print(f"  {row.stock_code} BaoStock 失败：{exc}")
        if df.empty:
            try:
                df = fetch_tencent(row.stock_code, row.market)
            except Exception as exc:  # noqa: BLE001
                print(f"  {row.stock_code} 腾讯回退失败：{exc}")
        if df.empty:
            failed.append(row.stock_code)
        else:
            df.insert(0, "stock_code", row.stock_code)
            df.insert(1, "stock_name", row.stock_name)
            frames.append(df)
        if i % 25 == 0:
            print(f"  行情 {i}/{len(stocks)}，失败 {len(failed)}，用时 {time.time() - t0:.0f}s")

    prices = pd.concat(frames, ignore_index=True)
    prices = (prices.drop_duplicates(["stock_code", "trade_date"])
              .sort_values(["stock_code", "trade_date"]).reset_index(drop=True))
    prices.to_csv(PROCESSED_DIR / "stock_prices.csv", index=False, encoding="utf-8-sig")
    print(f"个股行情已保存 {len(prices):,} 行，{prices['stock_code'].nunique()} 只股票")
    if failed:
        print(f"行情缺失（北交所/退市）：{failed}")

    # 交易日历以个股行情中出现的日期为准
    calendar = pd.DatetimeIndex(sorted(prices["trade_date"].unique()))

    bench_frames: list[pd.DataFrame] = []
    for code, info in BENCHMARKS.items():
        try:
            if info["source"] == "csindex":
                df = fetch_csindex(code)
            elif info["source"] == "sw":
                df = fetch_sw(code)
            else:
                df = fetch_baostock_index(info["bs_code"])
        except Exception as exc:  # noqa: BLE001
            print(f"  基准 {code} 获取失败：{exc}")
            continue
        if df.empty:
            print(f"  基准 {code} 无数据")
            continue
        df = df[df["trade_date"].isin(calendar)]
        df.insert(0, "index_code", code)
        df.insert(1, "index_name", info["name"])
        bench_frames.append(df)
    bench = pd.concat(bench_frames, ignore_index=True)
    bench.to_csv(PROCESSED_DIR / "industry_index.csv", index=False, encoding="utf-8-sig")
    print(f"基准指数已保存 {len(bench):,} 行：{list(BENCHMARKS)}")
    for code, g in bench.groupby("index_code"):
        print(f"  {code}: {len(g)} 行，{g.trade_date.min().date()} ~ {g.trade_date.max().date()}")

    stocks["has_price"] = ~stocks["stock_code"].isin(failed)
    stocks.to_csv(PROCESSED_DIR / "stock_list.csv", index=False, encoding="utf-8-sig")
    if _BS_READY:
        bs.logout()


if __name__ == "__main__":
    main()
