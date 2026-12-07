"""Stage 2B: validated CSMAR intake, same-period misses and isolated A/B/C artifacts.

Run: .venv/bin/python src/run_stage2.py --stage 2b
No C evaluation join is allowed until an independently frozen scoring lock exists.
"""
from __future__ import annotations
import argparse
import json
import math
import random
from collections import Counter,defaultdict
from datetime import date
from pathlib import Path
import pandas as pd
from pipeline_v2 import *
from prepare_samples_v2 import SAMPLES,prepare,write_blind_package,boolval,PRE_FIELDS
from ingest_csmar import ingest
from build_earnings_miss import compute_misses,days

def attach_industries(reports,tables):
    dictionary={}
    for d in tables['dictionary']:
        for key in (d.get('industry_code'),d.get('industry_id')):
            if key:dictionary[key]=d
    for r in reports:
        choices=[]
        for h in tables['industry']:
            if h['stock_code']!=r['stock_code'] or not h.get('start_date') or h['start_date']>r['available_date']:continue
            if h.get('end_date') and h['end_date']<=r['available_date']:continue
            current=h;codes={};standard=h.get('industry_standard','');names=[]
            if h.get('sw_l3'):codes[3]=h['sw_l3']
            if h.get('sw_l2'):codes[2]=h['sw_l2']
            for _ in range(8):
                key=current.get('industry_code') or current.get('industry_id')
                definition=dictionary.get(key,{})
                level=str(current.get('industry_level') or definition.get('industry_level',''))
                if level in ('1','2','3'):codes[int(level)]=definition.get('industry_code') or key
                standard=standard or definition.get('industry_standard','');names.append(definition.get('industry_name',''))
                parent=current.get('parent_id') or definition.get('parent_id')
                if not parent or parent not in dictionary:break
                current=dictionary[parent]
            # A historical SW2021 classification is explicit; current FTShare is never used.
            if ('申万' in standard or 'SW' in standard.upper()) and '2021' in standard and 2 in codes and 3 in codes:
                choices.append((h['start_date'],codes,standard))
        if choices:
            latest=max(c[0] for c in choices);latest_choices=[c for c in choices if c[0]==latest]
            unique={(c[1][2],c[1][3]) for c in latest_choices}
            if len(unique)==1:
                code2,code3=unique.pop();r.update(sw_l2=code2,sw_l3=code3,industry_status='historical_verified');continue
        r.update(sw_l2='',sw_l3='',industry_status='missing_or_ambiguous_historical_sw2021')
    return reports

def select_pairs(rows,calendar,config):
    candidates=[r for r in rows if r.get('status')=='ok' and r['available_date']<config['cutoff'] and
                r.get('actual_first_disclosure_date','')<config['cutoff'] and r.get('t20_date','')<config['cutoff'] and
                boolval(r.get('maintained_positive')) and not boolval(r.get('previously_exposed')) and
                r.get('industry_status')=='historical_verified' and r.get('report_type_actual')!='首次覆盖' and
                r.get('alpha_20') not in ('',None) and math.isfinite(float(r['alpha_20']))]
    cases=[r for r in candidates if float(r['alpha_20'])<=config['case_alpha_max'] and float(r['surprise_pct'])<=config['case_surprise_max']]
    controls=[r for r in candidates if float(r['alpha_20'])>=config['control_alpha_min'] and float(r['surprise_pct'])>=config['control_surprise_min']]
    cases.sort(key=lambda r:digest([SEED,'case-order',r['document_group_id']]))
    position=lambda r:int(calendar.searchsorted(pd.Timestamp(r['available_date'])))
    quarter=lambda r:(r['available_date'][:4],(int(r['available_date'][5:7])-1)//3)
    tiers=[];final=[];fixed=[]
    for tier in config['match_tiers']:
        used_cases={r[0]['report_id'] for r in fixed};used_controls={r[1]['document_group_id'] for r in fixed}
        active_cases=[r for r in cases if r['report_id'] not in used_cases]
        active_controls=[r for r in controls if r['document_group_id'] not in used_controls]
        adjacency={}
        for case in active_cases:
            edges=[]
            for ctrl in active_controls:
                if case['document_group_id']==ctrl['document_group_id'] or quarter(case)!=quarter(ctrl):continue
                if case['report_type_actual']!=ctrl['report_type_actual'] or case['period_end']!=ctrl['period_end']:continue
                if abs(int(case['actual_lead_days'])-int(ctrl['actual_lead_days']))>config['max_pair_actual_lead_difference_days']:continue
                gap=abs(position(case)-position(ctrl))
                actual_tier=next((t['tier'] for t in config['match_tiers'] if t['tier']<=tier['tier'] and
                    gap<=t['max_trade_day_gap'] and case['sw_l'+str(t['industry_level'])]==ctrl['sw_l'+str(t['industry_level'])]),None)
                if actual_tier is None:continue
                cost=(actual_tier,case['stock_code']==ctrl['stock_code'],gap,
                      abs(int(case['actual_lead_days'])-int(ctrl['actual_lead_days'])),
                      abs(math.log(max(1,int(case['total_cjk']))/max(1,int(ctrl['total_cjk'])))),digest([SEED,case['report_id'],ctrl['report_id']]))
                edges.append((cost,ctrl))
            adjacency[case['report_id']]=sorted(edges,key=lambda e:e[0])
        owner={};edge_info={};case_by_id={r['report_id']:r for r in active_cases}
        def augment(cid,visited):
            for cost,ctrl in adjacency[cid]:
                gid=ctrl['document_group_id']
                if gid in visited:continue
                visited.add(gid)
                if gid not in owner or augment(owner[gid],visited):
                    owner[gid]=cid;edge_info[gid]=(cost,ctrl);return True
            return False
        for case in sorted(active_cases,key=lambda r:(len(adjacency[r['report_id']]),digest([SEED,r['report_id']]))):augment(case['report_id'],set())
        matched=[(case_by_id[cid],edge_info[gid][1],edge_info[gid][0][0]) for gid,cid in owner.items()]
        matched.sort(key=lambda pair:digest([SEED,pair[0]['document_group_id']]))
        final=(fixed+matched)[:config['a_target_pairs']];tiers.append(dict(tier=tier['tier'],max_pairs=len(fixed)+len(matched),kept_pairs=len(final)))
        fixed=final
        if len(final)>=config['a_relax_if_below_pairs']:break
    return final,dict(eligible_candidates=len(candidates),cases=len(cases),controls=len(controls),tiers=tiers,
                       actual_pairs=len(final),target_pairs=config['a_target_pairs'])

def screening_funnel(rows,b,config):
    """Ordered, explicit denominators; prospective B is removed before outcomes."""
    stages=[];remaining=list(rows)
    filters=[('development_qualified_groups',lambda r:r['available_date']<config['cutoff']),
      ('after_B_reservation',lambda r:r['document_group_id'] not in {x['document_group_id'] for x in b}),
      ('after_exposure_exclusion',lambda r:not boolval(r.get('previously_exposed')) and not boolval(r.get('legacy_calibration'))),
      ('maintained_positive_non_first_coverage',lambda r:boolval(r.get('maintained_positive')) and r.get('report_type_actual')!='首次覆盖'),
      ('historical_SW2021_semiconductor',lambda r:r.get('industry_status')=='historical_verified' and str(r.get('sw_l2','')).split('.')[0] in ('270100','801081')),
      ('alpha20_available',lambda r:r.get('alpha_20') not in ('',None) and math.isfinite(float(r['alpha_20']))),
      ('alpha20_realized_before_cutoff',lambda r:bool(r.get('t20_date')) and r['t20_date']<config['cutoff']),
      ('same_report_first_actual_miss_verified',lambda r:r.get('status')=='ok'),
      ('first_actual_disclosed_before_cutoff',lambda r:bool(r.get('actual_first_disclosure_date')) and r['actual_first_disclosure_date']<config['cutoff'])]
    last={r['report_id']:'' for r in rows}
    for name,predicate in filters:
        kept=[]
        for r in remaining:
            if predicate(r):kept.append(r)
            else:last[r['report_id']]=name
        remaining=kept;stages.append(dict(stage=name,remaining=len(kept)))
    stages.extend([dict(stage='case_joint_thresholds',remaining=sum(float(r['alpha_20'])<=config['case_alpha_max'] and float(r['surprise_pct'])<=config['case_surprise_max'] for r in remaining)),
                   dict(stage='control_joint_thresholds',remaining=sum(float(r['alpha_20'])>=config['control_alpha_min'] and float(r['surprise_pct'])>=config['control_surprise_min'] for r in remaining))])
    audit=[dict(report_id=r['report_id'],document_group_id=r['document_group_id'],first_exclusion=last[r['report_id']],
                available_date=r['available_date'],alpha20_end=r.get('t20_date',''),actual_date=r.get('actual_first_disclosure_date',''),
                earnings_status=r.get('status','')) for r in rows]
    return stages,audit

def materialize_a(pairs):
    rows=[]
    for i,(case,ctrl,tier) in enumerate(pairs,1):
        for arm,r in [('case',case),('control',ctrl)]:rows.append(dict(r,pair_id=f'PAIR{i:03d}',arm=arm,match_tier=tier))
    rng=random.Random(SEED)
    for _ in range(1000):
        rng.shuffle(rows)
        if len(rows)<=2 or all(a['pair_id']!=b['pair_id'] for a,b in zip(rows,rows[1:])):break
    for i,r in enumerate(rows,1):r['blind_id']=f'A{i:03d}'
    if rows:write_blind_package('A',rows)
    return rows

def issuer_aliases(metadata,needed_codes=None):
    import re
    aliases=defaultdict(set)
    for r in metadata:
        code=r['stock_code'];name=r.get('stock_name','')
        if name:aliases[code].add(name)
    for name,col in [('income_first_release.csv','ShortName'),('earnings_release_dates.csv','Stknme')]:
        path=PROJECT_DIR/'data/external/csmar'/name
        if path.exists():
            f=pd.read_csv(path,dtype=str,keep_default_na=False)
            if col in f and 'Stkcd' in f:
                for code,name in f[['Stkcd',col]].itertuples(index=False,name=None):
                    if name:aliases[code.zfill(6)].add(name)
    for r in metadata:
        if not r.get('pages_path'):continue
        source=json.loads((PROJECT_DIR/r['pages_path']).read_text());first=source['pages'][0]['text'] if source['pages'] else ''
        pat=r'(?:^|\n)([\u4e00-\u9fff·\-*ST]{2,28})\s*[（(]\s*'+re.escape(r['stock_code'])
        aliases[r['stock_code']].update(re.findall(pat,first))
    for code,values in aliases.items():
        for name in list(values):
            stem=re.sub(r'(?:科技|电子|股份|公司|产业|集团)$','',re.sub(r'^[*ST]+','',name))
            if len(stem)>=2:values.add(stem)
    # Official English names/acronyms are identifiers too (e.g. AMEC). Read them
    # from original annual-report identity tables, not from outcome values.
    proof=V2/'csmar/first_release_verification.csv'
    if proof.exists() and needed_codes:
        import pymupdf
        seen=set()
        for record in csv_read(proof):
            code=record['stock_code']
            if code not in needed_codes or code in seen or record.get('status')!='verified':continue
            seen.add(code)
            with pymupdf.open(PROJECT_DIR/record['pdf_path']) as doc:
                for page in list(doc)[:60]:
                    text=page.get_text('text')
                    match=re.search(r'(?:公司的外文名称缩写|公司外文名称缩写)(?:[（(]如有[）)])?\s*\n?\s*([A-Za-z][A-Za-z0-9 .,&()\-]{1,70})',text)
                    if match:
                        value=match.group(1).strip()
                        if value not in ('N/A','NA','RMB','CNY') and len(value)>=3:aliases[code].add(value)
                        break
    json_write(V2/'issuer_aliases.json',{k:sorted(v) for k,v in aliases.items()})

def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--join-c-outcomes',action='store_true');args=parser.parse_args()
    if args.join_c_outcomes:
        from freeze_scoring import join_outcomes
        join_outcomes()
        return
    config=json.loads((PROJECT_DIR/'config/stage2.json').read_text())
    # Verify the pre-outcome B lock before touching any CSMAR or Alpha files.
    pool,b=prepare(config);tables,intake=ingest()
    if intake['missing_tables']:
        print('Waiting for CSMAR: '+', '.join(intake['missing_tables'])+'. See data/processed/v2/csmar/intake_report.json');raise SystemExit(2)
    metadata=csv_read(V2/'report_metadata.csv');misses=compute_misses(metadata,tables,config)
    if intake.get('adapter','').startswith('native_csmar'):
        needed={(r['stock_code'],r.get('period_end')) for r in misses if r['status']=='first_actual_value_unverified' and r['report_id'] in {x['report_id'] for x in pool}}
        evidence=V2/'csmar/first_release_verification.csv'
        attempted={(r['stock_code'],r['period_end']) for r in csv_read(evidence)} if evidence.exists() else set()
        if needed-attempted:
            import subprocess,sys
            csv_write(V2/'earnings_miss_pre_verification.csv',misses)
            subprocess.run([sys.executable,str(PROJECT_DIR/'src/verify_original_earnings.py')],cwd=PROJECT_DIR,check=True)
            tables,intake=ingest();misses=compute_misses(metadata,tables,config)
    csv_write(V2/'earnings_miss.csv',misses)
    byid={r['report_id']:r for r in misses};alpha={r['report_id']:r for r in csv_read(V2/'alpha_panel.csv')}
    b_groups={r['document_group_id'] for r in b}
    representatives=attach_industries([dict(r) for r in pool],tables)
    all_rows=[dict(r,**{k:v for k,v in byid.get(r['report_id'],{}).items() if k not in r},
                         **{k:alpha.get(r['report_id'],{}).get(k,'') for k in ('alpha_20','t20_date','t0_date')})
                    for r in representatives]
    funnel,audit=screening_funnel(all_rows,b,config)
    candidate_rows=[r for r in all_rows if r['document_group_id'] not in b_groups and str(r.get('sw_l2','')).split('.')[0] in ('270100','801081')]
    ix=pd.read_csv(PROCESSED_DIR/'industry_index.csv',dtype={'index_code':str})
    calendar=pd.DatetimeIndex(pd.to_datetime(sorted(ix.loc[ix.index_code=='931865','trade_date'].unique())))
    pairs,summary=select_pairs(candidate_rows,calendar,config)
    issuer_aliases(metadata,{r['stock_code'] for pair in pairs for r in pair[:2]})
    arows=materialize_a(pairs)
    a_groups={r['document_group_id'] for r in arows};assert not a_groups&b_groups
    restricted_dir();auditpath=RESTRICTED/'A_eligibility_audit.csv';csv_write(auditpath,audit);restrict(auditpath);outcomes=[]
    for r in representatives:
        role='A_calibration' if r['document_group_id'] in a_groups else ('B_evaluation' if r['document_group_id'] in b_groups else
             ('legacy_calibration' if boolval(r['legacy_calibration']) else 'C_prediction'))
        label=byid.get(r['report_id'],{});price=alpha.get(r['report_id'],{})
        outcomes.append(dict(r,role=role,time_split='development' if r['available_date']<config['cutoff'] else 'out_of_sample',
                             strict_oos_eligible=r['available_date']>=config['cutoff'] and not boolval(r['legacy_calibration']) and not boolval(r['previously_exposed']),
                             development_alpha60_available=bool(price.get('t60_date')) and price['t60_date']<config['cutoff'],
                             development_earnings_available=bool(label.get('actual_first_disclosure_date')) and label['actual_first_disclosure_date']<config['cutoff'],
                             **{k:v for k,v in price.items() if k.startswith(('alpha_','ret_','ind_ret_','sw_ret_','mkt_ret_','t20_','t60_','t5_'))},
                             **{k:v for k,v in byid.get(r['report_id'],{}).items() if k not in r}))
    op=RESTRICTED/'C_outcomes.csv';csv_write(op,outcomes);restrict(op)
    summary.update(earnings_statuses=dict(Counter(r['status'] for r in misses)),a_b_group_overlap=0,c_n=len(outcomes),b_n=len(b),
                   a_blind_pack_created=bool(arows),c_outcomes_joined=False,
                   funnel=funnel,match_tier_distribution=dict(Counter(tier for _,_,tier in pairs)),
                   c_earnings_statuses=dict(Counter(byid[r['report_id']]['status'] for r in representatives)),
                   development_earnings_statuses=dict(Counter(byid[r['report_id']]['status'] for r in representatives if r['available_date']<config['cutoff'])),
                   note='Zero/few pairs are valid results; never relax earnings/return thresholds. Unverified field semantics remain missing.')
    json_write(SAMPLES/'ABC_summary.json',summary);print(json.dumps(summary,ensure_ascii=False,indent=2))

if __name__=='__main__':main()
