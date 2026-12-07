"""Discover CSMAR CSV exports and dictionaries; normalize without guessing profit scope.

Reads UTF-8/UTF-16/GB18030 CSVs, common English/Chinese columns, optional Chinese
description/unit header rows, and companion TXT/MD/PDF/CSV field dictionaries.
Ambiguous profit, units or original-release semantics fail closed in 2B.
Optional schema_overrides.json is used only when an actual export needs mapping.
"""
from __future__ import annotations
import argparse
import json
import re
from pathlib import Path
import pandas as pd
import pymupdf
from pipeline_v2 import *

EXTERNAL=PROJECT_DIR/'data/external/csmar'
NORMAL=V2/'csmar'
ROLES=('forecast','income','releases','industry','dictionary')
ALIASES={
 'stock_code':['stock_code','Stkcd','证券代码','股票代码'],
 'report_id':['report_id','报告ID','研报编号','报告编号'],
 'report_date':['report_date','Rptdt','报告日期','报告公布日','预测公布日期'],
 'period_end':['period_end','Fenddt','Fenddt','预测终止日','预测截止日期','会计截止日期','会计期间','Accper','报告期间'],
 'institution':['institution','Brokern','Brokernm','证券公司名称','研究机构名称','报告机构','机构名称'],
 'analyst':['analyst','Ananm','分析师姓名','分析师'],
 'profit_parent':['profit_parent','归母净利润','归属于母公司所有者的净利润','归属于母公司股东的净利润','归属母公司净利润'],
 'profit_unspecified':['Fnetpro','净利润','净利润预测值'],
 'revenue':['营业收入','revenue'],
 'revenue_main':['Fturnover','主营业务收入'],
 'eps':['Feps','基本每股收益','eps'],
 'publish_date':['publish_date','Annodt','公告日期','报告公布日期','实际披露日'],
 'version':['version','revision_type','版本','调整标识','版本标识','报表版本'],
 'basis':['basis','Typrep','报表类型','合并口径'],
 'unit':['unit','货币单位','金额单位','单位'],
 'currency':['currency','币种','货币'],
 'first_release_confirmed':['first_release_confirmed','首次披露已核验'],
 'start_date':['start_date','实施开始日期','生效日期','调入日期','inDate'],
 'end_date':['end_date','实施结束日期','失效日期','调出日期','outDate'],
 'industry_code':['industry_code','行业代码','行业编码'],
 'industry_id':['industry_id','行业ID'],
 'industry_name':['industry_name','行业中文名称','行业名称'],
 'industry_level':['industry_level','行业层级','行业级别'],
 'parent_id':['parent_id','父类行业编码','父类行业ID','父行业代码'],
 'industry_standard':['industry_standard','行业分类标准','行业分类标准编码','行业分类标准名称'],
 'sw_l2':['sw_l2','申万二级行业代码','二级行业代码','swLevel2Code'],
 'sw_l3':['sw_l3','申万三级行业代码','三级行业代码','swLevel3Code'],
}

def norm(s):return re.sub(r'[\s\[\]（）()_\-：:]+','',str(s)).lower()
def date_value(v):
    s=str(v).strip()
    if not s or s in ('nan','NaT','None'):return ''
    s=re.sub(r'\.0$','',s)
    if re.fullmatch(r'\d{8}',s):s=s[:4]+'-'+s[4:6]+'-'+s[6:]
    if re.fullmatch(r'\d{4}',s):return s+'-12-31'
    d=pd.to_datetime(s,errors='coerce')
    return '' if pd.isna(d) else d.date().isoformat()
def code_value(v):
    s=str(v).strip().replace("'",'')
    m=re.fullmatch(r'(?:SH|SZ|BJ)?[.:]?(\d{1,6})(?:\.0|\.(?:SH|SZ|BJ))?',s,re.I)
    return m.group(1).zfill(6) if m else ''

def read_frame(path):
    for encoding in ('utf-8-sig','utf-16','gb18030'):
        try:
            frame=pd.read_csv(path,encoding=encoding,dtype=str,keep_default_na=False)
            if len(frame.columns)==1 and '\t' in frame.columns[0]:frame=pd.read_csv(path,sep='\t',encoding=encoding,dtype=str,keep_default_na=False)
            return frame,encoding
        except (UnicodeError,pd.errors.ParserError):pass
    raise ValueError('Cannot decode CSV: '+path.name)

def documentation():
    text={};glossary={}
    for p in sorted(EXTERNAL.rglob('*')):
        if not p.is_file() or p.name=='schema_overrides.json':continue
        if p.suffix.lower()=='.pdf':
            with pymupdf.open(p) as doc:text[p.name]='\n'.join(page.get_text() for page in doc)
        elif p.suffix.lower() in ('.md','.txt','.json') and any(w in p.name.lower() for w in ('说明','字典','字段','schema','dict','readme','metadata')):
            for enc in ('utf-8-sig','gb18030'):
                try:text[p.name]=p.read_text(encoding=enc);break
                except UnicodeError:pass
        elif p.suffix.lower()=='.csv' and any(w in p.name.lower() for w in ('字段','说明','schema','codebook')):
            f,_=read_frame(p)
            for _,row in f.iterrows():
                vals=list(row.astype(str));line=' '.join(vals)
                for val in vals:
                    if re.fullmatch(r'[A-Za-z][A-Za-z_0-9]+',val):glossary[val]=line
            text[p.name]=f.to_csv(index=False)
    # Also parse plain-text/PDF dictionary lines; require each code and label on
    # the same line rather than taking an unrelated metric from adjacent pages.
    for t in text.values():
        for line in t.splitlines():
            if re.search(r'不能|不得|并非|不等|不代表|未核验|非归母',line):continue
            for token in re.findall(r'\b[A-Za-z][A-Za-z_0-9]{2,}\b',line):
                if re.search(r'[\u4e00-\u9fff]',line):glossary.setdefault(token,line)
    return text,glossary

def find_columns(frame,glossary,override):
    mapping={};descriptions={}
    for c in frame.columns:
        label=str(c)+' '+glossary.get(c,'')
        # CSMAR may prepend Chinese field labels and units as first two data rows.
        for value in frame[c].head(2):
            if re.search(r'[\u4e00-\u9fff]',str(value)):label+=' '+str(value)
        descriptions[c]=label
    for canonical,aliases in ALIASES.items():
        exact=[c for c in frame if norm(c) in {norm(a) for a in aliases}]
        labels=[c for c,d in descriptions.items() if any(norm(a)==norm(v) for a in aliases for v in [glossary.get(c,''),*list(frame[c].head(1))])]
        if len(exact)==1:mapping[canonical]=exact[0]
        elif len(labels)==1:mapping[canonical]=labels[0]
        else:
            # Long, unambiguous Chinese metric labels in field documentation.
            matches=[c for c,d in descriptions.items() if any(len(a)>=5 and re.search(r'[\u4e00-\u9fff]',a) and a in d for a in aliases)]
            if len(matches)==1:mapping[canonical]=matches[0]
    mapping.update(override.get('columns',{}))
    return mapping,descriptions

def infer_role(name,mapping):
    n=name.lower()
    for role,words in [('dictionary',['dictionary','分类标准集合','分类标准版本']),('industry',['industry_history','行业分类表']),
                       ('forecast',['forecast','预测指标']),('income',['income','comins','利润表']),('releases',['release','公布日期'])]:
        if any(w in n for w in words):return role
    if {'report_date','period_end'}<=set(mapping):return 'forecast'
    if 'start_date' in mapping and ('industry_code' in mapping or 'sw_l3' in mapping):return 'industry'
    if 'industry_level' in mapping and 'industry_code' in mapping:return 'dictionary'
    if 'period_end' in mapping and 'profit_parent' in mapping:return 'income'
    if 'period_end' in mapping and 'publish_date' in mapping:return 'releases'
    return None

def unit_factor(unit):
    u=str(unit).strip()
    if u in ('元','人民币元','CNY','RMB'):return 1.
    if u in ('万元','人民币万元'):return 10000.
    if u in ('百万元','人民币百万元'):return 1000000.
    if u in ('亿元','人民币亿元'):return 100000000.
    return None

def numeric(value):
    try:return float(str(value).replace(',','').replace('，','').strip())
    except ValueError:return None

def ingest():
    EXTERNAL.mkdir(exist_ok=True);NORMAL.mkdir(exist_ok=True)
    from csmar_native import available,ingest_native
    if available(EXTERNAL):return ingest_native(EXTERNAL,NORMAL)
    docs,glossary=documentation()
    override_path=EXTERNAL/'schema_overrides.json'
    overrides=json.loads(override_path.read_text()) if override_path.exists() else {}
    tables={r:[] for r in ROLES};files=[];problems=[]
    for p in sorted(EXTERNAL.glob('*.csv')):
        if any(w in p.name.lower() for w in ('字段','说明','schema','codebook')):continue
        frame,encoding=read_frame(p)
        ov=overrides.get('files',{}).get(p.name,{})
        mapping,descs=find_columns(frame,glossary,ov);role=ov.get('role') or infer_role(p.name,mapping)
        if not role:problems.append(dict(file=p.name,reason='unrecognized_table',columns=list(frame)));continue
        if role not in tables:raise ValueError('Unknown CSMAR table role')
        files.append(dict(file=str(p.relative_to(EXTERNAL)),sha256=sha256(p),encoding=encoding,role=role,columns=mapping,rows=len(frame)))
        for i,row in frame.iterrows():
            get=lambda k,default='':str(row.get(mapping.get(k,''),default)).strip()
            code=code_value(get('stock_code'))
            if role!='dictionary' and not code:continue
            rec={k:get(k) for k in mapping};rec.update(stock_code=code,source_file=p.name,source_row=int(i)+2)
            for k in ('report_date','period_end','publish_date','start_date','end_date'):
                if k in rec:rec[k]=date_value(rec[k])
            if role in ('forecast','income'):
                metric_column=mapping.get('profit_parent')
                metric='net_profit_parent' if metric_column else 'net_profit_unspecified'
                metric_column=metric_column or mapping.get('profit_unspecified')
                # Canonical long-form exports may state semantics in a dedicated column.
                if 'value' in frame.columns:metric_column='value';metric=str(row.get('metric',ov.get('metric',metric)))
                if ov.get('metric'):metric=ov['metric']
                value=numeric(row.get(metric_column,'')) if metric_column else None
                unit=get('unit') or ov.get('unit','')
                desc=descs.get(metric_column,'')
                if not unit and metric_column:
                    for v in frame[metric_column].head(2):
                        if unit_factor(v) is not None:unit=str(v);break
                if not unit:
                    m=re.search(r'(?:单位[：:]?\s*|[（(])(百万元|万元|亿元|元)',desc)
                    if m:unit=m.group(1)
                factor=unit_factor(unit)
                basis=get('basis') or ov.get('basis','')
                basis='consolidated' if basis in ('A','合并','合并报表','consolidated','合并未调整','合并调整') else basis
                version=get('version') or ov.get('version','')
                confirmed=get('first_release_confirmed').lower() in ('true','1','yes','是') or version in ('original','首次披露','原始','调整前','合并未调整')
                rec.update(metric=metric,value=value*factor if value is not None and factor else '',unit='CNY' if factor else unit,
                           currency=get('currency') or ov.get('currency','CNY' if factor else ''),basis=basis,
                           first_release_confirmed=confirmed,version=version)
                if metric!='net_profit_parent' or factor is None or basis!='consolidated':
                    problems.append(dict(file=p.name,row=i+2,reason='metric_unit_or_basis_unverified',metric=metric,unit=unit,basis=basis))
            tables[role].append(rec)
    missing=[r for r in ROLES if not tables[r]]
    for role,records in tables.items():
        csv_write(NORMAL/(role+'.csv'),records,['stock_code'] if not records else None)
    report=dict(status='awaiting_exports' if missing else 'tables_detected',missing_tables=missing,files=files,
                documentation_files=list(docs),documentation_sha256={p.name:sha256(p) for p in EXTERNAL.rglob('*') if p.is_file() and p.name in docs},
                row_counts={k:len(v) for k,v in tables.items()},validation_problems=problems,
                note='No generic net profit or latest adjusted value is silently relabeled as parent-profit first disclosure.')
    json_write(NORMAL/'intake_report.json',report)
    json_write(NORMAL/'documentation_snapshot.json',docs)
    return tables,report

def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--check-only',action='store_true');args=parser.parse_args()
    _,report=ingest();print(json.dumps({k:v for k,v in report.items() if k!='validation_problems'},ensure_ascii=False,indent=2))
    if report['missing_tables'] and not args.check_only:raise SystemExit(2)

if __name__=='__main__':main()
