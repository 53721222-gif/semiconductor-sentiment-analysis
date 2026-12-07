"""Resume FTShare backfill of exactly the PDF IDs absent at step-2 entry.

No universe expansion. Issuer lists are cached in full for auditability. API key
is sent only to the documented host and never forwarded on PDF redirects.
"""
from __future__ import annotations
import argparse
import json
import time
from datetime import datetime
from urllib.parse import urljoin,urlparse
from zoneinfo import ZoneInfo
import pymupdf
import requests
from pipeline_v2 import RAW_DIR,PROJECT_DIR,csv_read,csv_write,json_write,sha256,snapshot
from probe_ftshare import read_key,redact,record_rows,BASE

ROOT=RAW_DIR/'ftshare_backfill'
PDF=RAW_DIR/'pdfs'

class Client:
    def __init__(self):self.key,_=read_key();self.session=requests.Session();self.last=0
    def get(self,path,params=None,pdf=False):
        url=urljoin(BASE,path.lstrip('/'))
        if urlparse(url).netloc!='market.ft.tech':raise ValueError('Refused API host')
        for attempt in range(5):
            time.sleep(max(0,.22-(time.monotonic()-self.last)));self.last=time.monotonic()
            try:
                r=self.session.get(url,params=params,headers={'FTSHARE_API_KEY':self.key},timeout=(10,45),allow_redirects=False)
                if pdf:
                    for _ in range(3):
                        if r.status_code not in (301,302,303,307,308):break
                        dest=urljoin(r.url,r.headers['Location'])
                        if urlparse(dest).scheme!='https':raise ValueError('Refused non-HTTPS redirect')
                        r=self.session.get(dest,timeout=(10,45),allow_redirects=False)
                if r.status_code in (401,403):raise PermissionError('FTShare HTTP '+str(r.status_code))
                if r.status_code in (429,500,502,503,504):
                    time.sleep(min(12,2**attempt));continue
                r.raise_for_status()
                if pdf:
                    if not r.content.startswith(b'%PDF'):raise ValueError('Not a PDF')
                    with pymupdf.open(stream=r.content,filetype='pdf') as doc:
                        if len(doc)<1:raise ValueError('No PDF pages')
                    return r.content
                d=r.json()
                if d.get('code') not in (0,200,'0','200',None):raise ValueError('Business status '+str(d.get('code')))
                return redact(d,self.key)
            except PermissionError:raise
            except (requests.RequestException,ValueError,RuntimeError):
                if attempt==4:raise RuntimeError('FTShare request failed (credentials and URLs omitted)') from None
                time.sleep(min(12,2**attempt))
        raise RuntimeError('FTShare retries exhausted')

def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--retry-not-found',action='store_true');args=parser.parse_args()
    snapshot();ROOT.mkdir(exist_ok=True)
    targets_path=ROOT/'targets.csv'
    meta=csv_read(RAW_DIR/'reports_metadata.csv')
    if not targets_path.exists():csv_write(targets_path,[r for r in meta if not (PDF/(r['report_id']+'.pdf')).exists()])
    targets=csv_read(targets_path);client=Client()
    issuer_rows={};coverage=[]
    for i,code in enumerate(sorted({r['stock_code'] for r in targets}),1):
        suffix='SH' if code.startswith(('6','9')) and not code.startswith('92') else ('BJ' if code.startswith(('4','8','92')) else 'SZ')
        all_rows=[];page=1
        while True:
            p=ROOT/f'list_{code}_{page}.json'
            if p.exists():d=json.loads(p.read_text())
            else:
                d=client.get('api/v2/market/data/report/stock-reports',dict(stock_code=code+'.'+suffix,page=page,page_size=200));json_write(p,d)
            records=record_rows(d);all_rows.extend(records)
            envelope=d.get('data') or {};total_pages=int(envelope.get('pages') or 0)
            if not records or page>=total_pages:break
            page+=1
        issuer_rows[code]=all_rows
        coverage.append(dict(stock_code=code,rows=len(all_rows),pages=page))
        if i%10==0:print(f'Issuer lists {i}/117',flush=True)
    csv_write(ROOT/'issuer_coverage.csv',coverage)
    ft={r['report_id']:r for rr in issuer_rows.values() for r in rr}
    # Save only relevant metadata in a separate crosswalk; originals remain intact.
    csv_write(ROOT/'report_crosswalk.csv',[dict(original_report_id=r['report_id'],**ft[r['report_id']]) for r in meta if r['report_id'] in ft])
    history_path=ROOT/'download_manifest.csv'
    hist={r['report_id']:r for r in csv_read(history_path)} if history_path.exists() else {}
    hash_to_path={};url_to_path={}
    for p in sorted(PDF.glob('*.pdf')):hash_to_path.setdefault(sha256(p),p)
    for rr in hist.values():
        path=PROJECT_DIR/rr.get('pdf_path','missing')
        if rr.get('url_hash') and path.is_file():url_to_path[rr['url_hash']]=path
    for i,target in enumerate(targets,1):
        rid=target['report_id'];dest=PDF/(rid+'.pdf');row=hist.get(rid,{})
        if dest.exists() and row.get('sha256') and sha256(dest)==row['sha256']:continue
        info=ft.get(rid)
        row=dict(report_id=rid,stock_code=target['stock_code'],status='not_found',source='ftshare',
                 observed_at=datetime.now(ZoneInfo('Asia/Shanghai')).isoformat(),url_hash='',sha256='',pdf_path='',bytes=0)
        if info and info.get('url_hash'):
            h=info['url_hash'];row['url_hash']=h
            try:
                if h in url_to_path:
                    b=url_to_path[h].read_bytes();row['status']='reused_url_hash'
                else:b=client.get('api/v2/market/data/report/stock-reports/'+h,pdf=True);row['status']='downloaded'
                import hashlib
                sha=hashlib.sha256(b).hexdigest()
                if sha in hash_to_path:
                    # Link existing bytes only; source files are never overwritten.
                    import os
                    if not dest.exists():os.link(hash_to_path[sha],dest)
                    row['status']='reused_sha256'
                else:
                    tmp=dest.with_suffix('.pdf.part');tmp.write_bytes(b);tmp.replace(dest);hash_to_path[sha]=dest
                url_to_path[h]=dest
                row.update(sha256=sha,bytes=len(b),pdf_path=str(dest.relative_to(PROJECT_DIR)))
            except PermissionError:raise
            except (RuntimeError,ValueError,OSError):row['status']='download_failed'
        hist[rid]=row
        csv_write(history_path,[hist[r['report_id']] for r in targets if r['report_id'] in hist])
        if i%20==0:print(f'PDF targets {i}/{len(targets)}; available={sum(bool(r.get("sha256")) for r in hist.values())}',flush=True)
    counts={}
    for r in hist.values():counts[r['status']]=counts.get(r['status'],0)+1
    json_write(ROOT/'summary.json',dict(targets=len(targets),statuses=counts,available=sum(bool(r.get('sha256')) for r in hist.values()),
                                       missing_ids=[r['report_id'] for r in hist.values() if not r.get('sha256')]))
    print(json.dumps(counts,ensure_ascii=False),flush=True)

if __name__=='__main__':main()
