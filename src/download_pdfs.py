"""批量下载研报 PDF 正文。

东方财富研报详情页的 PDF 直链规则：
    https://pdf.dfcfw.com/pdf/H3_{infoCode}_1.pdf

脚本特性：
  * 断点续传：已存在且大小合理的文件跳过；
  * 校验文件头是否为 %PDF，避免把错误页保存成 PDF；
  * 记录 manifest（成功/失败、字节数），便于核查数据可得性；
  * 可控并发与限速。

用法：
  python src/download_pdfs.py --meta data/raw/reports_metadata.csv
  python src/download_pdfs.py --meta data/raw/reports_metadata.csv --limit 800
  python src/download_pdfs.py --meta data/raw/industry_reports_metadata.csv \
      --outdir data/raw/pdfs_industry --limit 200
"""
from __future__ import annotations

import argparse
import random
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import pandas as pd

from config import PDF_DIR, PDF_URL_TEMPLATE, RAW_DIR, REPORT_REFERER
from http_utils import download_file

_lock = threading.Lock()


def fetch_one(report_id: str, outdir: Path, referer: str) -> dict:
    dest = outdir / f"{report_id}.pdf"
    ok = download_file(PDF_URL_TEMPLATE.format(info_code=report_id), dest,
                       referer=referer, min_bytes=8_000)
    time.sleep(0.15 + random.random() * 0.2)  # 轻微限速，避免触发站点风控
    size = dest.stat().st_size if dest.exists() else 0
    return {"report_id": report_id, "status": "ok" if ok else "failed", "bytes": size}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--meta", default=str(RAW_DIR / "reports_metadata.csv"))
    parser.add_argument("--outdir", default=str(PDF_DIR))
    parser.add_argument("--limit", type=int, default=0, help="0 表示全部")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--manifest", default=None)
    args = parser.parse_args()

    outdir = Path(args.outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    meta = pd.read_csv(args.meta)
    if args.limit:
        meta = meta.head(args.limit)

    todo = [rid for rid in meta["report_id"].tolist()
            if not (outdir / f"{rid}.pdf").exists()]
    print(f"待下载 {len(todo)} / {len(meta)} 份，输出目录 {outdir}")

    manifest_path = Path(args.manifest) if args.manifest else outdir.parent / f"{outdir.name}_manifest.csv"
    results: list[dict] = []
    done = 0
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = {pool.submit(fetch_one, rid, outdir, REPORT_REFERER): rid for rid in todo}
        for fut in as_completed(futures):
            try:
                res = fut.result()
            except Exception as exc:  # noqa: BLE001
                res = {"report_id": futures[fut], "status": "failed", "bytes": 0,
                       "error": repr(exc)}
            results.append(res)
            done += 1
            if done % 100 == 0:
                ok = sum(r["status"] == "ok" for r in results)
                print(f"  进度 {done}/{len(todo)}，成功 {ok}", flush=True)
                # 增量写 manifest，进程中断也不丢进度
                pd.DataFrame(results).sort_values("report_id").to_csv(
                    manifest_path, index=False, encoding="utf-8-sig")

    if results:
        pd.DataFrame(results).sort_values("report_id").to_csv(
            manifest_path, index=False, encoding="utf-8-sig")
    ok = sum(r["status"] == "ok" for r in results)
    total_mb = sum(r["bytes"] for r in results) / 1e6
    print(f"完成：成功 {ok}/{len(results)}，共 {total_mb:.0f} MB，manifest={manifest_path}")


if __name__ == "__main__":
    main()
