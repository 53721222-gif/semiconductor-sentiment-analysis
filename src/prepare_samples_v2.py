"""Reserve B before inspecting outcomes and prepare complete blind model inputs."""
from __future__ import annotations
import argparse
import json
import math
import re
from collections import defaultdict,Counter
from pathlib import Path
import pandas as pd
from pipeline_v2 import *
from make_annotation_pilot import mask, GRADE, SUFFIX

SAMPLES=V2/'samples'
PRE_FIELDS=['report_id','document_group_id','stock_code','stock_name','institution','analyst',
            'publish_date','available_date','rating','rating_value','last_rating','report_type_actual',
            'n_pages','n_chars','total_cjk','effective_body_pages','maintained_positive','legacy_calibration',
            'previously_exposed','pages_path','source_pdf_sha256','quality_status','is_representative']

def boolval(v):return str(v).lower()=='true' or v is True

def pre_pool():
    rows=csv_read(V2/'qualified_reports.csv')
    # Universe eligibility is availability of a pre-publication price observation,
    # never the direction/value of a future return or future accounting outcome.
    px=pd.read_csv(PROCESSED_DIR/'stock_prices.csv',dtype={'stock_code':str},usecols=['stock_code','trade_date'])
    starts=px.groupby('stock_code').trade_date.min().to_dict()
    return [{k:r.get(k,'') for k in PRE_FIELDS} for r in rows if boolval(r['is_representative']) and
            r['stock_code'] in starts and starts[r['stock_code']]<=r['available_date']]

def reserve_b(pool,config):
    SAMPLES.mkdir(exist_ok=True)
    eligible=[r for r in pool if not boolval(r['legacy_calibration']) and not boolval(r['previously_exposed'])]
    strata=defaultdict(list)
    for r in eligible:
        key=(r['available_date'][:4],r['rating'] if r['rating'] in ('买入','增持') else '其他',r['report_type_actual'],
             'long' if int(r['total_cjk'])>=4000 else 'short')
        strata[key].append(r)
    # Lock only the pre-event feature whitelist, excluding outcome tables entirely.
    fingerprint=digest(dict(config=config,pool=sorted(eligible,key=lambda r:r['report_id'])))
    lock=SAMPLES/'B_reservation_lock.json'
    if lock.exists():
        previous=json.loads(lock.read_text())
        if previous['fingerprint']!=fingerprint:raise RuntimeError('B pre-feature pool changed; do not silently redraw a frozen B sample')
        return csv_read(SAMPLES/'B_reservation.csv')
    selected=[];allocations=[]
    for year in sorted({k[0] for k in strata}):
        keys=sorted(k for k in strata if k[0]==year);target=min(config['b_per_year'],sum(len(strata[k]) for k in keys))
        if len(keys)>target:raise RuntimeError('B budget smaller than observed strata; positive inclusion probabilities require a larger budget')
        alloc={k:1 for k in keys}
        while sum(alloc.values())<target:
            candidates=[k for k in keys if alloc[k]<len(strata[k])]
            k=max(candidates,key=lambda k:((target*len(strata[k])/sum(len(strata[q]) for q in keys))-alloc[k],digest([SEED,k])))
            alloc[k]+=1
        for k in keys:
            group=sorted(strata[k],key=lambda r:digest([SEED,'B',r['document_group_id']]))
            N,n=len(group),alloc[k]
            allocations.append(dict(stratum='|'.join(k),population_n=N,sample_n=n,inclusion_probability=n/N))
            for r in group[:n]:selected.append(dict(r,stratum='|'.join(k),population_n=N,sample_n=n,inclusion_probability=n/N,
                                                design_weight=N/n,split='development' if r['available_date']<config['cutoff'] else 'out_of_sample'))
    selected.sort(key=lambda r:digest([SEED,'B-order',r['document_group_id']]))
    for i,r in enumerate(selected,1):r['blind_id']=f'B{i:03d}'
    csv_write(SAMPLES/'B_reservation.csv',selected)
    csv_write(SAMPLES/'B_strata.csv',allocations)
    json_write(lock,dict(fingerprint=fingerprint,seed=SEED,selection_features=PRE_FIELDS,
                         never_read=['alpha_panel.csv','csmar','earnings_miss.csv'],n=len(selected),
                         config_sha256=sha256(PROJECT_DIR/'config/stage2.json')))
    return selected

DATE=re.compile(r'20\d{2}\s*(?:年|[-/.])\s*\d{1,2}\s*(?:月|[-/.])\s*\d{1,2}\s*日?')
LEGAL_BLOCK=re.compile(r'本报告仅供|本报告版权|本报告的版权|法律声明|投资评级的说明|市场中相关报告评级比率分析|历史推荐和目标定价|分析师声明|股票投资评级说明')

def blind_document(row):
    source=json.loads((PROJECT_DIR/row['pages_path']).read_text());passages=[];audit=[]
    aliases={row['stock_name'],row['stock_code']}
    name=row['stock_name'];short=re.sub(r'^[*ＳSTst]+','',name)
    aliases.add(short)
    stem=re.sub(r'(?:科技|电子|股份|公司|产业|集团)$','',short)
    if len(stem)>=2:aliases.add(stem)
    company_pattern=re.compile('|'.join(re.escape(s) for s in sorted(aliases,key=len,reverse=True) if s))
    for page in source['pages']:
        for block in page['blocks']:
            raw=block['text'];text=raw
            # Remove only self-contained legal/header blocks; no state can swallow following body blocks.
            compact=re.sub(r'\s+','',raw)
            legal=LEGAL_BLOCK.search(compact);legal_suffix_chars=0
            if legal:
                prefix=compact[:legal.start()]
                if len(prefix)<60 and not re.search(r'风险|毛利|需求|订单|产能|业绩|收入|利润',prefix):
                    audit.append(dict(page_id=page['page_id'],block_id=block['block_id'],action='excluded_legal_block',source_chars=len(raw)));continue
                offsets=[j for j,ch in enumerate(raw) if not ch.isspace()]
                end=offsets[legal.start()];text=raw[:end];legal_suffix_chars=len(raw)-end
            text=DATE.sub('〔日期隐去〕',text)
            text=re.sub(r'[\w.+-]+@[\w.-]+|https?://\S+','〔联系信息隐去〕',text)
            text=company_pattern.sub('〔公司隐去〕',text)
            # Ticker and report identifiers do not leave hidden side channels.
            text=re.sub(r'AP\d{15,}|(?:SH|SZ|BJ)[.:]?\d{6}|\d{6}\.(?:SH|SZ|BJ)','〔代码隐去〕',text,flags=re.I)
            text=mask(text)
            text=company_pattern.sub('〔公司隐去〕',text)
            text=DATE.sub('〔日期隐去〕',text)
            text=re.sub(r'股票投资评级|投资评级|上次评级','〔评级字段隐去〕',text)
            # Ownership changes / neutral business scenarios are legitimate evidence.
            if re.fullmatch(GRADE+SUFFIX+r'(?:维持|首次|首次覆盖|维持评级|评级)?',text):text='〔评级隐去〕'
            text=re.sub(r'(?:评级[：:]?|维持[“”\"‘]?)(?:'+GRADE+r')'+SUFFIX,'〔评级隐去〕',text)
            if not text:
                audit.append(dict(page_id=page['page_id'],block_id=block['block_id'],action='empty_after_normalization',source_chars=len(raw)));continue
            pid=f"P{len(passages)+1:04d}"
            passages.append(dict(paragraph_id=pid,text=text))
            audit.append(dict(paragraph_id=pid,page_id=page['page_id'],block_id=block['block_id'],bbox=block['bbox'],
                              source_chars=len(raw),output_chars=len(text),legal_suffix_chars=legal_suffix_chars,
                              action='retained_prefix_before_legal' if legal_suffix_chars else ('retained_masked' if text!=raw else 'retained')))
    return passages,audit

def write_blind_package(name,rows):
    import zipfile
    out=SAMPLES/(name+'_blind');out.mkdir(exist_ok=True)
    for old in out.glob('*.txt'):old.unlink()
    mapping=[];journal=[]
    for i,r in enumerate(rows,1):
        bid=r.get('blind_id',f'{name}{i:03d}');passages,audit=blind_document(r)
        if name=='A':passages,audit=strict_a_privacy(passages,audit,r)
        text='\n\n'.join(p['paragraph_id']+'  '+p['text'] for p in passages)+'\n'
        (out/(bid+'.txt')).write_text(text,encoding='utf-8')
        mapping.append(dict(r,blind_id=bid))
        journal.append(dict(blind_id=bid,report_id=r['report_id'],document_group_id=r['document_group_id'],audit=audit))
    csv_write(out/'annotation_sheet.csv',[dict(blind_id=m['blind_id'],readability='',D1='',D2='',D3='',D4='',D5='',evidence='',notes='') for m in mapping],
              ['blind_id','readability','D1','D2','D3','D4','D5','evidence','notes'])
    restricted_dir();mp=RESTRICTED/(name+'_mapping.csv');csv_write(mp,mapping);restrict(mp)
    jp=RESTRICTED/(name+'_redaction_audit.json');json_write(jp,journal);restrict(jp)
    with zipfile.ZipFile(SAMPLES/(name+'_blind.zip'),'w',zipfile.ZIP_DEFLATED) as z:
        for f in sorted(out.iterdir()):
            info=zipfile.ZipInfo(f.name,date_time=(2000,1,1,0,0,0));info.compress_type=zipfile.ZIP_DEFLATED;z.writestr(info,f.read_bytes())

def strict_a_privacy(passages,audit,row):
    """A hides calendar time and historical issuer aliases; B's frozen bytes stay unchanged."""
    alias_path=V2/'issuer_aliases.json'
    aliases=json.loads(alias_path.read_text()).get(row['stock_code'],[]) if alias_path.exists() else [row['stock_name']]
    aliases=sorted({a for a in aliases if len(a)>=2},key=len,reverse=True)
    year=int(row['available_date'][:4]);before={p['paragraph_id']:p['text'] for p in passages}
    for p in passages:
        text=p['text']
        for alias in aliases:
            text=re.sub(re.escape(alias),'〔公司隐去〕',text,flags=re.I) if re.search(r'[A-Za-z]',alias) else text.replace(alias,'〔公司隐去〕')
        text=re.sub(r'(?:www\.)[A-Za-z0-9./_-]+','〔联系信息隐去〕',text,flags=re.I)
        text=re.sub(r'20\d{2}[-/.年](?:0?[1-9]|1[0-2])(?:[-/.月](?:[012]?\d|3[01])日?)?(?!\d)','〔日期隐去〕',text)
        text=re.sub(r'(?<!\d)(?:0?[1-9]|1[012])月(?:[012]?\d|3[01])日','〔日期隐去〕',text)
        text=re.sub(r'(?<!\d)((?:19|20)\d{2})(?!\d)',lambda m:'FY'+f'{int(m.group(1))-year:+d}',text)
        text=re.sub(r'(?<!\d)(2\d)(?=[AHQEahqe年])',lambda m:'FY'+f'{2000+int(m.group(1))-year:+d}',text)
        text=re.sub(r'(?<![A-Za-z])(?:Alpha|Case|Control)(?![A-Za-z])','〔信息隐去〕',text,flags=re.I)
        # Bare buy/recommend/sell labels are formal recommendations. Retain the
        # legitimate ownership/neutral-scenario language explicitly protected in B.
        protected=[]
        def save_operating(m):
            protected.append(m.group());return '〔经营语义'+str(len(protected)-1)+'〕'
        text=re.sub(r'(?:股东|高管|实控人|董事|管理层|基金|机构)(?:拟|计划|持续|合计|直接|间接)?(?:增持|减持|持有|买入|卖出)|(?:直接|间接|合计|长期)持有|中性(?:情景|假设)',save_operating,text)
        text=re.sub(GRADE+SUFFIX,'〔评级隐去〕',text)
        text=re.sub(r'(?<![A-Za-z])(?:BUY|SELL|HOLD|OUTPERFORM|OVERWEIGHT|UNDERWEIGHT|NEUTRAL)(?![A-Za-z])','〔评级隐去〕',text,flags=re.I)
        for j,original in enumerate(protected):text=text.replace('〔经营语义'+str(j)+'〕',original)
        p['text']=text
    for record in audit:
        pid=record.get('paragraph_id')
        if pid in before:
            text=next(p['text'] for p in passages if p['paragraph_id']==pid)
            record.update(output_chars=len(text),strict_a_privacy=text!=before[pid])
    return passages,audit

def prepare(config):
    pool=pre_pool();b=reserve_b(pool,config)
    csv_write(SAMPLES/'C_features.csv',[dict(r,time_split='development' if r['available_date']<config['cutoff'] else 'out_of_sample',
        strict_oos_eligible=r['available_date']>=config['cutoff'] and not boolval(r['previously_exposed']) and not boolval(r['legacy_calibration'])) for r in pool])
    write_blind_package('B',b)
    restricted_dir();audit_path=RESTRICTED/'C_redaction_audit.jsonl'
    input_path=SAMPLES/'C_scoring_inputs.jsonl';temp=input_path.with_suffix('.jsonl.tmp')
    with temp.open('w',encoding='utf-8') as f,audit_path.open('w',encoding='utf-8') as a:
        for r in pool:
            passages,audit=blind_document(r)
            f.write(json.dumps(dict(report_id=r['report_id'],document_group_id=r['document_group_id'],passages=passages,
                                    input_hash=digest(passages)),ensure_ascii=False)+'\n')
            a.write(json.dumps(dict(report_id=r['report_id'],audit=audit),ensure_ascii=False)+'\n')
    temp.replace(input_path);restrict(audit_path)
    json_write(SAMPLES/'preparation_summary.json',dict(c_groups=len(pool),b_n=len(b),b_by_split=dict(Counter(r['split'] for r in b)),
        c_scoring_inputs_sha256=sha256(input_path),b_reserved_before_a=True,config=config))
    return pool,b

def main():
    config=json.loads((PROJECT_DIR/'config/stage2.json').read_text());prepare(config)
    print((SAMPLES/'preparation_summary.json').read_text())

if __name__=='__main__':main()
