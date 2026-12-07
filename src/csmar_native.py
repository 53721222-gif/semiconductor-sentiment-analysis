"""Audited adapter for the five supplied CSMAR native exports.

Column definitions come from each paired *_字段说明.txt. Latest FS_Comins values
are never labeled first release without independent original-announcement proof.
"""
import json
from collections import Counter
from pathlib import Path
import pandas as pd
from pipeline_v2 import *

FILES={'forecast':'analyst_forecasts.csv','income':'income_first_release.csv','releases':'earnings_release_dates.csv',
       'industry':'industry_history.csv','dictionary':'industry_dictionary.csv'}

def available(root):
    p=root/'analyst_forecasts.csv'
    return p.exists() and 'ProfitParent' in pd.read_csv(p,nrows=0).columns

def ingest_native(root,normal):
    from ingest_csmar import date_value,numeric
    normal.mkdir(exist_ok=True,parents=True);tables={r:[] for r in FILES};files=[];problems=[];docs={}
    frames={}
    for role,name in FILES.items():
        path=root/name;doc=root/(Path(name).stem+'_字段说明.txt')
        if not path.exists() or not doc.exists():raise ValueError('Native export/paired dictionary missing: '+name)
        docs[doc.name]=doc.read_text(encoding='utf-8-sig');frames[role]=pd.read_csv(path,dtype=str,keep_default_na=False)
    readme=root/'README_数据说明.md';provenance=root/'导出条件.json'
    if not readme.exists():raise ValueError('Native exports do not declare currency/amount units')
    note=readme.read_text(encoding='utf-8-sig');docs[readme.name]=note
    if '人民币元' not in note or 'ProfitParent' not in note or '为元' not in note:raise ValueError('Native units not confirmed by supplied export note')
    if provenance.exists():docs[provenance.name]=provenance.read_text(encoding='utf-8-sig')
    mappings={
      'forecast':dict(stock_code='Stkcd',report_date='Rptdt',period_end='Fenddt',source_report_id='ReportID',source_declare_date='DeclareDate',
                      institution='Brokern',analyst='Ananm',profit_parent='ProfitParent'),
      'income':dict(stock_code='Stkcd',period_end='Accper',basis='Typrep',profit_parent='B002000101',correction_flag='IfCorrect',correction_dates='DeclareDate'),
      'releases':dict(stock_code='Stkcd',period_end='Accper',publish_date='Annodt',profit_before_adjustment='Profita',profit_after_adjustment='Profitb'),
      'industry':dict(stock_code='Symbol',industry_standard='IndustryClassificationName',industry_standard_id='IndustryClassificationID',
                      start_date='ImplementDate',industry_code='IndustryCode',industry_name='IndustryName'),
      'dictionary':dict(industry_code='INDUSTRYCODE',industry_standard_id='INDCLASSIFYSYSTEMCODE',industry_name='INDUSTRYNAME',
                        parent_id='P_INDUSTRYCODE',industry_id='INDUSTRYID',industry_level='RANK')}
    proof_path=normal/'first_release_verification.csv'
    proof={(r['stock_code'],r['period_end']):r for r in csv_read(proof_path) if r.get('status')=='verified'} if proof_path.exists() else {}
    for role,frame in frames.items():
        cols=mappings[role]
        if not set(cols.values())<=set(frame):raise ValueError('Missing required native columns: '+FILES[role])
        files.append(dict(file=FILES[role],sha256=sha256(root/FILES[role]),encoding='utf-8-sig',role=role,rows=len(frame),columns=cols,
                          documentation=Path(FILES[role]).stem+'_字段说明.txt',amount_unit='CNY 元' if role in ('forecast','income') else 'not_amount_table'))
        for i,row in frame.iterrows():
            rec={k:row[c] for k,c in cols.items()};rec.update(source_file=FILES[role],source_row=i+2)
            if 'stock_code' in rec:rec['stock_code']=rec['stock_code'].zfill(6)
            for k in ('report_date','period_end','publish_date','start_date'):
                if k in rec:rec[k]=date_value(rec[k])
            if role in ('forecast','income'):
                val=numeric(rec.pop('profit_parent'))
                rec.update(metric='net_profit_parent',unit='CNY',currency='CNY',value=val if val is not None else '',
                    basis='consolidated' if role=='forecast' or rec['basis']=='A' else 'parent_company')
                if val is None and (role=='forecast' or rec['basis']=='consolidated'):
                    problems.append(dict(file=FILES[role],row=i+2,reason='missing_parent_profit'))
            if role=='forecast':
                # CSMAR's internal ID is not an Eastmoney AP identifier.
                rec['report_id']='';rec['report_id_namespace']='CSMAR_internal'
            if role=='income':
                rec.update(latest_reported_value=rec['value'],first_release_confirmed=False,version='latest_adjusted_snapshot')
                verified=proof.get((rec['stock_code'],rec['period_end']))
                if rec['basis']=='consolidated' and verified:
                    rec.update(value=float(verified['actual_value']),publish_date=verified['publish_date'],version='original_announcement_verified',
                         first_release_confirmed=True,first_release_evidence=verified.get('evidence_path',''),
                         first_release_pdf_sha256=verified.get('pdf_sha256',''),first_release_source_file=verified.get('pdf_path',''))
            if role=='industry':
                if rec['industry_standard_id']!='P0218':raise ValueError('Non-SW2021 history in primary export')
                rec['industry_standard']='申万2021';rec['end_date']=''
            if role=='dictionary':
                if rec['industry_standard_id']!='P0218':raise ValueError('Non-SW2021 dictionary in primary export')
                rec['industry_standard']='申万2021'
            tables[role].append(rec)
    for role,rows in tables.items():csv_write(normal/(role+'.csv'),rows)
    report=dict(status='tables_detected',adapter='native_csmar_20261202',missing_tables=[],files=files,
        row_counts={k:len(v) for k,v in tables.items()},documentation_files=list(docs),
        documentation_sha256={name:sha256(root/name) for name in docs},validation_problems=problems,
        excluded_directories=['_raw','_raw_zips','_extra'],
        income_basis_counts=dict(Counter(r['basis'] for r in tables['income'])),
        first_release_verified=sum(bool(r.get('first_release_confirmed')) for r in tables['income']),
        latest_actual_policy='Requires independent original annual PDF; IfCorrect=0 and Profita equality alone are not proof of original values.',
        unit_confirmation='Supplied README section 3.1/3.3: RMB yuan. ProfitParent (forecast) and B002000101 (actual), never Fnetpro or consolidated total profit.')
    json_write(normal/'intake_report.json',report);json_write(normal/'documentation_snapshot.json',docs)
    return tables,report
