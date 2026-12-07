"""Synthetic fixtures only. No real C outcome file is opened."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from contextlib import ExitStack

import numpy as np
import pandas as pd

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"src"))
import freeze_scoring as fs
import analyze_stage4_empirical as emp
import make_paper_figures as figures


class OfflineStage4(unittest.TestCase):
    def test_full_pipeline(self):
        rng=np.random.default_rng(42)
        with tempfile.TemporaryDirectory() as temp, ExitStack() as stack:
            root=Path(temp); s=root/"samples"; r=root/"restricted"
            s.mkdir();r.mkdir()
            for module,attrs in [(fs,dict(SAMPLES=s,RESTRICTED=r,PROJECT_DIR=root,LOCK=s/"lock",PANEL=s/"panel",RECEIPT=s/"receipt")),
                                 (emp,dict(ROOT=root,TABLES=root/"tables",PANEL=s/"panel",LOCK=s/"lock",RECEIPT=s/"receipt")),
                                 (figures,dict(ROOT=root,TABLES=root/"tables",DEST=root/"plots"))]:
                stack.enter_context(patch.multiple(module,**attrs))
            rows=[]; outcomes=[]; base=[]; docs=[]
            for i in range(96):
                rid=f"mock{i}"; ps=[{"paragraph_id":"P01","text":rid}]; h=fs.digest(ps)
                docs.append(dict(report_id=rid,input_hash=h,passages=ps))
                ds=[1]*5 if i%4==0 else [1+i%5,1+(i//3)%4,1,1,1]
                hcs=5*(sum(ds)-5)
                row=dict(report_id=rid,input_hash=h,group="full",status="ok",score=hcs,HCS=hcs,warning=int(max(ds)>=3),
                         **dict(zip(fs.DIMS,ds)),elapsed_s=1,attempts=1,prompt_tokens=100,completion_tokens=20,total_tokens_est=120)
                if i==0:
                    row.update(status="invalid_output",**{k:np.nan for k in ["warning","HCS","score",*fs.DIMS]})
                rows.append(row)
                date=["2023-01-10","2024-06-25","2025-01-20"][i%3]
                dt=pd.Timestamp(date)
                outcome=dict(report_id=rid,stock_code=str(100+i%13),available_date=date,sw_l3=str(i%2),rating="买入",
                             maintained_positive=True,strict_oos_eligible=i%3==2,role="C_prediction" if i!=2 else "A_calibration",
                             status="ok",first_release_confirmed=True,forecast_date=date,forecast_value=12,period_end=date[:4]+"-12-31",
                             forecast_match_method="unique_issuer_report_date_institution",actual_first_disclosure_date=str(int(date[:4])+1)+"-03-10",
                             surprise_pct=float(rng.normal()))
                for horizon in [5,20,60]:
                    outcome[f"alpha_{horizon}"]=rng.normal()/10
                    outcome[f"t{horizon}_date"]=(dt+pd.Timedelta(days=horizon+2)).date().isoformat()
                    outcome[f"ind_ret_{horizon}_start_date"]=(dt+pd.Timedelta(days=1)).date().isoformat()
                outcomes.append(outcome)
                for name in ["b0_rating","b1_dictionary"]:
                    base.append(dict(report_id=rid,input_hash=h,group=name,score=i%2,status="ok"))
            (s/"C_scoring_inputs.jsonl").write_text("\n".join(map(json.dumps,docs)))
            src=root/"results.csv"; rules=root/"rules.json"; rules.write_text("{}")
            (root/"run.json").write_text(json.dumps(dict(dataset="C",group="full",rules_hash=fs.request_digest({}))))
            pd.DataFrame(rows).to_csv(src,index=False)
            with self.assertRaisesRegex(ValueError,"scoring_lock"):fs.join_outcomes()
            fs.freeze(src,rules);fs.freeze(src,rules)
            self.assertEqual(fs.verified_lock()["failed_report_ids"],["mock0"])
            pd.DataFrame(outcomes).to_csv(r/"C_outcomes.csv",index=False)
            fs.join_outcomes()
            (root/"baselines").mkdir();pd.DataFrame(base).to_csv(root/"baselines/C.csv",index=False)
            with patch.object(sys,"argv",["stage4","--offline"]):emp.main()
            coverage=pd.read_csv(root/"tables/coverage.csv").set_index("sample")
            self.assertEqual(coverage.loc["all","ok"],95)
            self.assertEqual(coverage.loc["strict_oos","ok"],31)
            self.assertEqual(coverage.loc["development","alpha_60"],31)
            means=pd.read_csv(root/"tables/means.csv",dtype={"level":str});figures.setup()
            figures.fig_alpha(means);figures.fig_bands(means)
            figures.fig_year(pd.read_csv(root/"tables/group_tests.csv",dtype={"level":str}))
            self.assertEqual(len(list((root/"plots").glob("*.png"))),3)
            bad=pd.DataFrame(rows);bad.loc[0,"HCS"]=0
            with self.assertRaisesRegex(ValueError,"empty predictions"):fs.validate(bad,s/"C_scoring_inputs.jsonl")
            with self.assertRaisesRegex(ValueError,"exactly once"):fs.validate(bad.iloc[1:],s/"C_scoring_inputs.jsonl")
            bad.loc[0,"status"]="missing_cache"
            with self.assertRaisesRegex(ValueError,"completed"):fs.validate(bad,s/"C_scoring_inputs.jsonl")
