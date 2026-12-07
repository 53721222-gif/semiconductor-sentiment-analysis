"""Isolated fixtures for the v2 experiment and replay protocol."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pandas as pd

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"src"))
import run_llm_eval_v2 as engine
from evaluate_text_v2 import metrics
from scoring_data_v2 import passages
from verify_outputs import verify


class Stage3V2(unittest.TestCase):
    def test_experiments_and_quote_binding(self):
        spec, schema, full = engine.condition("full")
        self.assertTrue(spec["sections"])
        self.assertIn("已出现恢复迹象",full)
        self.assertNotIn("构造负样例",engine.condition("ablation_no_antinoisy")[2])
        self.assertFalse(engine.condition("ablation_no_section")[0]["sections"])
        scores = {f"D{i}":{"score":1,"evidence":[]} for i in range(1,6)}
        scores["D2"] = {"score":3,"evidence":[dict(paragraph_id="P0010",quote="毛利率承压")]}
        source=[dict(paragraph_id="P0010",text="竞争使毛利率承压。")]
        args = json.dumps(scores),schema
        check=verify(*args,source)
        self.assertEqual((check["HCS"],check["warning"]),(10,1))
        self.assertFalse(verify(*args,[dict(source[0],paragraph_id="P0011")])["valid"])

    def test_tail_coverage(self):
        ps = [dict(paragraph_id="P0001",text="公司研发投入增长。"*30),
              dict(paragraph_id="P0002",text="风险提示：公司核心客户砍单。")]
        self.assertIn("P0002",{p["paragraph_id"] for p in passages(ps,True,48)})
        self.assertNotIn("P0002",{p["paragraph_id"] for p in passages(ps,False,48)})

    def test_forecast_and_mixed_market_cells(self):
        raw = [dict(paragraph_id="P0001",text="盈利预测与〔评级字段隐去〕：调整FY+0-FY+1"),
               dict(paragraph_id="P0002",text="最新每股收益1.45 1.91原先预测1.47 1.73股息率0.25%"),
               dict(paragraph_id="P0003",text="目标价：99元，营业收入预计下调。")]
        full = passages(raw,True)
        flat = [p["text"] for p in full]
        self.assertEqual(flat,[p["text"] for p in passages(raw,False)])
        self.assertIn("最新每股收益1.45 1.91原先预测1.47 1.73",flat)
        self.assertIn("FY+0-FY+1","".join(flat))
        self.assertNotIn("99","".join(flat))
        self.assertNotIn("0.25","".join(flat))

    def test_ipw_and_abstention(self):
        f=pd.DataFrame(dict(status=["ok","ok","missing_rating"],gold=[1,0,1],warning=[1,1,None],w=[2,1,2]))
        for i in range(1,6):
            f[f"D{i}"]=None
        result=metrics(f,"w")
        self.assertAlmostEqual(result["coverage"],.6)
        self.assertAlmostEqual(result["precision"],2/3)
        self.assertAlmostEqual(result["f1"],.8)

    def test_replay_cached_and_missing(self):
        raw=[dict(paragraph_id="P0001",text="公司本期经营表现稳定。")]
        fixture=json.dumps({f"D{i}":{"score":1} for i in range(1,6)})
        with tempfile.TemporaryDirectory() as tmp, patch.object(engine,"OUT",Path(tmp)), patch.object(
            engine,"documents",return_value=[("fixture","synthetic_hash",raw)]), patch.object(
            engine,"complete",return_value=dict(content=fixture,http_status=200,elapsed_s=.1,usage={},raw_response=fixture)) as call, patch.dict(os.environ,LLM_API_KEY="fixture"):
            args = ("A","b2_zero_shot")
            self.assertFalse(engine.run(*args,limit=1,offline=True))
            self.assertTrue(engine.run(*args,limit=1))
            self.assertTrue(engine.run(*args,limit=1,offline=True))
            self.assertTrue(engine.run(*args,limit=1))
            self.assertEqual(call.call_count,1)
            with self.assertRaises(ValueError):
                engine.run("B","full",offline=True)
