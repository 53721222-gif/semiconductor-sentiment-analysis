"""Read v2 blind sources, preserve original paragraph IDs and C freeze hashes."""
import json
import re

from pathlib import Path

from config import PROJECT_DIR
from pipeline_v2 import digest as source_hash
from prepare_llm_inputs import classify, forbidden, MARKET, LEGAL
from stage3_io import atomic_file, digest

V2 = PROJECT_DIR / "data/processed/v2"
SAMPLES = V2 / "samples"
OUT = PROJECT_DIR / "results/v2"
VERSION = "v1.1.1"
PROMPTS = PROJECT_DIR / "prompts" / VERSION
BUDGET = 12000
EXPS = tuple(json.loads((PROMPTS / "experiments.json").read_text())["groups"])


def documents(dataset):
    if dataset == "C":
        with (SAMPLES / "C_scoring_inputs.jsonl").open() as f:
            for line in f:
                r = json.loads(line)
                if source_hash(r["passages"]) != r["input_hash"]:
                    raise ValueError("C input hash mismatch: " + r["report_id"])
                yield r["report_id"], r["input_hash"], r["passages"]
    else:
        for path in sorted((SAMPLES / (dataset + "_blind")).glob("*.txt")):
            ps = []
            for line in path.read_text().splitlines():
                if line.strip():
                    pid, text = line.split(maxsplit=1)
                    if not re.fullmatch(r"P\d+", pid):
                        raise ValueError(path.name)
                    ps.append(dict(paragraph_id=pid, text=text))
            yield path.stem, source_hash(ps), ps


# Split mixed market/earnings blocks only at identifiable boundaries. Each emitted
# fragment remains contiguous in its original blind paragraph for quote validation.
MASK = re.compile(r"〔评级[^〕]*〕")
FINANCIAL = re.compile(r"盈利预测|(?:原先|原值|原预测)|每股收益|营业收入|归母净利润|毛利率|EPS|FY[+-]\d", re.I)
BOUNDARY = re.compile(r"(?<=[。；;！？，])|(?<=,)(?!\d{3}(?:\D|$))")
RISK_LIST = re.compile(r"风险提示|风险因素|不及预期|可能.{0,12}风险")
NUMERIC = re.compile(r"[\s\d%().,+/—%％−-]+$")


def clean_fragments(text, table_context):
    if not forbidden(text) and not MASK.search(text):
        if not NUMERIC.fullmatch(text) or table_context:
            yield text
        return
    # Remove already masked rating placeholders without consuming adjacent prose.
    for source in MASK.split(text):
        for piece in BOUNDARY.split(source):
            if not piece.strip():
                continue
            hit = forbidden(piece)
            if not hit:
                if re.search(r"[\u4e00-\u9fff]{2,}|EPS|FY[+-]\d",piece,re.I) and not re.match(r"^\s*[\d.]+\s*(?:元|港元|美元|人民币)",piece):
                    yield piece
                continue
            # A PDF can join an entire forecast table to a single market-data cell.
            # Recover only a financially labelled prefix/suffix, never the cell value.
            market = MARKET.search(piece)
            if market:
                prefix = piece[:market.start()]
                if FINANCIAL.search(prefix) and not forbidden(prefix):
                    yield prefix
                suffix = re.search(r"每股收益|营业收入|归母净利润|毛利率|EPS",piece[market.end():],re.I)
                if suffix:
                    rest = piece[market.end()+suffix.start():]
                    if not forbidden(rest):
                        yield rest


def passages(raw, coverage, budget=BUDGET):
    """Structured full text in source order; plain control uses a hard character cap."""
    output = []
    table_context = False
    for i, p in enumerate(raw):
        text = p["text"]
        if forbidden(text):
            table_context = False
        fragments = list(clean_fragments(text, table_context))
        if FINANCIAL.search(text) and any(FINANCIAL.search(s) for s in fragments):
            table_context = not forbidden(text)
        elif not NUMERIC.fullmatch(text):
            table_context = False
        for fragment in fragments:
            if coverage:
                kind = classify(fragment)
                if LEGAL.search(fragment):
                    kind = "法律声明候选"
                elif i >= len(raw)*.65 and RISK_LIST.search(fragment):
                    kind = "文末风险清单候选"
                elif FINANCIAL.search(fragment) or table_context:
                    kind = "预测或财务数据"
                item = dict(paragraph_id=p["paragraph_id"], text=fragment, section=kind)
            else:
                if budget <= 0:
                    return output
                item = dict(paragraph_id=p["paragraph_id"], text=fragment[:budget])
                budget -= len(item["text"])
            output.append(item)
    return output

def write_json(path, obj):
    with atomic_file(path) as f:
        json.dump(obj, f, ensure_ascii=False, indent=2, allow_nan=False)


def rules(params):
    paths = list(PROMPTS.glob("*")) + [PROJECT_DIR / "config/negative_terms.json"]
    paths += [PROJECT_DIR / "src" / n for n in (
        "scoring_data_v2.py","verify_outputs.py","run_llm_eval_v2.py","prepare_llm_inputs.py",
        "stage3_io.py","pipeline_v2.py","evaluate_text_v2.py","run_llm_eval.py","llm_client.py","run_baselines_v2.py","run_baselines.py","make_annotation_pilot.py")]
    return dict(version=VERSION, parameters=params, budget=BUDGET,
                files={str(p.relative_to(PROJECT_DIR)):digest(p.read_text()) for p in paths if p.is_file()})
