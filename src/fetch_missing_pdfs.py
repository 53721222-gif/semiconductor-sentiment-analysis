"""耐心补下缺失 PDF：遇到站点限流（HTTP 567/429）时长时间退避，适合后台慢跑。

与 download_pdfs.py 的区别：并发更低（默认 2），请求间隔更长（默认 2s），
命中限流后等待 --cooldown 秒再试，最多 --max-block 次；适合"只差几百份"的收尾。

用法：
  python src/fetch_missing_pdfs.py --workers 2 --sleep 2 --cooldown 90
"""
from __future__ import annotations

import argparse
import random
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import pandas as pd
import requests

from config import PDF_DIR, PDF_URL_TEMPLATE, RAW_DIR, USER_AGENT

HEADERS = {"User-Agent": USER_AGENT, "Referer": "https://data.eastmoney.com/report/"}


def fetch_one(rid: str, outdir: Path, cooldown: int, max_block: int) -> tuple[str, str]:
    out = outdir / f"{rid}.pdf"
    if out.exists() and out.stat().st_size > 8000:
        return rid, "skip"
    url = PDF_URL_TEMPLATE.format(info_code=rid)
    for attempt in range(max_block):
        try:
            with requests.Session() as sess:
                sess.headers.update(HEADERS)
                resp = sess.get(url, stream=True, timeout=(10, 60))
                if resp.status_code in (429, 567):
                    time.sleep(cooldown + random.random() * 20)
                    continue
                if resp.status_code != 200:
                    return rid, f"http_{resp.status_code}"
                tmp = out.with_suffix(".part")
                total = 0
                with tmp.open("wb") as fh:
                    for chunk in resp.iter_content(65536):
                        if not chunk:
                            continue
                        if total == 0 and not chunk.startswith(b"%PDF"):
                            tmp.unlink(missing_ok=True)
                            return rid, "not_pdf"
                        fh.write(chunk)
                        total += len(chunk)
                if total < 8000:
                    tmp.unlink(missing_ok=True)
                    return rid, "too_small"
                tmp.replace(out)
                return rid, "ok"
        except requests.RequestException:
            time.sleep(5 + random.random() * 10)
    return rid, "blocked"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--sleep", type=float, default=2.0)
    ap.add_argument("--cooldown", type=int, default=90)
    ap.add_argument("--max-block", type=int, default=8)
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()

    meta = pd.read_csv(RAW_DIR / "reports_metadata.csv", dtype={"stock_code": str})
    have = {p.stem for p in PDF_DIR.glob("*.pdf")}
    missing = [r for r in meta["report_id"].tolist() if r not in have]
    if args.limit:
        missing = missing[: args.limit]
    print(f"缺失 {len(missing)} 份，开始补下（workers={args.workers}, sleep={args.sleep}s）",
          flush=True)
    if not missing:
        return

    ok = failed = 0
    results: list[tuple[str, str]] = []
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = {pool.submit(fetch_one, rid, PDF_DIR, args.cooldown, args.max_block): rid
                   for rid in missing}
        for i, fut in enumerate(as_completed(futures), 1):
            rid, status = fut.result()
            results.append((rid, status))
            ok += status in ("ok", "skip")
            failed += status not in ("ok", "skip")
            if i % 50 == 0:
                pd.DataFrame(results, columns=["report_id", "status"]).to_csv(
                    RAW_DIR / "pdfs_backfill_manifest.csv", index=False, encoding="utf-8-sig")
                print(f"  {i}/{len(missing)} 成功 {ok} 失败 {failed}", flush=True)
            time.sleep(args.sleep)
    pd.DataFrame(results, columns=["report_id", "status"]).to_csv(
        RAW_DIR / "pdfs_backfill_manifest.csv", index=False, encoding="utf-8-sig")
    print(f"完成：成功 {ok}，失败 {failed}", flush=True)


if __name__ == "__main__":
    main()
