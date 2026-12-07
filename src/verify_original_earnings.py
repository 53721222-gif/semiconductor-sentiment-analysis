"""Recover first annual parent-profit actuals from original financial-report PDFs.

The supplied FS_Comins snapshot is latest-adjusted. This separate evidence layer
downloads only needed original annual announcements and checks publication dates,
explicit profit labels, table year and units. No latest-value/date splicing.
"""
from __future__ import annotations
import argparse
import json
import re
from collections import defaultdict,Counter
from concurrent.futures import ProcessPoolExecutor,as_completed
from pathlib import Path
import pymupdf
from pipeline_v2 import *
from backfill_ftshare import Client

ROOT=PROJECT_DIR/'data/external/original_annuals'
PARSER_VERSION=3
PARENT=re.compile(r'归属(?:于)?(?:上市公司股东|母公司(?:股东|所有者))(?:的)?净利润')

def compact(s):return re.sub(r'\s+','',str(s or ''))
def amount(s):
    s=compact(s).replace(',','').replace('，','').replace('−','-').replace('－','-')
    if s.startswith('(') and s.endswith(')'):s='-'+s[1:-1]
    try:return float(s)
    except ValueError:return None

def parse_actual(pdf,year):
    findings=[]
    with pymupdf.open(pdf) as doc:
        previous=''
        for i in range(len(doc)):
            page=doc[i];text=page.get_text('text');s=compact(text)
            context=s+previous
            section=bool(re.search(r'主要会计数据|主要财务指标|主要会计数据和财务指标',context))
            preceding=previous;previous=s
            if not section or str(year) not in context:continue
            # Standard accounting data tables use an explicit yuan label; never
            # infer the magnitude of a paragraph expressed in 亿元.
            for match in PARENT.finditer(s):
                prefix=s[:match.start()]
                if '剔除' in prefix[-20:] or '第一季度' in prefix[-1200:] or '分季度' in prefix[-1200:]:continue
                offsets=[j for j,ch in enumerate(text) if not ch.isspace()]
                tail=text[offsets[match.end()-1]+1:][:250]
                m=re.match(r'\s*[（(]\s*(元|千元|万元|百万元)\s*[）)]\s*([\-−－]?[\d,，]+(?:\.\d+)?)',tail)
                if m:
                    factor={'元':1,'千元':1000,'万元':10000,'百万元':1000000}[m.group(1)];value=amount(m.group(2))
                    if value is not None:findings.append(dict(page=i+1,value=value*factor,unit=m.group(1),
                        method='explicit_parent_profit_yuan_row',evidence=s[max(0,match.start()-90):match.end()+220]))
                if not m and re.search(r'单位[：:]?(?:人民币)?(?:元|千元|万元)',context):
                    no_unit=re.match(r'\s*([\-−－]?[\d,，]+(?:\.\d+)?)',tail)
                    units=re.findall(r'单位[：:]?(?:人民币)?(万元|千元|元)',context)
                    if no_unit and len(set(units))==1:
                        unit=units[0];value=amount(no_unit.group(1))
                        suffix=tail[no_unit.end():]
                        if value is not None and not re.match(r'\s*(?:亿|万|千|元)',suffix):findings.append(dict(page=i+1,value=value*{'元':1,'千元':1000,'万元':10000}[unit],unit=unit,
                            method='parent_profit_continued_table',evidence='PRECEDING_CONTEXT:'+preceding[-1000:]+' ROW:'+s[max(0,match.start()-90):match.end()+220]))
                if findings:break
            if findings:break
            try:tables=page.find_tables().tables
            except Exception:tables=[]
            for table in tables:
                matrix=table.extract();column=None
                for row in matrix[:7]:
                    hits=[j for j,cell in enumerate(row) if re.fullmatch(str(year)+r'年?(?:度)?',compact(cell))]
                    if len(hits)==1:column=hits[0];break
                if column is None:continue
                for row in matrix:
                    label=compact(row[0]) if row else ''
                    if not PARENT.search(label) or '剔除' in label or column>=len(row):continue
                    units=re.findall(r'单位[：:]?(万元|千元|元)',context)
                    unit='元' if '(元)' in label or '（元）' in label else (units[0] if len(set(units))==1 else '')
                    val=amount(row[column])
                    if val is not None and unit:findings.append(dict(page=i+1,value=val*{'元':1,'千元':1000,'万元':10000}[unit],unit=unit,
                        method='year_selected_parent_profit_table',evidence=json.dumps(matrix[:4]+[row],ensure_ascii=False)))
            if findings:break
    values={round(r['value'],2) for r in findings}
    if len(values)==1:return findings[0]
    return None

def verify_issuer(job):
    code,targets=job;client=Client();ROOT.mkdir(parents=True,exist_ok=True)
    listing=ROOT/('list_'+code+'.json')
    if listing.exists():data=json.loads(listing.read_text())
    else:
        data=client.get('api/v2/market/data/announcements/periodic-reports',dict(stock_code=code,report_type='annual',document_variant='full',page=1,page_size=100))
        json_write(listing,data)
    records=(data.get('data') or {}).get('records',[])
    if int((data.get('data') or {}).get('pages',1))>1:raise ValueError('Annual list exceeds one page; explicit pagination required')
    result=[]
    for target in targets:
        period=target['period_end'];year=int(period[:4]);out=dict(stock_code=code,period_end=period,publish_date=target['publish_date'],
                        status='original_announcement_not_found',actual_value='',pdf_path='',pdf_sha256='',evidence_path='',parser_version=PARSER_VERSION)
        cache=ROOT/(code+'_'+str(year)+'_evidence.json')
        if cache.exists():
            old=json.loads(cache.read_text())
            if old.get('status')=='verified' and old['publish_date']==target['publish_date'] and old.get('parser_version')==PARSER_VERSION:
                result.append(old);continue
        originals=[r for r in records if int(r['report_year'])==year and r.get('revision_type')=='original' and not re.search(r'修订|更正|更新后',r.get('title',''))]
        originals.sort(key=lambda r:(r['publish_date'],r['url_hash']))
        if originals:
            record=originals[0];out['source_publish_date']=record['publish_date'];out['url_hash']=record['url_hash']
            if record['publish_date']!=target['publish_date']:out['status']='first_release_date_conflict'
            else:
                path=ROOT/(code+'_'+str(year)+'_'+record['url_hash']+'.pdf')
                try:
                    if not path.exists():
                        content=client.get('api/v2/market/data/announcements/periodic-reports/'+record['url_hash'],pdf=True)
                        tmp=path.with_suffix('.part');tmp.write_bytes(content);tmp.replace(path)
                    out.update(pdf_path=str(path.relative_to(PROJECT_DIR)),pdf_sha256=sha256(path))
                    evidence=parse_actual(path,year)
                    if evidence:
                        out.update(status='verified',actual_value=evidence['value'],page=evidence['page'],method=evidence['method'],
                                   evidence=evidence['evidence'],unit='CNY',metric='net_profit_parent',version='original')
                    else:out['status']='original_parent_profit_not_extracted'
                except (RuntimeError,ValueError,OSError):out['status']='original_verification_error'
        out['evidence_path']=str(cache.relative_to(PROJECT_DIR));json_write(cache,out);result.append(out)
    return result

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--workers',type=int,default=2);a=p.parse_args()
    pre=csv_read(V2/'earnings_miss_pre_verification.csv');cids={r['report_id'] for r in csv_read(V2/'samples/C_features.csv')}
    bycode=defaultdict(dict)
    for row in pre:
        if row['report_id'] in cids and row['status']=='first_actual_value_unverified':
            bycode[row['stock_code']][row['period_end']]=dict(period_end=row['period_end'],publish_date=row['actual_first_disclosure_date'])
    jobs=[(code,list(periods.values())) for code,periods in sorted(bycode.items())];rows=[]
    with ProcessPoolExecutor(max_workers=a.workers) as pool:
        futures=[pool.submit(verify_issuer,job) for job in jobs]
        for i,f in enumerate(as_completed(futures),1):
            rows.extend(f.result());csv_write(V2/'csmar/first_release_verification.csv',sorted(rows,key=lambda r:(r['stock_code'],r['period_end'])))
            if i%5==0:print(f'Original annual issuer checks {i}/{len(jobs)}; '+str(dict(Counter(r['status'] for r in rows))),flush=True)
    json_write(V2/'csmar/first_release_verification_summary.json',dict(targets=sum(len(v) for v in bycode.values()),statuses=dict(Counter(r['status'] for r in rows))))
    print(dict(Counter(r['status'] for r in rows)),flush=True)

if __name__=='__main__':main()
