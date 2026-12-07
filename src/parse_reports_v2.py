"""Untruncated per-page/per-block extraction, conservative integrity gates and dedup.

Raw text is immutable in data/processed/v2/pages/. Quality decisions do not erase
raw pages. Image/blank/uncertain low-text pages quarantine the entire document.
"""
from __future__ import annotations
import argparse
import json
import re
from collections import Counter,defaultdict
from concurrent.futures import ProcessPoolExecutor,as_completed
from datetime import date
from pathlib import Path
from zipfile import ZipFile
import pymupdf
from pipeline_v2 import *

VERSION=1
CJK=re.compile(r'[\u4e00-\u9fff]')
APPENDIX=re.compile(r'投资评级的说明|股票投资评级说明|公司投资评级说明|本报告的版权|本报告版权|本报告仅供|法律声明|分析师声明|市场中相关报告评级比率分析|历史推荐和目标定价')
FINANCIAL=re.compile(r'资产负债表|利润表|现金流量表|财务预测|财务报表|盈利预测|主要财务|财务指标|项目.?年度|EPS|EBITDA|归母净利润|每股收益|净利润')
GEO_DATE=re.compile(r'(20\d{2})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日')

def compact(t):return re.sub(r'\s+','',str(t))

def inspect_page(page,n,total):
    text=page.get_text('text')
    blocks=[dict(block_id=f'B{i:03d}',bbox=[round(v,2) for v in b[:4]],text=b[4])
            for i,b in enumerate(page.get_text('blocks'),1) if b[6]==0]
    c=len(CJK.findall(text));t=compact(text);num=sum(ch.isdigit() for ch in t)
    image_count=len(page.get_images())
    coverage=0.0
    for image in page.get_image_info():
        bbox=pymupdf.Rect(image['bbox']) & page.rect
        coverage+=max(0,bbox.get_area())/max(1,page.rect.get_area())
    coverage=min(1.,coverage)
    appendix=n>1 and n>=total*.55 and bool(APPENDIX.search(t))
    table=bool(FINANCIAL.search(t)) and len(t)>=150 and c>=15 and num/max(1,len(t))>=.30
    if not t:kind='empty'
    elif c<80 and (coverage>.6 or image_count>=10):kind='image_text_suspected'
    elif appendix:kind='appendix'
    elif c<80 and table:kind='numeric_financial_table'
    elif c<80:kind='low_text_unresolved'
    elif table:kind='financial_table'
    else:kind='body'
    return dict(page_id=f'P{n:03d}',page=n,text=text,blocks=blocks,n_chars=len(text),
                cjk_chars=c,cjk_ratio=c/max(1,len(text)),nonspace_chars=len(t),
                image_count=image_count,image_coverage=round(coverage,4),page_kind=kind,
                low_cjk=c<80,empty_text=not bool(t),body_effective=c>=80 and kind!='appendix')

def extract_pdf(args):
    rid,path,sha=args;cache=V2/'pages'/(rid+'.json')
    if cache.exists():
        x=json.loads(cache.read_text())
        if x.get('version')==VERSION and x.get('source_pdf_sha256')==sha:return rid,x
    x=dict(version=VERSION,report_id=rid,source_pdf_sha256=sha,pages=[],error='')
    try:
        with pymupdf.open(path) as doc:
            x['pdf_repaired']=bool(doc.is_repaired)
            x['pages']=[inspect_page(p,i,len(doc)) for i,p in enumerate(doc,1)]
    except Exception as e:x['error']=type(e).__name__
    json_write(cache,x);return rid,x

def report_features(meta,x):
    pages=x['pages'];text='\n'.join(p['text'] for p in pages)
    first=pages[0]['text'] if pages else '';header=compact(first[:3500]);title=compact(meta.get('title',''))
    # Explicit report headings take precedence over phrases in body/related-report lists.
    first_cover=bool(re.search(r'首次(?:覆盖|评级)|首次给予',title)) or bool(re.search(r'首次(?:覆盖|评级)|首次给予',header[:1800]))
    if first_cover:report_type='首次覆盖'
    elif re.search(r'深度|专题研究|公司首次覆盖',title):report_type='深度'
    elif re.search(r'年报|季报|中报|半年报|业绩|财报|快报|预告',title):report_type='财报点评'
    elif re.search(r'跟踪|事件|动态|点评|简评',title):report_type='跟踪'
    elif re.search(r'深度报告|深度研究',header[:700]):report_type='深度'
    elif re.search(r'财报点评|业绩点评|季报点评|年报点评',header[:700]):report_type='财报点评'
    else:report_type='跟踪'
    text_positive=''
    for grade in ('买入','增持'):
        if re.search(grade+r'[（(｜|/]*维持|维持[”"“‘\'（(]*'+grade,header):text_positive=grade;break
    md_grade=meta.get('rating','');last=meta.get('last_rating','')
    md_maintained=md_grade in ('买入','增持') and md_grade==last and str(meta.get('rating_change','')) in ('3','3.0','维持')
    maintained=bool(text_positive and text_positive==md_grade and md_maintained and not first_cover)
    pdf_dates=[]
    for y,m,d in GEO_DATE.findall(first[:3500]):
        try:
            day=date(int(y),int(m),int(d)).isoformat()
            if '2023-01-01'<=day<='2026-12-31':pdf_dates.append(day)
        except ValueError:pass
    pdf_date_raw=pdf_dates[0] if pdf_dates else '';pdf_date=pdf_date_raw
    em=str(meta['publish_date'])[:10];ft=str(meta.get('ft_report_time',''))
    if re.fullmatch(r'\d{8}',ft):ft=ft[:4]+'-'+ft[4:6]+'-'+ft[6:]
    ft=ft if re.fullmatch(r'20\d\d-\d\d-\d\d',ft) else ''
    # A date from a PDF is usable only if plausibly close to the metadata release.
    pdf_date=pdf_date if pdf_date and abs((date.fromisoformat(pdf_date)-date.fromisoformat(em)).days)<=31 else ''
    available=max([em]+([ft] if ft else [])+([pdf_date] if pdf_date else []))
    reasons=[];n=len(pages)
    counts=[p['cjk_chars'] for p in pages];total_cjk=sum(counts)
    if x.get('error'):reasons.append('pdf_parse_error')
    if x.get('pdf_repaired'):reasons.append('pdf_repaired_requires_review')
    if not pages or not text.strip():reasons.append('empty_document')
    if total_cjk/max(1,len(text))<.2:reasons.append('non_chinese_or_image_document')
    if total_cjk<1000:reasons.append('insufficient_chinese_text')
    bad=[p for p in pages if p['page_kind'] in ('empty','image_text_suspected','low_text_unresolved')]
    if bad:reasons.extend(sorted({p['page_kind'] for p in bad}))
    if pages and pages[0]['cjk_chars']<80:reasons.append('first_page_unreadable')
    issuer_short=re.sub(r'^[*ST]+','',meta.get('stock_name',''))
    first_compact=compact(first)
    identity_confirmed=bool(meta['stock_code'] in first_compact or issuer_short and issuer_short in first_compact)
    if not identity_confirmed:reasons.append('issuer_identity_unconfirmed')
    if pdf_date_raw and not pdf_date:reasons.append('source_pdf_date_conflict')
    if not any(p['body_effective'] and p['page_kind']=='body' for p in pages):reasons.append('no_effective_analysis_page')
    if available>'2025-12-31':reasons.append('available_after_research_period')
    middle=counts[1:-1];run=longest=0
    for c in middle:run=run+1 if c<80 else 0;longest=max(longest,run)
    return dict(n_pages=n,n_chars=len(text),total_cjk=total_cjk,cjk_ratio=total_cjk/max(1,len(text)),
                effective_body_pages=sum(p['body_effective'] for p in pages),
                interior_low_pages=json.dumps([p['page'] for p in pages[1:-1] if p['low_cjk']]),
                interior_empty_pages=json.dumps([p['page'] for p in pages[1:-1] if p['empty_text']]),
                max_interior_low_run=longest,head_tail_middle_gap=bool(n>=3 and counts[0]>=80 and counts[-1]>=80 and longest),
                text_sha256=digest(compact(text)),report_type_actual=report_type,
                report_type_evidence='title_and_first_page',text_maintained_grade=text_positive,
                metadata_maintained=md_maintained,maintained_positive=maintained,
                rating_crosscheck='confirmed' if maintained else ('conflict_or_first_cover' if text_positive else 'not_confirmed'),
                pdf_date=pdf_date,pdf_date_raw=pdf_date_raw,issuer_identity_confirmed=identity_confirmed,
                ft_publish_date=ft,available_date=available,date_conflict=len(set(filter(None,[em,ft,pdf_date])))>1,
                quality_status='qualified' if not reasons else 'quarantine',quality_reasons=';'.join(sorted(set(reasons))))

class Union:
    def __init__(self,ids):self.parent={i:i for i in ids}
    def find(self,a):
        while self.parent[a]!=a:self.parent[a]=self.parent[self.parent[a]];a=self.parent[a]
        return a
    def join(self,a,b):
        a,b=self.find(a),self.find(b)
        if a!=b:self.parent[max(a,b)]=min(a,b)

def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--workers',type=int,default=4);args=parser.parse_args()
    snapshot();V2.mkdir(exist_ok=True);(V2/'pages').mkdir(exist_ok=True)
    meta=csv_read(RAW_DIR/'reports_metadata.csv')
    crosspath=RAW_DIR/'ftshare_backfill/report_crosswalk.csv'
    cross={r['report_id']:r for r in csv_read(crosspath)} if crosspath.exists() else {}
    tasks=[];sha_by_id={};data={}
    for r in meta:
        rid=r['report_id'];p=RAW_DIR/'pdfs'/(rid+'.pdf')
        if p.exists():sha_by_id[rid]=sha256(p);tasks.append((rid,str(p),sha_by_id[rid]))
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        futures=[pool.submit(extract_pdf,t) for t in tasks]
        for i,f in enumerate(as_completed(futures),1):
            rid,x=f.result();data[rid]=x
            if i%200==0:print(f'Parsed {i}/{len(tasks)}',flush=True)
    rows=[];page_rows=[]
    for m in meta:
        r=dict(m);rid=r['report_id'];ft=cross.get(rid,{})
        r.update(ft_report_time=ft.get('report_time',''),ft_rating_change=ft.get('rating_change',''),source_pdf_sha256=sha_by_id.get(rid,''))
        if rid in data:
            r.update(report_features(r,data[rid]));r['pages_path']=str((V2/'pages'/(rid+'.json')).relative_to(PROJECT_DIR))
            for p in data[rid]['pages']:page_rows.append(dict(report_id=rid,source_pdf_sha256=sha_by_id[rid],**{k:v for k,v in p.items() if k not in ('text','blocks')}))
        else:r.update(quality_status='quarantine',quality_reasons='missing_pdf',available_date=r['publish_date'],pages_path='')
        rows.append(r)
    union=Union([r['report_id'] for r in rows]);seen={};near=defaultdict(list)
    for r in rows:
        rid=r['report_id']
        for kind,val in [('pdf',r.get('source_pdf_sha256')),('text',r.get('text_sha256'))]:
            # Sparse image-only PDFs can share page-number/footer text while their
            # images are entirely different. Never merge on that weak fingerprint.
            if kind=='text' and r.get('total_cjk',0)<1000:continue
            if val:
                k=(kind,val)
                if k in seen:union.join(rid,seen[k])
                else:seen[k]=rid
        key=(r['stock_code'],r.get('institution'),compact(r.get('title','')))
        for other in near[key]:
            if union.find(rid)==union.find(other['report_id']):continue
            if abs((date.fromisoformat(r['publish_date'])-date.fromisoformat(other['publish_date'])).days)<=3 and rid in data and other['report_id'] in data:
                a=compact(''.join(p['text'] for p in data[rid]['pages']));b=compact(''.join(p['text'] for p in data[other['report_id']]['pages']))
                if min(len(a),len(b))/max(1,max(len(a),len(b)))>=.98:
                    sa={a[i:i+7] for i in range(max(0,len(a)-6))};sb={b[i:i+7] for i in range(max(0,len(b)-6))}
                    if len(sa&sb)/max(1,len(sa|sb))>=.97:union.join(rid,other['report_id'])
        near[key].append(r)
    with ZipFile(BACKUP/'data/processed/annotation_pilot.zip') as z:
        legacy={Path(n).stem.split('_',1)[1] for n in z.namelist() if n.endswith('.txt')}
    # Only actual online/model-result exposure is counted, not unscored input preparation.
    exposed=set(legacy)
    for path in (PROJECT_DIR/'results/stage3').rglob('*results.csv'):
        if 'offline' in path.name:continue
        try:exposed.update(r['report_id'] for r in csv_read(path) if r.get('status') in ('ok','success','valid'))
        except (KeyError,UnicodeError):pass
    groups=defaultdict(list)
    for r in rows:groups[union.find(r['report_id'])].append(r)
    for root,members in groups.items():
        gid='DG_'+digest(sorted(m['report_id'] for m in members))[:20]
        group_legacy=any(m['report_id'] in legacy for m in members);group_exposed=any(m['report_id'] in exposed for m in members)
        good=sorted([m for m in members if m['quality_status']=='qualified'],key=lambda m:(m['available_date'],m['report_id']))
        representative=good[0]['report_id'] if good else sorted(m['report_id'] for m in members)[0]
        for m in members:m.update(document_group_id=gid,group_size=len(members),is_representative=m['report_id']==representative,
                                  legacy_calibration=group_legacy,previously_exposed=group_exposed)
    rows.sort(key=lambda r:(r['available_date'],r['report_id']))
    csv_write(RAW_DIR/'reports_metadata_v2.csv',rows)
    csv_write(V2/'report_metadata.csv',rows)
    csv_write(V2/'page_metrics.csv',sorted(page_rows,key=lambda r:(r['report_id'],r['page'])))
    qualified=[r for r in rows if r['quality_status']=='qualified']
    csv_write(V2/'qualified_reports.csv',qualified)
    csv_write(V2/'quarantine.csv',[r for r in rows if r['quality_status']!='qualified'])
    json_write(V2/'parse_summary.json',dict(version=VERSION,metadata=len(rows),pdfs=len(tasks),qualified_reports=len(qualified),
        qualified_groups=len({r['document_group_id'] for r in qualified}),total_groups=len(groups),duplicate_reports=len(rows)-len(groups),
        quarantined=len(rows)-len(qualified),pages=len(page_rows),legacy_reports=sum(r['legacy_calibration'] for r in rows),
        quarantine_reasons=dict(Counter(reason for r in rows for reason in r['quality_reasons'].split(';') if reason)),
        types=dict(Counter(r.get('report_type_actual','unknown') for r in qualified)),maintained_positive=sum(r.get('maintained_positive',False) for r in qualified)))
    print((V2/'parse_summary.json').read_text(),flush=True)

if __name__=='__main__':main()
