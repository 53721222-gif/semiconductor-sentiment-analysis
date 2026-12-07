"""Freeze v1.1.1 development rules without mutating cached rules_hash.

Requires `full` on set A to be 100% ok and all control/ablation groups to have
zero missing_cache / not_attempted records (allowing genuine invalid_output).
"""
import json
from llm_client import settings
from run_llm_eval_v2 import run
from scoring_data_v2 import EXPS, OUT, VERSION, rules, write_json


def main():
    meta_full = OUT / VERSION / "scores" / "A" / "full" / "run.json"
    if not meta_full.exists():
        raise ValueError("缺少 A full 运行记录")
    params = settings(json.loads(meta_full.read_text())["parameters"], None, None)
    signature = rules(params)
    lockpath = OUT / "development_freeze.json"
    if lockpath.exists() and json.loads(lockpath.read_text()) != signature:
        raise ValueError("已有不同的冻结版本，请先归档旧冻结文件")
    for name in EXPS:
        metadata = OUT / VERSION / "scores" / "A" / name / "run.json"
        if not metadata.exists() or json.loads(metadata.read_text())["parameters"] != params:
            raise ValueError(f"A {name} 缺少当前模型的完整运行记录")
        ok_all = run("A", name, workers=2, offline=True)
        summary = json.loads((OUT / VERSION / "scores" / "A" / name / "offline_summary.json").read_text())
        if name == "full" and not ok_all:
            raise ValueError(f"A {name} 未全部 ok，无法冻结")
        if summary.get("missing_report_ids") or summary.get("statuses", {}).get("not_attempted"):
            raise ValueError(f"A {name} 存在未缓存样本，无法冻结")
    write_json(lockpath, signature)
    print("Frozen:", lockpath)


if __name__ == "__main__":
    main()
