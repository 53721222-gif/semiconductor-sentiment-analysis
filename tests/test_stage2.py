"""Time alignment, conservative accounting semantics, isolation and matched sampling."""
import json
import sys
import tempfile
import unittest
import shutil
import subprocess
from pathlib import Path
from unittest.mock import patch
import numpy as np
import pandas as pd
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from build_panel import build_panel
from build_earnings_miss import compute_misses
from build_samples_abc import select_pairs,attach_industries
import ingest_csmar as ingest
import prepare_samples_v2 as samples
from pipeline_v2 import json_write,csv_write

CONFIG=json.loads((Path(__file__).resolve().parents[1]/'config/stage2.json').read_text())

class Stage2Tests(unittest.TestCase):
    def test_suspension_endpoint_all_benchmarks_align_and_next_day_event(self):
        dates=pd.bdate_range('2024-01-01',periods=75)
        reports=pd.DataFrame([dict(report_id='R',stock_code='000001',publish_date='2024-01-05',available_date='2024-01-05')])
        price=pd.DataFrame(dict(stock_code='000001',trade_date=dates,close=100+np.arange(75,dtype=float)))
        # t0 is Jan 8 (index 5); h20 planned index25 is suspended.
        price=price[price.index!=25]
        ix=pd.concat([pd.DataFrame(dict(index_code=code,trade_date=dates,close=base+np.arange(75,dtype=float)))
                      for code,base in [('931865',200),('000300',300),('801081',400)]],ignore_index=True)
        row=build_panel(reports,price,ix).iloc[0]
        self.assertEqual(row.t0_date,'2024-01-08');self.assertEqual(row.t20_delay,1)
        self.assertAlmostEqual(row.ind_ret_20,(200+26)/(200+5)-1)
        self.assertAlmostEqual(row.alpha_20,126/105-1-((226/205)-1))
        for p in ('ind_ret','mkt_ret','sw_ret'):self.assertEqual(row[p+'_20_end_date'],row.t20_date)

    def accounting_fixture(self):
        report=dict(report_id='R',document_group_id='G',stock_code='000001',available_date='2023-11-01',
                    publish_date='2023-11-01',institution='测试证券')
        common=dict(stock_code='000001',period_end='2023-12-31',metric='net_profit_parent',unit='CNY',currency='CNY',basis='consolidated')
        forecast=dict(common,report_id='R',report_date='2023-11-01',institution='测试证券',value=-10000000)
        actual=dict(common,publish_date='2024-03-01',first_release_confirmed=True,value=-12000000)
        tables=dict(forecast=[forecast],income=[actual],releases=[dict(stock_code='000001',period_end='2023-12-31',publish_date='2024-03-01')])
        return report,tables

    def test_negative_forecast_and_strict_same_metric_first_release(self):
        report,tables=self.accounting_fixture()
        r=compute_misses([report],tables,CONFIG)[0]
        self.assertEqual(r['status'],'ok');self.assertEqual(r['surprise_pct'],-.2)
        tables['forecast'][0]['metric']='net_profit_unspecified'
        self.assertEqual(compute_misses([report],tables,CONFIG)[0]['status'],'forecast_semantics_unverified')
        tables['forecast'][0]['metric']='net_profit_parent';tables['income'][0]['publish_date']='2025-03-01'
        self.assertEqual(compute_misses([report],tables,CONFIG)[0]['status'],'first_actual_value_unverified')

    def test_already_disclosed_actual_not_future_and_zero_forecast(self):
        report,tables=self.accounting_fixture()
        tables['releases'][0]['publish_date']='2023-10-30'
        self.assertNotEqual(compute_misses([report],tables,CONFIG)[0]['status'],'ok')
        report,tables=self.accounting_fixture();tables['forecast'][0]['value']=0
        r=compute_misses([report],tables,CONFIG)[0]
        self.assertEqual(r['status'],'near_zero_forecast');self.assertEqual(r['surprise_pct'],'')

    def test_ambiguous_report_key_rejected(self):
        report,tables=self.accounting_fixture();tables['forecast'][0].pop('report_id')
        another=dict(report,report_id='R2',document_group_id='G2')
        self.assertEqual(compute_misses([report,another],tables,CONFIG)[0]['status'],'ambiguous_report_match')

    def test_matching_tiers_fixed_thresholds_and_cutoff(self):
        calendar=pd.bdate_range('2023-01-01','2025-12-31')
        common=dict(status='ok',available_date='2024-01-05',actual_first_disclosure_date='2024-03-10',
             t20_date='2024-02-05',maintained_positive=True,previously_exposed=False,
             industry_status='historical_verified',report_type_actual='财报点评',period_end='2023-12-31',
             actual_lead_days=60,total_cjk=2000,sw_l2='801081',sw_l3='L3')
        case=dict(common,report_id='case',document_group_id='case',stock_code='1',alpha_20=-.15,surprise_pct=-.2)
        ctrl=dict(common,report_id='ctrl',document_group_id='ctrl',stock_code='2',alpha_20=0,surprise_pct=0,
                  available_date='2024-01-29',actual_lead_days=40,sw_l3='OTHER')
        pairs,summary=select_pairs([case,ctrl],calendar,CONFIG)
        self.assertEqual(len(pairs),1);self.assertEqual(pairs[0][2],2)
        ctrl['surprise_pct']=-.051
        self.assertEqual(len(select_pairs([case,ctrl],calendar,CONFIG)[0]),0)
        ctrl['surprise_pct']=0;case['actual_first_disclosure_date']='2024-07-01'
        self.assertEqual(len(select_pairs([case,ctrl],calendar,CONFIG)[0]),0)

    def test_b_reservation_outcome_free_stable_and_no_legacy(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(samples,'SAMPLES',Path(tmp)):
            pool=[]
            for year in ('2023','2024','2025'):
                for i in range(60):pool.append(dict(report_id=year+str(i),document_group_id=year+str(i),available_date=year+'-01-01',
                    rating='买入',report_type_actual='财报点评',total_cjk='2000',legacy_calibration=i==0,previously_exposed=False))
            a=samples.reserve_b(pool,CONFIG);b=samples.reserve_b(list(reversed(pool)),CONFIG)
            self.assertEqual({r['report_id'] for r in a},{r['report_id'] for r in b});self.assertEqual(len(a),120)
            self.assertTrue(all(not samples.boolval(r['legacy_calibration']) for r in a))
            self.assertTrue(all(0<float(r['inclusion_probability'])<=1 for r in a))

    def test_complete_blinding_no_cross_block_history_deletion(self):
        with tempfile.TemporaryDirectory() as tmp:
            source=Path(tmp)/'pages.json'
            json_write(source,dict(pages=[dict(page_id='P001',page_kind='body',blocks=[
                dict(block_id='B001',bbox=[0,0,1,1],text='测试\n公司2024年01月05日 买入（维持）'),
                dict(block_id='B002',bbox=[0,0,1,1],text='历史推荐和目标定价'),
                dict(block_id='B003',bbox=[0,0,1,1],text='股东拟增持，订单承压。'*2000)])]))
            row=dict(pages_path=str(source),stock_name='测试公司',stock_code='000001')
            passages,audit=samples.blind_document(row);body=''.join(p['text'] for p in passages)
            self.assertNotIn('测试公司',body);self.assertNotIn('2024年01月05日',body)
            self.assertIn('订单承压',body);self.assertIn('股东拟增持',body);self.assertGreater(len(body),12000)
            self.assertEqual(len(audit),3)

    def test_csmar_autodetect_five_tables_and_documentation(self):
        with tempfile.TemporaryDirectory() as tmp:
            external=Path(tmp)/'external';external.mkdir();normal=Path(tmp)/'normal'
            common=dict(stock_code='000001',period_end='2023-12-31',metric='net_profit_parent',unit='CNY',currency='CNY',basis='consolidated')
            csv_write(external/'analyst_forecasts.csv',[dict(common,report_date='2023-11-01',institution='测试证券',value=10000000)])
            csv_write(external/'income_first_release.csv',[dict(common,publish_date='2024-03-01',first_release_confirmed=True,value=9000000)])
            csv_write(external/'earnings_release_dates.csv',[dict(stock_code='000001',period_end='2023-12-31',publish_date='2024-03-01')])
            csv_write(external/'industry_history.csv',[dict(stock_code='000001',start_date='2021-01-01',industry_standard='申万2021',sw_l2='801081',sw_l3='850811')])
            csv_write(external/'industry_dictionary.csv',[dict(industry_code='850811',industry_level='3',industry_name='设计',parent_id='801081')])
            (external/'字段说明.md').write_text('单位 CNY = 人民币元；metric net_profit_parent 为归母净利润，basis consolidated 为合并。')
            with patch.object(ingest,'EXTERNAL',external),patch.object(ingest,'NORMAL',normal):tables,report=ingest.ingest()
            self.assertEqual(report['missing_tables'],[]);self.assertIn('字段说明.md',report['documentation_files'])
            self.assertEqual(tables['forecast'][0]['value'],10000000)
            joined=attach_industries([dict(stock_code='000001',available_date='2023-11-01')],tables)
            self.assertEqual(joined[0]['sw_l3'],'850811')

    def test_risk_on_appendix_page_is_retained_before_legal_heading(self):
        with tempfile.TemporaryDirectory() as tmp:
            source=Path(tmp)/'pages.json'
            json_write(source,dict(pages=[dict(page_id='P009',page_kind='appendix',blocks=[
                dict(block_id='B001',bbox=[0,0,1,1],text='风险提示：订单确认延期。\n法律声明：本报告仅供参考。'),
                dict(block_id='B002',bbox=[0,0,1,1],text='产能利用率仍可能承压。')])]))
            passages,_=samples.blind_document(dict(pages_path=str(source),stock_name='测试公司',stock_code='000001'))
            body=''.join(r['text'] for r in passages)
            self.assertIn('订单确认延期',body);self.assertIn('产能利用率仍可能承压',body);self.assertNotIn('法律声明',body)

    def test_stage2b_end_to_end_in_isolated_synthetic_project(self):
        from pipeline_v2 import digest
        from zipfile import ZipFile
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);src=root/'src';src.mkdir();(root/'config').mkdir()
            real=Path(__file__).resolve().parents[1]
            for name in ('config.py','pipeline_v2.py','make_annotation_pilot.py','prepare_samples_v2.py','ingest_csmar.py','csmar_native.py','build_earnings_miss.py','build_samples_abc.py','freeze_scoring.py','stage3_io.py'):
                shutil.copyfile(real/'src'/name,src/name)
            config=dict(CONFIG,b_per_year=1,b_target=2);json_write(root/'config/stage2.json',config)
            v2=root/'data/processed/v2';(v2/'pages').mkdir(parents=True);external=root/'data/external/csmar';external.mkdir(parents=True)
            rows=[]
            for i in range(4):
                rid=f'R{i}';year=2023 if i<3 else 2025
                row=dict(report_id=rid,document_group_id=f'G{i}',stock_code=f'{i+1:06d}',stock_name=f'样本企业{i}',institution='测试证券',analyst='',
                    publish_date=f'{year}-11-01',available_date=f'{year}-11-01',rating='买入',rating_value=3,last_rating='买入',report_type_actual='财报点评',
                    n_pages=1,n_chars=2000,total_cjk=2000,effective_body_pages=1,maintained_positive=True,legacy_calibration=False,previously_exposed=False,
                    pages_path=f'data/processed/v2/pages/{rid}.json',source_pdf_sha256='synthetic',quality_status='qualified',is_representative=True)
                rows.append(row)
                json_write(root/row['pages_path'],dict(pages=[dict(page_id='P001',page_kind='body',text='订单承压。',blocks=[dict(block_id='B001',bbox=[0,0,1,1],text='订单承压。')])]))
            reserved=min(rows[:3],key=lambda r:digest([42,'B',r['document_group_id']]))['report_id']
            case=next(r['report_id'] for r in rows[:3] if r['report_id']!=reserved)
            csv_write(v2/'qualified_reports.csv',rows);csv_write(v2/'report_metadata.csv',rows)
            csv_write(root/'data/processed/stock_prices.csv',[dict(stock_code=r['stock_code'],trade_date='2023-01-02') for r in rows])
            csv_write(root/'data/processed/industry_index.csv',[dict(index_code='931865',trade_date=d.date().isoformat()) for d in pd.bdate_range('2023-01-01','2026-06-30')])
            csv_write(v2/'alpha_panel.csv',[dict(report_id=r['report_id'],alpha_20=-.15 if r['report_id']==case else 0,
                         t20_date=r['available_date'][:4]+'-12-01',t0_date=r['available_date'][:4]+'-11-02') for r in rows])
            forecast=[];actual=[];release=[]
            for r in rows:
                year=r['available_date'][:4];common=dict(stock_code=r['stock_code'],period_end=year+'-12-31',metric='net_profit_parent',unit='CNY',currency='CNY',basis='consolidated')
                forecast.append(dict(common,report_id=r['report_id'],report_date=r['available_date'],institution='测试证券',value=10000000))
                actual.append(dict(common,publish_date=str(int(year)+1)+'-03-01',first_release_confirmed=True,value=8000000 if r['report_id']==case else 10000000))
                release.append(dict(stock_code=r['stock_code'],period_end=year+'-12-31',publish_date=str(int(year)+1)+'-03-01'))
            for name,data in [('analyst_forecasts',forecast),('income_first_release',actual),('earnings_release_dates',release)]:csv_write(external/(name+'.csv'),data)
            csv_write(external/'industry_history.csv',[dict(stock_code=r['stock_code'],start_date='2021-01-01',industry_standard='申万2021',sw_l2='801081',sw_l3='850811') for r in rows])
            csv_write(external/'industry_dictionary.csv',[dict(industry_code='850811',industry_level=3,parent_id='801081',industry_name='设计',industry_standard='申万2021')])
            result=subprocess.run([sys.executable,str(src/'build_samples_abc.py')],cwd=root,capture_output=True,text=True)
            self.assertEqual(result.returncode,0,result.stdout+result.stderr)
            summary=json.loads((v2/'samples/ABC_summary.json').read_text());self.assertEqual(summary['actual_pairs'],1)
            self.assertEqual(summary['a_b_group_overlap'],0);self.assertFalse(summary['c_outcomes_joined'])
            with ZipFile(v2/'samples/A_blind.zip') as z:self.assertEqual(sorted(z.namelist()),['A001.txt','A002.txt','annotation_sheet.csv'])
            denied=subprocess.run([sys.executable,str(src/'build_samples_abc.py'),'--join-c-outcomes'],cwd=root,capture_output=True,text=True)
            self.assertNotEqual(denied.returncode,0);self.assertIn('scoring_lock',denied.stderr)

if __name__=='__main__':unittest.main()
