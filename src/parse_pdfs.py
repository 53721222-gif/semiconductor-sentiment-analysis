"""解析研报 PDF：抽取全文与"风险提示"章节，输出结构化文本表。

输入：data/raw/pdfs/{report_id}.pdf
输出：data/processed/report_texts.csv
      report_id, n_pages, n_chars, risk_chars, text, risk_section

说明：
  * 使用 PyMuPDF 逐页抽取文本层；若某页无文本层（扫描件），该页为空。
  * 风险章节定位：在全文后 40% 范围内寻找"风险提示/风险因素/投资风险"等标题，
    取到文末（或下一个一级标题）为止，最长 1500 字。
  * 失败或空文本的记录保留，n_chars=0，便于统计可得性。

用法：
  python src/parse_pdfs.py                 # 解析全部已下载 PDF
  python src/parse_pdfs.py --limit 50      # 调试
"""
from __future__ import annotations

import argparse
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import pandas as pd

import pymupdf  # PyMuPDF

from config import PDF_DIR, PROCESSED_DIR, RAW_DIR

RISK_HEAD = re.compile(r"(风险提示|风险因素|投资风险|风险分析)")
RISK_END = re.compile(r"(免责声明|分析师声明|评级说明|投资评级说明|重要声明|法律声明|特别声明|"
                      r"请务必阅读|证券研究报告)")
RISK_MAX_CHARS = 1500


def clean_text(text: str) -> str:
    text = text.replace("\u3000", " ").replace("\xa0", " ")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def extract_risk(text: str) -> str:
    """定位风险提示章节：取最后一组连续出现的"风险提示"条目，截到免责声明之前。"""
    if not isinstance(text, str) or not text:
        return ""
    matches = list(RISK_HEAD.finditer(text))
    if not matches:
        return ""
    idx = len(matches) - 1
    # "风险提示1/2/3" 这类条目通常连续出现，回溯到这一组的开头
    while idx > 0 and matches[idx].start() - matches[idx - 1].end() < 200:
        idx -= 1
    start = matches[idx].start()
    stop = RISK_END.search(text, start + 10)
    end = min(stop.start() if stop else len(text), start + RISK_MAX_CHARS)
    return clean_text(text[start:end])


def parse_one(pdf_path: Path) -> dict:
    rec = {"report_id": pdf_path.stem, "n_pages": 0, "n_chars": 0,
           "risk_chars": 0, "text": "", "risk_section": ""}
    try:
        with pymupdf.open(pdf_path) as doc:
            rec["n_pages"] = doc.page_count
            pages = [page.get_text("text") for page in doc]
        text = clean_text("\n".join(pages))
    except Exception as exc:  # noqa: BLE001
        rec["error"] = repr(exc)
        return rec
    rec["text"] = text
    rec["n_chars"] = len(text)
    risk = extract_risk(text)
    rec["risk_section"] = risk
    rec["risk_chars"] = len(risk)
    return rec


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--outdir", default=str(PROCESSED_DIR))
    args = parser.parse_args()

    meta_path = RAW_DIR / "reports_metadata.csv"
    meta = pd.read_csv(meta_path, dtype={"stock_code": str})
    pdfs = {p.stem: p for p in PDF_DIR.glob("*.pdf")}
    ids = [rid for rid in meta["report_id"].tolist() if rid in pdfs]
    if args.limit:
        ids = ids[: args.limit]
    print(f"待解析 {len(ids)} 份（已下载 {len(pdfs)} 份）")

    results: list[dict] = []
    done = 0
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = {pool.submit(parse_one, pdfs[rid]): rid for rid in ids}
        for fut in as_completed(futures):
            results.append(fut.result())
            done += 1
            if done % 500 == 0:
                print(f"  解析 {done}/{len(ids)}", flush=True)

    df = pd.DataFrame(results)
    out = Path(args.outdir) / "report_texts.csv"
    df.to_csv(out, index=False, encoding="utf-8-sig")
    empty = int((df["n_chars"] == 0).sum())
    no_risk = int((df["risk_chars"] == 0).sum())
    print(f"已保存 {out}：{len(df)} 份，平均 {df['n_chars'].mean():.0f} 字，"
          f"空文本 {empty}，未定位风险章节 {no_risk}")


if __name__ == "__main__":
    main()
