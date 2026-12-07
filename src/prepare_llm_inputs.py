"""Build a blind, budgeted view; retain the pilot paragraph IDs and exact excerpts."""
import argparse
import csv
import re
from collections import defaultdict

from config import PROCESSED_DIR, RAW_DIR
from make_annotation_pilot import CJK, GRADE, blind_blocks
from stage3_io import INPUT_DIR, atomic_file, canonical, digest, sample_args, scope, select

RISK = re.compile(r"风险提示|风险因素|投资风险分析|风险分析|主要风险")
VALUATION = re.compile(r"盈利预测|估值|前值|原预测|我们预计|我们预测|上调|下调")
OPERATIONS = re.compile(r"经营|产品|库存|订单|产能|需求|收入|毛利|客户|业务|交付|产线|良率|研发|销售|成本")
LEGAL = re.compile(r"本报告仅供|仅供投资者决策参考|不构成.*投资建议|版权归|法律责任|免责声明|法律声明|免责条款|未经.*许可")
# Mixed PDF blocks often join price tables to prose. Keep original slices only.
MARKET = re.compile(
    r"目标(?:价格?|定价|市值)|股价|收盘|开盘|股票价格|证券价格|现价|当前价格|最新价|合理(?:价|价值)|"
    r"市值|行情|涨跌|涨幅|跌幅|换手率|成交量|成交额|最高价|最低价|市场表现|个股表现|复权|"
    r"当前价|收市价|昨收|每股市价|股票走势|股票表现|相对大盘|相对表现|上证指数|股息率|"
    r"合理估值.{0,20}元|合理区间.{0,20}元|每股估值|目标期限|"
    r"(?:沪深|上证|深证|恒生|中证)\s*\d|近[一三六十\d]+个?月(?:表现|收益)|"
    r"相对收益|超额收益|行业调整收益|Alpha|target\s*price|price\s*target|closing\s*price|share\s*price|"
    r"52\s*周|市场数据|交易数据|每股合理价值|合理(?:估值|价值)区间|每股价值|合理定价|"
    r"rating(?:_value)?|target_price|pct_chg", re.I)
FORMAL = re.compile(
    r"评级|投资建议|首次覆盖|增减持|审慎增持|逢低吸纳|审慎推荐|看好-[A-C]|强于大市|"
    r"跑[赢输]|[优弱强]于(?:行业|市场|大盘|大市)|[超低标]配|OUTPERFORM|OVERWEIGHT|UNDERWEIGHT|"
    r"评等|买进|賣出|買進|買入|區間操作|区间操作|NEUTRAL|(?<![a-z])(?:BUY|SELL|HOLD)(?![a-z])|" + GRADE, re.I)
# Do not erase legitimate ownership/neutral-scenario language in an otherwise safe clause.
EXEMPT = re.compile(r"(?:股东|高管|实控人)(?:拟|计划|持续)?(?:增持|减持|持有)|(?:直接|间接|合计|长期)持有|中性(?:情景|假设)")
CLAUSE = re.compile(r"[^。！？；，,\n]+(?:[。！？；，,]|$)")
SENTENCE = re.compile(r"[^。！？；]+[。！？；]?")
NARRATIVE = re.compile(r"[\u4e00-\u9fff]{4}")


def forbidden(text):
    return MARKET.search(text) or FORMAL.search(EXEMPT.sub("", text))


def safe_slices(block):
    """Keep contiguous spans. A sensitive clause never supplies detached numeric values."""
    for sentence in SENTENCE.findall(block):
        if not forbidden(sentence):
            if NARRATIVE.search(sentence):
                yield sentence
            continue
        # Retain substantive business clauses around a price/rating mention. Bare
        # table cells or detached numbers are not eligible as independent excerpts.
        for match in CLAUSE.finditer(sentence):
            clause = match.group()
            if not forbidden(clause) and NARRATIVE.search(clause) and (
                    OPERATIONS.search(clause) or VALUATION.search(clause) or RISK.search(clause)):
                yield clause


def classify(text, following_risk=False):
    if RISK.search(text) and not LEGAL.search(text):
        return "risk"
    if LEGAL.search(text):
        return "legal"
    if following_risk:
        return "risk"
    if VALUATION.search(text):
        return "forecast"
    if OPERATIONS.search(text):
        return "operations"
    return "other"


def bounded_spans(text, width):
    # Original offsets remain contiguous even for a PDF paragraph without punctuation.
    while len(text) > width:
        cut = max(text.rfind(p, width // 2, width) for p in "，,；。")
        end = cut + 1 if cut >= 0 else width
        yield text[:end]
        text = text[end:]
    if text:
        yield text


def view_for(text, stock, budget):
    by_kind = defaultdict(list)
    spans = []
    next_risk = False
    for i, block in enumerate(blind_blocks(text), 1):
        pid = f"P{i:03d}"
        for sentence in safe_slices(block):
            kind = classify(sentence, next_risk)
            # Carry context across a semicolon-delimited list or a stand-alone heading.
            next_risk = kind == "risk" and (sentence.endswith(("；", ";", "：", ":"))
                                            or len(sentence) <= 16 and not sentence.endswith("。"))
            for part in bounded_spans(sentence, min(500, budget // 5)):
                item = {"paragraph_id": pid, "text": part}
                by_kind[kind].append(len(spans))
                spans.append((kind, item))
    # Charge actual serialized document including IDs, company and punctuation.
    view = {"company": stock, "passages": []}
    remaining = budget - len(canonical(dict(view, sections=[])))
    chosen = set()

    def take(index):
        nonlocal remaining
        if index in chosen:
            return
        kind, item = spans[index]
        size = len(canonical(item)) + len(canonical(kind)) + 2 * int(bool(chosen))
        if size <= remaining:
            chosen.add(index)
            remaining -= size

    # Guarantee opportunities for genuine late risk, forecast and operating evidence.
    # Sample both ends of each section before spending the balance in source order.
    groups = [by_kind[k] for k in ("risk", "forecast", "operations") if by_kind[k]]
    for indices in groups:
        # Favor a concrete late observation over an isolated section heading.
        specific = [i for i in indices if re.search(
            r"延期|推迟|未通过|失单|下修|下调|前值|去化|稼动率|毛利率|量产",
            spans[i][1]["text"])]
        take(specific[-1] if specific else indices[-1])
    for indices in groups:
        take(indices[0])
        take(indices[-1])
        take(indices[len(indices) // 2])
    for i in range(len(spans)):
        take(i)
    ordered = sorted(chosen)
    view["passages"] = [spans[i][1] for i in ordered]
    sections = [spans[i][0] for i in ordered]
    return view, sections, len(spans)


def main():
    parser = sample_args(argparse.ArgumentParser(description=__doc__))
    parser.add_argument("--budget", type=int, default=12000, help="每篇序列化盲化输入的最大字符数")
    args = parser.parse_args()
    if args.budget < 1500:
        parser.error("--budget 最小为 1500")
    with (RAW_DIR / "reports_metadata.csv").open(encoding="utf-8-sig", newline="") as f:
        names = {r["report_id"]: r["stock_name"] for r in csv.DictReader(f)}
    with (PROCESSED_DIR / "report_texts.csv").open(encoding="utf-8-sig", newline="") as f:
        texts = {}
        for r in csv.DictReader(f):
            t = r["text"]
            if t and len(CJK.findall(t)) >= len(t) * .2:
                if r["report_id"] in texts:
                    raise ValueError("重复的报告 ID")
                texts[r["report_id"]] = t
    ids = select(texts, args.split, args.limit)
    path = INPUT_DIR / (scope(args.split, args.limit) + ".jsonl")
    with atomic_file(path) as out:
        for rid in ids:
            view, sections, count = view_for(texts[rid], names[rid], args.budget)
            row = dict(report_id=rid, view=view, sections=sections, input_hash=digest(view),
                       budget=args.budget, safe_spans=count, selected_spans=len(sections))
            out.write(canonical(row) + "\n")
    print(f"{path.name}: {len(ids)} reports, eligible before split={len(texts)}")


if __name__ == "__main__":
    main()
