"""B0 rating and B1 dictionary baselines on the same report roster."""
import argparse
import csv
import json
import re

from config import PROJECT_DIR, RAW_DIR
from stage3_io import OUTPUT_DIR, RESULT_FIELDS, load_inputs, sample_args, scope, write_csv

# Ordinal caution from explicit recommendation. Missing ratings abstain.
B0 = {"买入": 0, "增持": 1, "持有": 2, "中性": 2, "减持": 3, "卖出": 4}


def main():
    args = sample_args(argparse.ArgumentParser(description=__doc__)).parse_args()
    data = load_inputs(args.split, args.limit)
    with (RAW_DIR / "reports_metadata.csv").open(encoding="utf-8-sig", newline="") as f:
        ratings = {r["report_id"]: r["rating"] for r in csv.DictReader(f)}
    cfg = json.loads((PROJECT_DIR / "config/negative_terms.json").read_text(encoding="utf-8"))
    terms = cfg["terms"]
    if not terms or not all(terms) or len(terms) != len(set(terms)):
        raise ValueError("词典需要非空且唯一的词条")
    pattern = re.compile("|".join(map(re.escape, sorted(terms, key=len, reverse=True))))
    rows = []
    for r in data:
        base = dict(report_id=r["report_id"], input_hash=r["input_hash"])
        score = B0.get(ratings[r["report_id"]])
        rows.append(dict(base, group="b0_rating", status="ok" if score is not None else "missing_rating",
                         score=score, warning=int(score >= 2) if score is not None else None))
        passages = [p["text"] for p in r["view"]["passages"]]
        length = sum(len(re.sub(r"\s", "", t)) for t in passages)
        hits = sum(len(pattern.findall(t)) for t in passages)
        density = 1000 * hits / length if length else None
        rows.append(dict(base, group="b1_dictionary", status="ok" if length else "empty_input",
                         score=density, warning=int(density >= cfg["threshold_per_1000"]) if length else None,
                         hits=hits, chars=length))
    path = OUTPUT_DIR / ("baselines-" + scope(args.split, args.limit) + ".csv")
    write_csv(path, RESULT_FIELDS + ["hits", "chars"], rows)
    print(f"{path.name}: {len(rows)} rows")


if __name__ == "__main__":
    main()
