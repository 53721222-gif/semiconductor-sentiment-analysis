"""从现有候选抽取 15 份试标材料。输出的 ZIP 可分别复制给 A、B。"""
import csv
import io
import random
import re
from collections import Counter, defaultdict
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

DATA = Path(__file__).resolve().parents[1] / "data" / "processed"
CJK = re.compile(r"[\u4e00-\u9fff]")
SEED = 42

# 当前试标券商的正式评级用语。保留订单、股东增减持及中性情景等经营语义。
GRADE = r"(?:强烈推荐|谨慎推荐|推荐|强推|买入|增持|持有|中性|减持|卖出|优于大市|弱于大市|落后大市|同步大市|跑赢行业|跑输行业|跑赢大市|跑输大市)"
SUFFIX = r"(?:[-－][ABC])?(?:[（(](?:首次(?:覆盖|评级)?|上调|下调|维持)(?:评级)?[)）]|[|/](?:首次覆盖|首次评级|上调|下调|维持))?"
GRADE_CONTEXT = re.compile(
    r"(?:维持|给予|调整为|调升至|调降至|上调至|下调至|重申)?[“”\"‘]?" + GRADE + SUFFIX
    + r"[”’“\"]?(?=评级|首次评级|维持评级)"
)
HEADER = re.compile(GRADE + r"(?=(?:[-－][ABC])?(?:[|/（(]|首次评级|维持评级))" + SUFFIX)
RECOMMENDATION = re.compile(r"(?:维持|给予|调整为|调升至|调降至|上调至|下调至|重申)[“”\"‘]?" + GRADE + SUFFIX + r"[”’“\"]?")
LABEL = re.compile(r"((?:股票投资评级|投资评级|上次评级)[：:]?)[“”\"‘]?" + GRADE + SUFFIX)
MASK = "〔评级已隐〕"


def read_csv(name):
    with (DATA / name).open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def mask(text):
    # 先保留逻辑段落，再合并 PDF 排版引入的断行。模型校验同一版段落。
    text = re.sub(r"(?<=[A-Za-z0-9])\s+(?=[A-Za-z0-9])", " ", text)
    text = re.sub(r"(?<![A-Za-z0-9])\s+|\s+(?![A-Za-z0-9])", "", text)
    text = LABEL.sub(r"\1" + MASK, text)
    text = HEADER.sub(MASK, text)
    text = GRADE_CONTEXT.sub(MASK, text)
    text = RECOMMENDATION.sub(MASK, text)
    text = re.sub(r"(?<=日)(优于大市|弱于大市|跑赢行业|跑输行业)", MASK, text)
    return text


def blind_blocks(text):
    blocks = []
    rating_history = False
    for part in re.split(r"\n[ \t]*\n", text):
        clean = mask(part)
        if not clean:
            continue
        if "市场中相关报告评级比率分析" in clean or "历史推荐和目标定价" in clean:
            rating_history = True
        if "投资评级的说明" in clean:
            rating_history = False
        if rating_history:
            continue
        if re.fullmatch(GRADE + SUFFIX, clean):
            clean = MASK
        # 把较长 PDF 段落按完整句拆短，便于复制并逐字核验。
        start = 0
        for end in re.finditer(r"[。！？]", clean):
            if end.end() - start >= 250:
                blocks.append(clean[start:end.end()])
                start = end.end()
        if start < len(clean):
            blocks.append(clean[start:])
    return blocks


def main():
    texts = {r["report_id"]: r["text"] for r in read_csv("report_texts.csv")}
    strata = defaultdict(list)
    for row in read_csv("sample_annotation.csv"):
        text = texts[row["report_id"]]
        if text and len(CJK.findall(text)) >= len(text) * 0.2:
            strata[row["year"], row["rating_grp"]].append(row)
    total = sum(map(len, strata.values()))
    if total < 15:
        raise ValueError("中文合格候选不足 15 份")
    rng = random.Random(SEED)
    for key in sorted(strata):
        rng.shuffle(strata[key])
    used = Counter()
    sheet = io.StringIO(newline="")
    writer = csv.writer(sheet)
    writer.writerow(["report_id", "可判读状态", "D1", "D2", "D3", "D4", "D5",
                     "证据（维度｜段号｜逐字引文｜理由，可多行）", "排除的干扰（段号｜N编号｜理由）", "待仲裁问题"])
    output = DATA / "annotation_pilot.zip"
    with ZipFile(output.with_suffix(".tmp"), "w", compression=ZIP_DEFLATED) as archive:
        for index in range(15):
            available = sorted(k for k in strata if used[k] < len(strata[k]))
            key = max(available, key=lambda k: (index + 1) * len(strata[k]) / total - used[k])
            row = strata[key][used[key]]
            used[key] += 1
            rid = row["report_id"]
            blocks = blind_blocks(texts[rid])
            header = f"{rid}　{row['stock_name']}　资料发布日期 {row['publish_date']}\n\n"
            body = "\n\n".join(f"P{i:03d}  {p}" for i, p in enumerate(blocks, 1))
            archive.writestr(f"{index + 1:02d}_{rid}.txt", header + body + "\n")
            writer.writerow([rid] + [""] * 9)
        archive.writestr("试标记录.csv", sheet.getvalue().encode("utf-8-sig"))
    output.with_suffix(".tmp").replace(output)


if __name__ == "__main__":
    main()
