"""Small, resumable FTShare capability probe; never prints API credentials.

Run from project/: .venv/bin/python src/probe_ftshare.py [--refresh]
Loads FTSHARE_API_KEY from the environment or project/.env (dotenv file).
Also supports the existing .env/FtShare_API_key.textClipping macOS plist.
Only documented, read-only endpoints are called. No guessed forecast routes.
Outputs: data/external/ftshare_probe/{summary.json,*.json,documents/,*.pdf}
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import plistlib
import re
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import urljoin, urlparse
from zoneinfo import ZoneInfo

import pymupdf
import requests
from dotenv import dotenv_values

PROJECT = Path(__file__).resolve().parents[1]
OUT = PROJECT / "data" / "external" / "ftshare_probe"
BASE = "https://market.ft.tech/gateway/"
TZ = ZoneInfo("Asia/Shanghai")
VERSION = 1
DOCS = {
    "reports": "g7615auf", "income": "dv3kxyb2", "earnings_express": "ny95bwo1",
    "company_guidance": "zl1f9z4u", "stock_daily": "owq0364i",
    "industry_overview": "x1q1shn7", "industry_members": "os0w8opk",
    "sw_index": "59aeqfx9", "index_daily": "gr2q0bjx",
    "periodic_reports": "6ktm9ygz", "plans": "pb8eizu3",
}


def read_key():
    if os.environ.get("FTSHARE_API_KEY", "").strip():
        return os.environ["FTSHARE_API_KEY"].strip(), "environment"
    env = PROJECT / ".env"
    if env.is_file():
        key = dotenv_values(env).get("FTSHARE_API_KEY", "")
        if key:
            return key.strip(), "project/.env"
    elif env.is_dir():
        candidates = sorted(p for p in env.iterdir() if "ftshare" in p.name.lower() and p.suffix.lower() == ".textclipping")
        for p in candidates:
            data = plistlib.loads(p.read_bytes()).get("UTI-Data", {})
            value = data.get("public.utf8-plain-text", "")
            if isinstance(value, bytes):
                value = value.decode("utf-8")
            value = value.strip()
            if "FTSHARE_API_KEY" in value:
                value = dotenv_values(stream=__import__("io").StringIO(value)).get("FTSHARE_API_KEY", "")
            if value and not re.search(r"\s", value):
                return value, "project/.env/macOS textClipping (compatibility)"
    raise RuntimeError("FTSHARE_API_KEY unavailable; expected environment, dotenv file, or existing FTShare textClipping")


def save(path, obj):
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def redact(value, secret):
    if isinstance(value, dict):
        return {k: ("[REDACTED]" if re.search(r"api.?key|token|authorization|secret", k, re.I)
                    else redact(v, secret)) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(v, secret) for v in value]
    if isinstance(value, str):
        value = value.replace(secret, "[REDACTED]")
        # Do not persist signed object-storage URLs or credentials in query strings.
        return re.sub(r"(https://[^\s\"<>?]+)\?[^\s\"<>]*", r"\1?[REDACTED_QUERY]", value)
    return value


def record_rows(payload):
    data = payload.get("data", payload) if isinstance(payload, dict) else payload
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for k in ("records", "items", "list"):
            if isinstance(data.get(k), list):
                return data[k]
    return []


def schema(value, depth=0):
    if depth > 4:
        return type(value).__name__
    if isinstance(value, dict):
        return {k: schema(v, depth + 1) for k,v in value.items()}
    if isinstance(value, list):
        return [schema(value[0], depth + 1)] if value else []
    return type(value).__name__


def ms(day):
    return int(datetime.fromisoformat(day).replace(tzinfo=TZ).timestamp() * 1000)


class Probe:
    def __init__(self, key, refresh):
        self.key = key
        self.refresh = refresh
        self.session = requests.Session()

    def request(self, name, path, params=None, *, pdf=False, preferred_years=False, target_report_id=None):
        params = params or {}
        fingerprint = hashlib.sha256(json.dumps([VERSION,path,params,pdf,preferred_years,target_report_id], sort_keys=True).encode()).hexdigest()
        out = OUT / (name + ".json")
        if out.exists() and not self.refresh:
            old = json.loads(out.read_text())
            if old.get("fingerprint") == fingerprint and old.get("status") in ("ok", "empty"):
                if not pdf or (OUT / old.get("file", "missing")).is_file():
                    return old
        result = dict(name=name, path=path, params=params, fingerprint=fingerprint,
                      observed_at=datetime.now(TZ).isoformat(), status="unverified")
        try:
            url = urljoin(BASE, path.lstrip("/"))
            if urlparse(url).netloc != "market.ft.tech":
                raise ValueError("API host must be market.ft.tech")
            for attempt in range(3):
                response = self.session.get(url, params=params, headers={"FTSHARE_API_KEY": self.key},
                                            timeout=(10,35), allow_redirects=False)
                if response.status_code not in (429,500,502,503,504) or attempt == 2:
                    break
                time.sleep(1 + attempt)
            # Download redirects may be signed URLs. Never forward the key there.
            if pdf:
                for _ in range(3):
                    if response.status_code not in (301,302,303,307,308):
                        break
                    target = urljoin(response.url, response.headers["Location"])
                    if urlparse(target).scheme != "https":
                        raise ValueError("Non-HTTPS download redirect refused")
                    response = self.session.get(target, timeout=(10,35), allow_redirects=False)
            result.update(http_status=response.status_code, content_type=response.headers.get("Content-Type", ""))
            if response.status_code != 200:
                result["status"] = {401:"unauthorized",403:"forbidden",404:"not_found",429:"rate_limited"}.get(response.status_code,"http_error")
                result["message"] = response.text[:500]
            elif pdf and response.content.startswith(b"%PDF"):
                content = response.content
                filename = name + ".pdf"
                tmp = OUT / (filename + ".tmp")
                tmp.write_bytes(content)
                tmp.replace(OUT / filename)
                with pymupdf.open(stream=content, filetype="pdf") as doc:
                    pages = [p.get_text("text") for p in doc]
                result.update(status="ok", file=filename, bytes=len(content),
                              sha256=hashlib.sha256(content).hexdigest(), n_pages=len(pages),
                              page_cjk_chars=[len(re.findall(r"[\u4e00-\u9fff]",t)) for t in pages],
                              samples=[dict(page=i+1, text=t[:200]) for i,t in enumerate(pages[:2])])
            else:
                payload = response.json()
                business_code = payload.get("code") if isinstance(payload,dict) else None
                result["business_code"] = business_code
                if business_code not in (None,0,200,"0","200"):
                    result.update(status="business_error", message=payload.get("message",payload.get("msg","")))
                else:
                    records = record_rows(payload)
                    sample_pool = [r for r in records if r.get("report_id") == target_report_id] if target_report_id else []
                    if not sample_pool and preferred_years:
                        sample_pool = [r for r in records if str(r.get("year",r.get("report_time","")))[:4] in ("2023","2024","2025")]
                    sample_pool = sample_pool or records
                    fields = {}
                    for row in records:
                        if isinstance(row,dict):
                            for k,v in row.items():
                                fields.setdefault(k,set()).add(type(v).__name__)
                    result.update(status="ok" if records else "empty", returned_rows=len(records),
                                  response_schema=schema(payload),
                                  row_field_types={k:sorted(v) for k,v in fields.items()},
                                  samples=sample_pool[:2])
                    data = payload.get("data",{}) if isinstance(payload,dict) else {}
                    if isinstance(data,dict):
                        result["pagination"] = {k:v for k,v in data.items() if k not in ("records","items","list") and isinstance(v,(int,str,type(None)))}
        except (requests.RequestException,ValueError,KeyError,RuntimeError) as exc:
            result.update(status="error", error_type=type(exc).__name__)
            # Exception strings can contain request URLs; intentionally omit them.
        result = redact(result,self.key)
        save(out,result)
        time.sleep(.3)
        return result


def official_catalog(refresh):
    folder = OUT / "documents"
    folder.mkdir(exist_ok=True)
    session = requests.Session()  # Documentation is public; do not send API key.
    tree_path = folder / "catalog.json"
    if refresh or not tree_path.exists():
        response = session.get(BASE + "doc/api/pages/tree",timeout=25)
        response.raise_for_status()
        save(tree_path,response.json())
    for name,slug in DOCS.items():
        p = folder / (name + ".json")
        if refresh or not p.exists():
            r = session.get(BASE + "doc/api/pages/" + slug,timeout=25)
            r.raise_for_status()
            save(p,r.json())
    tree = json.loads(tree_path.read_text())
    titles = []
    def walk(obj):
        if isinstance(obj,dict):
            if "title" in obj:
                titles.append(dict(title=obj["title"],slug=obj.get("slug")))
            for v in obj.values():
                walk(v)
        elif isinstance(obj,list):
            for v in obj:
                walk(v)
    walk(tree)
    return dict(published_catalog_nodes=len(titles),
                analyst_forecast_title_matches=[x for x in titles if re.search(r"盈利预测|一致预期|一致预测|分析师预测",x["title"])],
                guidance_is_not_analyst_forecast=True,
                source=BASE + "doc/", docs={k:BASE+"doc/p/"+s for k,s in DOCS.items()})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--refresh",action="store_true")
    args = parser.parse_args()
    OUT.mkdir(parents=True,exist_ok=True)
    key,source = read_key()
    catalog = official_catalog(args.refresh)
    probe = Probe(key,args.refresh)
    calls = [
        ("reports_stock", "api/v2/market/data/report/stock-reports",dict(stock_code="600460.SH",page=1,page_size=2)),
        ("reports_historical", "api/v2/market/data/report/stock-reports",dict(type="StockReport",start_date="20250430",end_date="20250430",page=1,page_size=2)),
        # One bounded issuer list to locate the confirmed image-only middle pages.
        # Keep only the target record in samples; do not crawl remaining pages.
        ("reports_integrity_case", "api/v2/market/data/report/stock-reports",dict(stock_code="603986.SH",page=1,page_size=200)),
        ("income", "api/v1/market/data/finance/income",dict(stock_code="600460.SH")),
        ("earnings_express", "api/v1/market/data/finance/stock-performance-express",dict(stock_code="600460.SH")),
        ("earnings_express_period", "api/v1/market/data/finance/stock-performance-express",dict(year=2025,report_type="annual",page=1,page_size=2)),
        ("company_guidance", "api/v1/market/data/finance/stock-performance-forecast",dict(stock_code="600460.SH")),
        ("industry_members", "api/v1/market/data/sw-industry/constituent-history",dict(industry_code="801081.SI")),
        ("industry_overview", "api/v1/market/data/sw-industry/overview",dict(date="20251231",level=3,page=1,page_size=2)),
        ("industry_overview_recent", "api/v1/market/data/sw-industry/overview",dict(date="20260623",level=3,page=1,page_size=2)),
        ("stock_daily", "api/v1/market/data/stock-candlesticks",dict(symbol="600460.SH",interval_unit="day",adjust_kind="forward",since_ts_millis=ms("2025-04-28"),until_ts_millis=ms("2025-04-30T23:59:59"),limit=2)),
        ("sw_index", "api/v1/market/data/sw-index/daily-quotes",dict(index_code="801081.SI",start_date="20250428",end_date="20250430",page=1,page_size=2)),
        ("csi_index", "api/v1/market/data/index-candlesticks",dict(symbol="931865.CSI",interval_unit="day",since_ts_millis=ms("2025-04-28"),until_ts_millis=ms("2025-04-30T23:59:59"),limit=2)),
        ("periodic_reports", "api/v2/market/data/announcements/periodic-reports",dict(stock_code="600460.SH",report_year=2025,report_type="annual",document_variant="full",page=1,page_size=2)),
    ]
    results = []
    for name,path,params in calls:
        r = probe.request(name,path,params,preferred_years=name in ("income","earnings_express","company_guidance"),
                          target_report_id="AP202406281637000781" if name == "reports_integrity_case" else None)
        results.append(r)
        print(json.dumps({k:r[k] for k in ("name","status","http_status","business_code","returned_rows","row_field_types","samples","message") if k in r},ensure_ascii=False),flush=True)
    for source_name in ("reports_stock","reports_historical","reports_integrity_case"):
        source_result = next(r for r in results if r["name"] == source_name)
        records = source_result.get("samples",[])
        if source_result["status"] == "ok" and records and records[0].get("url_hash"):
            r = probe.request(source_name+"_pdf", "api/v2/market/data/report/stock-reports/"+records[0]["url_hash"],pdf=True)
            if r.get("status") == "ok":
                r["report_id"] = records[0].get("report_id")
                local = PROJECT / "data" / "raw" / "pdfs" / (r["report_id"] + ".pdf")
                if local.exists():
                    r["local_pdf_sha256_equal"] = hashlib.sha256(local.read_bytes()).hexdigest() == r["sha256"]
                    with pymupdf.open(local) as doc:
                        r["local_n_pages"] = len(doc)
                        r["local_page_cjk_chars"] = [len(re.findall(r"[\u4e00-\u9fff]",p.get_text("text"))) for p in doc]
                save(OUT/(r["name"]+".json"),r)
            results.append(r)
            print(json.dumps(r,ensure_ascii=False),flush=True)
    summary = dict(probe_version=VERSION,observed_at=datetime.now(TZ).isoformat(),credential_source=source,
                   catalog=catalog, results=results,
                   scope="Capability probe only; no coverage guarantee and no panel rebuild. Samples are not forecasts unless explicitly documented as analyst forecasts.")
    save(OUT/"summary.json",redact(summary,key))
    print("Saved data/external/ftshare_probe/summary.json; API key never logged.")


if __name__ == "__main__":
    main()
