"""Read-only audit of existing PDFs, raw extraction and downstream filtering.

Does not rewrite report_texts.csv or annotation materials. Results are resumable
by PDF SHA256 and audit version; page flags are triage signals, not proven loss.
Run: .venv/bin/python src/diagnose_text_integrity.py [--refresh]
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
from collections import Counter
from pathlib import Path
from zipfile import ZipFile

import pymupdf

from config import PDF_DIR, PROCESSED_DIR, RAW_DIR
from make_annotation_pilot import blind_blocks, mask
from parse_pdfs import clean_text
from prepare_llm_inputs import view_for

VERSION = 2
OUT = PROCESSED_DIR / "diagnostics"
CJK = re.compile(r"[\u4e00-\u9fff]")
LEGAL = re.compile(r"免责声明|法律声明|分析师声明|投资评级说明|投资评级的说明|评级标准")
LEGAL_BODY = re.compile(r"本报告仅供|本报告版权|本报告的版权|投资评级的说明|股票投资评级说明|"
                        r"本公司不对|本公司不会因接收人收到本报告|未经本公司事先书面")


def rows(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def atomic_json(path, value):
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def write_csv(path, data):
    if not data:
        return
    fields = list(dict.fromkeys(k for row in data for k in row))
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(data)


def history_audit(text):
    active = False
    dropped = []
    masked_chars = 0
    starts = []
    offset = 0
    for part in re.split(r"\n[ \t]*\n", text):
        pos = text.find(part, offset)
        offset = pos + len(part)
        clean = mask(part)
        masked_chars += len(clean)
        if "市场中相关报告评级比率分析" in clean or "历史推荐和目标定价" in clean:
            active = True
            starts.append(pos)
        if "投资评级的说明" in clean:
            active = False
        if active and clean:
            dropped.append({"offset": pos, "end": offset, "chars": len(clean),
                            "cjk": len(CJK.findall(clean)), "preview": clean[:160]})
    return {"history_dropped_blocks": len(dropped),
            "history_dropped_chars": sum(x["chars"] for x in dropped),
            "history_dropped_cjk": sum(x["cjk"] for x in dropped),
            "history_unclosed": active, "history_starts": starts,
            "masked_chars_before_history": masked_chars, "dropped": dropped}


def inspect_pdf(path, text):
    page_rows = []
    try:
        with pymupdf.open(path) as doc:
            pages = [page.get_text("text") for page in doc]
            for i, (page, t) in enumerate(zip(doc, pages), 1):
                cjk = len(CJK.findall(t))
                nonspace = len(re.sub(r"\s", "", t))
                page_rows.append(dict(page=i, chars=len(t), nonspace_chars=nonspace,
                                      cjk_chars=cjk, cjk_ratio=cjk / max(1, nonspace),
                                      low_cjk=cjk < 80, empty_text=not t.strip(),
                                      image_count=len(page.get_images()),
                                      legal_marker=bool(LEGAL.search(t)),
                                      legal_body_marker=bool(LEGAL_BODY.search(t))))
        raw = clean_text("\n".join(pages))
        counts = [p["cjk_chars"] for p in page_rows]
        middle = counts[1:-1]
        longest = run = 0
        for n in middle:
            run = run + 1 if n < 80 else 0
            longest = max(longest, run)
        total_cjk = sum(counts)
        nonspace = sum(p["nonspace_chars"] for p in page_rows)
        return dict(n_pages=len(pages), total_cjk=total_cjk,
                    cjk_ratio_nonspace=total_cjk / max(1, nonspace),
                    cjk_ratio_all=total_cjk / max(1, len(raw)),
                    effective_text_pages=sum(n >= 80 for n in counts),
                    effective_body_page_proxy=sum(p["cjk_chars"] >= 80 and not p["legal_body_marker"] for p in page_rows),
                    interior_low_pages=[i + 2 for i, n in enumerate(middle) if n < 80],
                    interior_empty_pages=[p["page"] for p in page_rows[1:-1] if p["empty_text"]],
                    max_interior_low_run=longest,
                    head_tail_middle_gap=bool(len(counts) >= 3 and counts[0] >= 80 and counts[-1] >= 80 and longest),
                    raw_chars=len(raw), raw_matches_stored=(raw == text) if text is not None else None,
                    page_rows=page_rows, error=None)
    except Exception as exc:
        return dict(error=type(exc).__name__, page_rows=[])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--refresh", action="store_true")
    args = parser.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    cache_dir = OUT / "pdf_cache"
    cache_dir.mkdir(exist_ok=True)
    text_rows = rows(PROCESSED_DIR / "report_texts.csv")
    texts = {r["report_id"]: r["text"] for r in text_rows}
    meta = rows(RAW_DIR / "reports_metadata.csv")
    metadata = {r["report_id"]: r for r in meta}
    with ZipFile(PROCESSED_DIR / "annotation_pilot.zip") as z:
        pilot = {Path(n).stem.split("_", 1)[1]: z.read(n).decode("utf-8")
                 for n in z.namelist() if n.endswith(".txt")}
    docs = []
    all_pages = []
    drops = []
    pdf_ids = set()
    for i, path in enumerate(sorted(PDF_DIR.glob("*.pdf")), 1):
        rid = path.stem
        pdf_ids.add(rid)
        sha = hashlib.sha256(path.read_bytes()).hexdigest()
        cache_path = cache_dir / (rid + ".json")
        cached = json.loads(cache_path.read_text()) if cache_path.exists() and not args.refresh else {}
        text_hash = hashlib.sha256(texts.get(rid, "").encode()).hexdigest()
        if cached.get("sha256") == sha and cached.get("version") == VERSION and cached.get("text_hash") == text_hash:
            result = cached["result"]
        else:
            result = inspect_pdf(path, texts.get(rid))
            atomic_json(cache_path, dict(sha256=sha, version=VERSION, text_hash=text_hash, result=result))
        result = dict(result)
        page_rows = result.pop("page_rows")
        for p in page_rows:
            all_pages.append(dict(report_id=rid, **p))
        rec = dict(report_id=rid, in_metadata=rid in metadata, in_texts=rid in texts,
                   in_pilot=rid in pilot, sha256=sha, **result)
        if rid in texts:
            h = history_audit(texts[rid])
            dropped = h.pop("dropped")
            for d in dropped:
                # Recover physical PDF page using the legacy join/clean offsets.
                with pymupdf.open(path) as doc:
                    prefixes = [len(clean_text("\n".join(p.get_text("text") for p in list(doc)[:j]))) for j in range(1, len(doc)+1)]
                d["approx_pdf_page"] = next((j+1 for j, n in enumerate(prefixes) if n >= d["offset"]), len(prefixes))
                drops.append(dict(report_id=rid, in_pilot=rid in pilot, **d))
            rec.update(h)
            blocks = blind_blocks(texts[rid])
            rec["blind_chars"] = sum(map(len, blocks))
            view, sections, eligible = view_for(texts[rid], metadata.get(rid, {}).get("stock_name", ""), 12000)
            rec.update(llm_safe_spans=eligible, llm_selected_spans=len(sections),
                       llm_selected_chars=sum(len(p["text"]) for p in view["passages"]),
                       llm_budget_omitted=eligible > len(sections),
                       modeling_8000_truncated=len(texts[rid]) > 8000)
            if rid in pilot:
                expected = "\n\n".join(f"P{j:03d}  {p}" for j,p in enumerate(blocks,1)) + "\n"
                rec["pilot_matches_current_blind_blocks"] = pilot[rid].endswith(expected)
        docs.append(rec)
        if i % 250 == 0:
            print(f"Audited {i} PDFs", flush=True)
    write_csv(OUT / "pdf_integrity.csv", docs)
    write_csv(OUT / "page_integrity.csv", all_pages)
    write_csv(OUT / "rating_history_drops.csv", drops)
    write_csv(OUT / "pilot_integrity.csv", [r for r in docs if r["in_pilot"]])
    missing = [r for r in meta if r["report_id"] not in pdf_ids]
    existing_llm = []
    for path in sorted((PROCESSED_DIR / "llm_inputs").glob("*.jsonl")):
        rr = [json.loads(s) for s in path.read_text().splitlines() if s]
        existing_llm.append(dict(file=path.name, n=len(rr), budget_omitted=sum(r["safe_spans"] > r["selected_spans"] for r in rr)))
    summary = dict(audit_version=VERSION, metadata=len(meta), pdf_files=len(docs), stored_texts=len(text_rows),
                   orphan_pdfs=sorted(pdf_ids-set(metadata)), missing_pdf=len(missing),
                   missing_by_year=dict(Counter(r["publish_date"][:4] for r in missing)),
                   metadata_pdfs_without_text=sorted((pdf_ids & set(metadata))-set(texts)),
                   stored_texts_without_pdf=sorted(set(texts)-pdf_ids),
                   pdf_errors=sum(bool(r.get("error")) for r in docs), total_pages=len(all_pages),
                   empty_stored_texts=sum(not t for t in texts.values()),
                   raw_mismatch=sum(r.get("raw_matches_stored") is False for r in docs),
                   interior_low_reports=sum(bool(r.get("interior_low_pages")) for r in docs),
                   interior_empty_reports=sum(bool(r.get("interior_empty_pages")) for r in docs),
                   head_tail_middle_gap=sum(bool(r.get("head_tail_middle_gap")) for r in docs),
                   cjk_ratio_all_lt_20pct=sum(r.get("cjk_ratio_all",1)<.2 for r in docs),
                   history_dropped_reports=sum(r.get("history_dropped_blocks",0)>0 for r in docs),
                   history_unclosed_reports=sum(bool(r.get("history_unclosed")) for r in docs),
                   modeling_8000_truncated=sum(bool(r.get("modeling_8000_truncated")) for r in docs),
                   llm_budget_omitted=sum(bool(r.get("llm_budget_omitted")) for r in docs),
                   pilot_n=len(pilot),
                   pilot_interior_low=sum(bool(r.get("interior_low_pages")) for r in docs if r["in_pilot"]),
                   pilot_history_dropped=sum(r.get("history_dropped_blocks",0)>0 for r in docs if r["in_pilot"]),
                   pilot_mismatch=sum(not r.get("pilot_matches_current_blind_blocks",False) for r in docs if r["in_pilot"]),
                   existing_llm=existing_llm)
    atomic_json(OUT / "integrity_summary.json", summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
