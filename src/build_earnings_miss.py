"""Point-in-time, same-report/fiscal-period parent-profit forecast versus first actual."""
from __future__ import annotations
from collections import defaultdict,Counter
from datetime import date
import math
import re
from pipeline_v2 import *

def institution_key(s):return re.sub(r'股份有限公司|有限责任公司|有限公司|证券研究所|研究院|\s','',str(s))
def truth(v):return str(v).lower() in ('true','1','yes','是')
def days(a,b):return (date.fromisoformat(a)-date.fromisoformat(b)).days
def valid_metric(r):
    return r.get('metric')=='net_profit_parent' and r.get('unit')=='CNY' and r.get('currency') in ('CNY','人民币','RMB') and r.get('basis')=='consolidated'
def finite(v):
    try:return math.isfinite(float(v))
    except (ValueError,TypeError):return False

def compute_misses(reports,tables,config):
    releases=defaultdict(list);actuals=defaultdict(list);bycode=defaultdict(list)
    for r in tables['releases']:
        if r.get('period_end') and r.get('publish_date'):releases[(r['stock_code'],r['period_end'])].append(r['publish_date'])
    for r in tables['income']:actuals[(r['stock_code'],r.get('period_end',''))].append(r)
    for r in tables['forecast']:bycode[r['stock_code']].append(r)
    # A report without a shared ID may match by exact issuer/date/institution only
    # when the report key resolves to one document group in the original universe.
    keygroups=defaultdict(set)
    for r in reports:
        for d in {r.get('publish_date',''),r.get('pdf_date',''),r.get('available_date','')}:
            for inst in {r.get('institution',''),r.get('org_full_name',''),r.get('ft_report_institution','')}:
                if d and inst:keygroups[(r['stock_code'],d,institution_key(inst))].add(r['document_group_id'])
    out=[]
    for report in reports:
        rid=report['report_id'];available=report['available_date'];candidates=[];ambiguous=False
        dates={report.get('publish_date'),report.get('pdf_date'),available}
        for forecast in bycode.get(report['stock_code'],[]):
            fd=forecast.get('report_date','')
            if not fd or fd>available or not forecast.get('period_end','').endswith('-12-31'):continue
            fid=forecast.get('report_id','')
            shared_id=fid==rid
            exact_key=(forecast['stock_code'],fd,institution_key(forecast.get('institution','')))
            instkeys={institution_key(report.get(k,'')) for k in ('institution','org_full_name','ft_report_institution') if report.get(k)}
            fallback=fd in dates and exact_key[2] and exact_key[2] in instkeys
            if not shared_id and not fallback:continue
            if not shared_id and len(keygroups.get(exact_key,set()))!=1:ambiguous=True;continue
            candidates.append(forecast)
        base=dict(report_id=rid,document_group_id=report['document_group_id'],stock_code=report['stock_code'],
                  available_date=available,status='ambiguous_report_match' if ambiguous else 'no_same_report_forecast',
                  surprise_abs='',surprise_pct='',actual_first_disclosure_date='',forecast_value='',actual_value='')
        source_ids={f.get('source_report_id') for f in candidates if f.get('source_report_id')}
        if len(source_ids)>1 and report.get('pdf_date'):
            exact_pdf=[f for f in candidates if f.get('report_date')==report['pdf_date']]
            if exact_pdf:candidates=exact_pdf;source_ids={f.get('source_report_id') for f in candidates if f.get('source_report_id')}
        if len(source_ids)>1:
            base['status']='ambiguous_csmar_report_match';out.append(base);continue
        chosen=False
        for period in sorted({r['period_end'] for r in candidates}):
            key=(report['stock_code'],period);release_dates=releases.get(key,[])
            first=min(release_dates) if release_dates else ''
            if first and first<=available:continue # Already public; never call this future realization.
            fs=[r for r in candidates if r['period_end']==period]
            verified=[r for r in fs if valid_metric(r) and finite(r.get('value'))]
            base.update(period_end=period,metric='net_profit_parent',currency='CNY',basis='consolidated')
            if not verified:
                base['status']='missing_forecast_parent_profit' if fs and all(valid_metric(r) for r in fs) else 'forecast_semantics_unverified'
                break
            values={float(r['value']) for r in verified}
            if len(values)!=1:base['status']='conflicting_same_report_forecasts';break
            forecast=sorted(verified,key=lambda r:(r['report_date'],r.get('source_file',''),int(r.get('source_row',0))))[-1]
            F=float(forecast['value']);base.update(forecast_value=F,forecast_date=forecast['report_date'],
                forecast_source=forecast.get('source_file'),forecast_source_row=forecast.get('source_row'),
                forecast_source_report_id=forecast.get('source_report_id',''),
                forecast_match_method='shared_report_id' if forecast.get('report_id')==rid else 'unique_issuer_report_date_institution')
            if not first:base['status']='missing_first_release_date';break
            base['actual_first_disclosure_date']=first
            if days(first,available)>config['max_actual_lead_days']:base['status']='actual_beyond_450_days';break
            aa=[a for a in actuals.get(key,[]) if valid_metric(a) and finite(a.get('value')) and
                truth(a.get('first_release_confirmed')) and (not a.get('publish_date') or a['publish_date']==first)]
            if not aa:base['status']='first_actual_value_unverified';break
            av={float(a['value']) for a in aa}
            if len(av)!=1:base['status']='conflicting_first_actual_values';break
            A=av.pop();base.update(actual_value=A,surprise_abs=A-F,
                                  actual_lead_days=days(first,available),actual_source=aa[0].get('source_file'),
                                  actual_source_row=aa[0].get('source_row'),first_release_confirmed=True)
            if abs(F)<config['min_abs_forecast']:base['status']='near_zero_forecast';break
            base.update(surprise_pct=(A-F)/abs(F),status='ok');chosen=True;break
        out.append(base)
    return out

def main():
    from ingest_csmar import ingest
    tables,report=ingest()
    if report['missing_tables']:raise SystemExit('Missing CSMAR tables; see v2/csmar/intake_report.json')
    config=__import__('json').loads((PROJECT_DIR/'config/stage2.json').read_text())
    rows=compute_misses(csv_read(V2/'report_metadata.csv'),tables,config)
    csv_write(V2/'earnings_miss.csv',rows)
    json_write(V2/'earnings_summary.json',dict(statuses=dict(Counter(r['status'] for r in rows))))

if __name__=='__main__':main()
