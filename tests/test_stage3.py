"""Local regression checks. Handwritten validator inputs are never recorded as API runs."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from prepare_llm_inputs import view_for
from run_llm_eval import PROMPTS, cache_history
from stage3_io import DIMS, canonical, digest, select
from verify_outputs import verify


class Stage3Regression(unittest.TestCase):
    def test_dev_split_excludes_candidates_before_limit(self):
        from stage3_io import candidate_ids
        blocked = candidate_ids()
        permitted = {"dev-one", "dev-two", "dev-three"}
        self.assertEqual(set(select(blocked | permitted, "dev", 3)), permitted)

    def test_long_document_and_leak_filters(self):
        raw = ("订单交付按计划完成。" * 180 + "\n\n" +
               "买进(Buy)区间操作，目标价123元，收市价98元，归母净利润预测下调。" +
               "\n\n风险提示：核心产品认证延迟导致量产推迟。")
        view, types, _ = view_for(raw, "测试公司", 1500)
        body = canonical(view)
        self.assertIn("核心产品认证延迟", body)
        self.assertIn("净利润预测下调", body)
        self.assertTrue(all(word not in body for word in ["123元", "98元", "买进", "区间操作"]))
        self.assertLessEqual(len(canonical(dict(view, sections=types))), 1500)

    def test_guideline_vector_and_bad_evidence(self):
        schema = json.loads((PROMPTS / "evidence.schema.json").read_text())
        passages = [{"paragraph_id":"P005","text":"本期下调未来两年预测。"}]
        # Manual rubric boundary vector, independent of any model.
        data = {dim:{"score":1, "evidence":[]} for dim in DIMS}
        data["D5"] = dict(score=5, evidence=[dict(paragraph_id="P005", quote="下调未来两年预测")])
        good = verify(canonical(data), schema, passages)
        self.assertEqual((good["valid"], good["HCS"], good["warning"]), (True, 20, 1))
        data["D5"]["evidence"][0]["paragraph_id"] = "P006"
        bad = verify(canonical(data), schema, passages)
        self.assertTrue(bad["schema_valid"])
        self.assertFalse(bad["valid"])
        self.assertNotIn("HCS", bad)
        for invalid in ['{}', '{"D1":1,"D1":2}', 'null', '', '[]']:
            self.assertFalse(verify(invalid, schema, passages)["valid"])
        data["D1"]["score"] = True
        self.assertFalse(verify(canonical(data), schema, passages)["schema_valid"])

    def test_recover_interrupted_jsonl_append(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "journal.jsonl"
            identity = {"test":"journal integrity"}
            key = digest(identity)
            line = (canonical({"identity":identity,"key":key}) + "\n").encode()
            path.write_bytes(line + b'{"unfinished"')
            self.assertEqual(len(cache_history(path, False)[key]), 1)
            self.assertGreater(path.stat().st_size, len(line))
            self.assertEqual(len(cache_history(path, True)[key]), 1)
            self.assertEqual(path.read_bytes(), line)


if __name__ == "__main__":
    unittest.main()
