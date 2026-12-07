"""Verify real step-2A artifacts and write a reproducible validation receipt."""
from __future__ import annotations
import json
import re
import stat
from pathlib import Path
from zipfile import ZipFile
import pandas as pd
import numpy as np
from pipeline_v2 import *
from prepare_samples_v2 import boolval,blind_document,strict_a_privacy
from make_annotation_pilot import GRADE

def main():
    checks=[]
    def check(condition,name):
        if not condition:raise AssertionError(name)
        checks.append(name)
    metadata=csv_read(V2/'report_metadata.csv');byid={r['report_id']:r for r in metadata}
    manifest=csv_read(RAW_DIR/'ftshare_backfill/download_manifest.csv')
    check(len(byid)==3259 and len(metadata)==3259,'3259 original unique report IDs')
    check(len(manifest)==508 and all(r['sha256'] for r in manifest),'508 target PDFs available')
    for r in manifest:check(sha256(PROJECT_DIR/r['pdf_path'])==r['sha256'],'download SHA256 '+r['report_id'])
    pageframe=pd.read_csv(V2/'page_metrics.csv')
    check(not pageframe.duplicated(['report_id','page']).any(),'unique physical page IDs')
    check(len(pageframe)==sum(int(r['n_pages']) for r in metadata),'physical page accounting')
    for r in metadata:
        source=json.loads((PROJECT_DIR/r['pages_path']).read_text())
        check(len('\n'.join(p['text'] for p in source['pages']))==int(r['n_chars']),'untruncated raw text '+r['report_id'])
    c=csv_read(V2/'samples/C_features.csv');b=csv_read(V2/'samples/B_reservation.csv')
    check(len({r['document_group_id'] for r in c})==len(c),'C unique document groups')
    check(len(b)==120 and len({r['document_group_id'] for r in b})==120,'B 120 unique document groups')
    check(all(not boolval(r['legacy_calibration']) and not boolval(r['previously_exposed']) for r in b),'B excludes calibration exposures')
    check(all(not boolval(r['strict_oos_eligible']) for r in c if boolval(r['legacy_calibration'])),'strict OOS excludes legacy')
    check(all(abs(float(r['design_weight'])*float(r['inclusion_probability'])-1)<1e-12 for r in b),'B design weights')
    with ZipFile(V2/'samples/B_blind.zip') as z:
        check(len(z.namelist())==121 and all(re.fullmatch(r'B\d{3}\.txt|annotation_sheet\.csv',n) for n in z.namelist()),'B ZIP has anonymous files only')
        for r in b:
            text=z.read(r['blind_id']+'.txt').decode()
            check(r['stock_name'] not in text and r['stock_code'] not in text,'B issuer mask '+r['blind_id'])
            check(not re.search(r'20\d{2}年\d{1,2}月\d{1,2}日',text),'B full dates masked '+r['blind_id'])
    input_ids=set();input_hashes={}
    with (V2/'samples/C_scoring_inputs.jsonl').open() as f:
        for line in f:
            r=json.loads(line);input_ids.add(r['report_id']);input_hashes[r['report_id']]=r['input_hash']
            check(set(r)=={'report_id','document_group_id','passages','input_hash'},'C input whitelist '+r['report_id'])
            check(digest(r['passages'])==r['input_hash'],'C passage hash '+r['report_id'])
    check(input_ids=={r['report_id'] for r in c},'C complete input coverage')
    with (RESTRICTED/'C_redaction_audit.jsonl').open() as f:
        for line in f:
            r=json.loads(line);source=json.loads((PROJECT_DIR/byid[r['report_id']]['pages_path']).read_text())
            check(sum(len(p['blocks']) for p in source['pages'])==len(r['audit']),'all source blocks audited '+r['report_id'])
    panel=pd.read_csv(V2/'alpha_panel.csv',dtype={'stock_code':str},keep_default_na=False)
    index=pd.read_csv(PROCESSED_DIR/'industry_index.csv',dtype={'index_code':str})
    lookup={(r.index_code,r.trade_date):float(r.close) for r in index.itertuples()}
    for r in panel.to_dict('records'):
        if not r.get('t0_date'):continue
        check(r['calendar_t0_date']>r['available_date'] and r['t0_date']>=r['calendar_t0_date'],'event date after release '+r['report_id'])
        for h in (5,20,60):
            for code,prefix in [('931865','ind_ret'),('801081','sw_ret'),('000300','mkt_ret')]:
                if r.get(prefix+'_'+str(h)) in ('',None):continue
                end=r[f't{h}_date'];start=r['t0_date'];value=float(r[f'{prefix}_{h}'])
                check(r[f'{prefix}_{h}_start_date']==start and r[f'{prefix}_{h}_end_date']==end,'aligned dates '+r['report_id']+prefix+str(h))
                check(abs(value-(lookup[(code,end)]/lookup[(code,start)]-1))<1e-12,'aligned benchmark return '+r['report_id']+prefix+str(h))
    snapshot= json.loads((BACKUP/'snapshot_manifest.json').read_text())
    for r in snapshot['files']:
        path=BACKUP/r['path']
        check(sha256(path)==r['sha256'],'backup checksum '+r['path'])
        check(stat.S_IMODE(path.stat().st_mode)&0o222==0,'backup read-only '+r['path'])
    for name in ('report_texts.csv','analysis_panel.csv','annotation_pilot.zip','stock_prices.csv','industry_index.csv'):
        path=PROCESSED_DIR/name;old=BACKUP/path.relative_to(PROJECT_DIR)
        check(sha256(path)==sha256(old),'legacy data unchanged '+name)
    for path in RESTRICTED.rglob('*'):
        if path.is_file():check(stat.S_IMODE(path.stat().st_mode)&0o077==0,'restricted permissions '+path.name)
    baseline=V2/'step2b_initial_b_hashes.json'
    if baseline.exists():
        for name,expected in json.loads(baseline.read_text()).items():check(sha256(V2/'samples'/name)==expected,'B frozen bytes unchanged '+name)
    abc=V2/'samples/ABC_summary.json'
    a_verified=False
    if abc.exists() and json.loads(abc.read_text()).get('a_blind_pack_created'):
        summary=json.loads(abc.read_text());amap=csv_read(RESTRICTED/'A_mapping.csv');config=json.loads((PROJECT_DIR/'config/stage2.json').read_text())
        check(len(amap)==2*summary['actual_pairs'],'A pair count')
        check(not {r['document_group_id'] for r in amap}&{r['document_group_id'] for r in b},'A/B document group zero overlap')
        check(len({r['document_group_id'] for r in amap})==len(amap),'A documents not reused')
        aliases=json.loads((V2/'issuer_aliases.json').read_text())
        with ZipFile(V2/'samples/A_blind.zip') as z:
            check(len(z.namelist())==len(amap)+1 and all(re.fullmatch(r'A\d{3}\.txt|annotation_sheet\.csv',n) for n in z.namelist()),'A ZIP whitelist')
            for r in amap:
                check(r['available_date']<config['cutoff'] and r['t20_date']<config['cutoff'] and r['actual_first_disclosure_date']<config['cutoff'],'A dates strictly before cutoff '+r['blind_id'])
                check(boolval(r['maintained_positive']) and boolval(r['first_release_confirmed']),'A maintained and original actual confirmed '+r['blind_id'])
                check(r['metric']=='net_profit_parent' and r['currency']=='CNY' and r['basis']=='consolidated','A accounting basis '+r['blind_id'])
                if r['arm']=='case':check(float(r['alpha_20'])<=-.1 and float(r['surprise_pct'])<=-.1,'A case thresholds '+r['blind_id'])
                else:check(float(r['alpha_20'])>=-.02 and float(r['surprise_pct'])>=-.05,'A control thresholds '+r['blind_id'])
                text=z.read(r['blind_id']+'.txt').decode('utf-8')
                check(all(not re.search(re.escape(alias),text,re.I) for alias in aliases.get(r['stock_code'],[]) if len(alias)>=2),'A issuer aliases masked '+r['blind_id'])
                check(r['stock_code'] not in text and r['report_id'] not in text,'A source IDs masked '+r['blind_id'])
                check(not re.search(r'(?<!\d)(?:19|20)\d{2}(?:年|[AEHQ]|[-/]\d{1,2})',text),'A calendar dates masked '+r['blind_id'])
                check(not re.search(r'\b(?:Alpha|Case|Control|surprise_pct|actual_value|pair_id)\b',text,re.I),'A outcome and arm tokens absent '+r['blind_id'])
                without_operating=re.sub(r'(?:股东|高管|实控人|董事|管理层|基金|机构)(?:拟|计划|持续|合计|直接|间接)?(?:增持|减持|持有|买入|卖出)|(?:直接|间接|合计|长期)持有|中性(?:情景|假设)','',text)
                check(not re.search(GRADE,without_operating),'A formal grade values absent '+r['blind_id'])
                # Rebuild using ONLY publication-time fields: no private outcome
                # or assignment field can have supplied the delivered paragraphs.
                pre={k:r[k] for k in ('stock_name','stock_code','available_date','pages_path')}
                passages,audit=blind_document(pre);passages,audit=strict_a_privacy(passages,audit,pre)
                rebuilt='\n\n'.join(p['paragraph_id']+'  '+p['text'] for p in passages)+'\n'
                check(text==rebuilt,'A derived exclusively from original pre-event blocks '+r['blind_id'])
                check(z.getinfo(r['blind_id']+'.txt').date_time==(2000,1,1,0,0,0),'A ZIP dates constant '+r['blind_id'])
        for pair in {r['pair_id'] for r in amap}:
            members=[r for r in amap if r['pair_id']==pair];check({r['arm'] for r in members}=={'case','control'},'paired arms '+pair)
            x,y=members;check(x['period_end']==y['period_end'] and x['report_type_actual']==y['report_type_actual'],'same fiscal period/type '+pair)
            check(x['available_date'][:4]==y['available_date'][:4] and (int(x['available_date'][5:7])-1)//3==(int(y['available_date'][5:7])-1)//3,'same quarter '+pair)
            tier=int(x['match_tier']);level=config['match_tiers'][tier]['industry_level']
            check(x['sw_l'+str(level)]==y['sw_l'+str(level)],'industry matching tier '+pair)
            cal=pd.DatetimeIndex(pd.to_datetime(sorted(index[index.index_code=='931865'].trade_date.unique())))
            gap=abs(cal.searchsorted(pd.Timestamp(x['available_date']))-cal.searchsorted(pd.Timestamp(y['available_date'])))
            check(gap<=config['match_tiers'][tier]['max_trade_day_gap'],'trading date matching tier '+pair)
        proof={ (r['stock_code'],r['period_end']):r for r in csv_read(V2/'csmar/first_release_verification.csv') if r['status']=='verified'}
        for r in csv_read(V2/'earnings_miss.csv'):
            if r['status']=='ok':
                key=(r['stock_code'],r['period_end']);check(key in proof,'original evidence exists '+r['report_id'])
                check(abs(float(r['actual_value'])-float(proof[key]['actual_value']))<.01 and r['actual_first_disclosure_date']==proof[key]['publish_date'],'actual matches original evidence '+r['report_id'])
        a_verified=True
    from probe_ftshare import read_key
    key,_=read_key();n_scanned=0
    for root in [RAW_DIR/'ftshare_backfill',PROJECT_DIR/'src',DOCS_DIR]:
        for p in root.rglob('*'):
            if p.is_file() and p.suffix in ('.json','.csv','.py','.md','.log'):
                check(key.encode() not in p.read_bytes(),'credential absent '+str(p.relative_to(PROJECT_DIR)));n_scanned+=1
    receipt=dict(status='passed',checks=len(checks),downloaded=508,metadata=len(metadata),c_groups=len(c),b_n=len(b),
                 a_verified=a_verified,a_pairs=json.loads(abc.read_text()).get('actual_pairs') if abc.exists() else 0,
                 credential_scanned_files=n_scanned,all_original_blocks_accounted=True,
                 tests_log='data/processed/step2b_tests.log' if abc.exists() else 'data/processed/step2_tests.log',lineage_sha256=sha256(V2/'lineage.json'))
    json_write(V2/'validation_receipt.json',receipt);print(json.dumps(receipt,ensure_ascii=False,indent=2))

if __name__=='__main__':main()
