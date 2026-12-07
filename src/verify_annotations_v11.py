"""Verify the delivered v1.1 tables against numbered blind texts and member labels."""
import csv
import re
from collections import Counter, defaultdict
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
DATA = PROJECT / "data/processed/v2"
OUT = DATA / "annotations"
MEMBER = PROJECT.parent / "其他小组成员标注数据"
DIMS = [f"D{i}" for i in range(1, 6)]
EVIDENCE = "证据（维度｜段号｜逐字引文｜理由，可多行）"


def read(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        return reader.fieldnames, list(reader)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def main():
    fields, members = read(next(MEMBER.glob("01_*.csv")))
    evidence_fields, member_evidence = read(next(MEMBER.glob("02_*.csv")))
    members = {r["report_id"]: r for r in members}
    extra = ["sample_set", "label_source"]
    idx_header, evidence = read(OUT / "AB_evidence_index_v1.1.csv")
    require(idx_header == evidence_fields + extra, "证据表头")
    _, work = read(OUT / "dedup_worklist_v1.1.csv")
    reused = {r["local_id"]: r["member_id"] for r in work if r["action"] == "reuse"}
    require(len(reused) == 5, "复用清单")
    by_id = defaultdict(list)
    for e in evidence:
        by_id[e["report_id"]].append(e)
    summary = []
    for group, n in [("A", 30), ("B", 120)]:
        header, reports = read(OUT / f"{group}_annotations_v1.1.csv")
        require(header == fields + extra, "终表表头")
        ids = [r["report_id"] for r in reports]
        require(ids == [f"{group}{i:03d}" for i in range(1, n + 1)], "编号覆盖或顺序")
        for r in reports:
            rid = r["report_id"]
            source = "reused_member_v1.1" if rid in reused else "gpt_v1.1"
            require(r["sample_set"] == group and r["label_source"] == source, rid)
            dims = [int(r[d]) for d in DIMS]
            require(all(1 <= x <= 5 for x in dims), rid + " 分值")
            require(int(r["HCS"]) == 5 * (sum(dims) - 5), rid + " HCS")
            require(r["阳性"] == ("是" if max(dims) >= 3 else "否"), rid + " 阳性")
            lines = (DATA / "samples" / f"{group}_blind" / f"{rid}.txt").read_text().splitlines()
            paragraphs = {}
            for number, line in enumerate(lines, 1):
                m = re.fullmatch(r"(P\d+)\s+(.+)", line)
                if m:
                    require(m[1] not in paragraphs, rid + " 重复段号")
                    paragraphs[m[1]] = number, m[2]
            records = by_id.pop(rid, [])
            require({e["维度"] for e in records} == {d for d in DIMS if int(r[d]) >= 2}, rid + " 缺证")
            inline = []
            for e in records:
                number, body = paragraphs[e["段号"]]
                quote, reason = e["逐字引文"], e["判定理由"]
                require(quote.strip() and quote in body and reason.strip(), rid + " 引文或理由")
                require(int(e["编号正文行"]) == number and e["终分"] == r[e["维度"]], rid + " 行号或终分")
                require(e["sample_set"] == group and e["label_source"] == source, rid + " 来源")
                inline.append("｜".join([e["维度"], e["段号"], quote, reason]))
            require(Counter(inline) == Counter(r[EVIDENCE].splitlines()), rid + " 两表不一致")
            if rid in reused:
                ext = reused[rid]
                require(all(r[k] == members[ext][k] for k in [*DIMS,"HCS","阳性","可判读状态"]), rid + " 复用分数")
                expected = Counter((e["维度"], e["判定理由"]) for e in member_evidence if e["report_id"] == ext)
                require(expected == Counter((e["维度"], e["判定理由"]) for e in records), rid + " 复用理由")
        positives = sum(r["阳性"] == "是" for r in reports)
        summary.extend([f"## {group} 组", "", f"{n} 篇有效，{positives} 篇阳性（{positives/n:.1%}）。", "",
                        "| 维度 | 1分 | 2分 | 3分 | 4分 | 5分 |", "|---|---:|---:|---:|---:|---:|"])
        for d in DIMS:
            c = Counter(r[d] for r in reports)
            summary.append("| " + " | ".join([d] + [str(c[str(i)]) for i in range(1,6)]) + " |")
        summary.append("")
    require(not by_id, "证据中存在未知报告")
    print(f"通过：150 篇、750 个维度分、{len(evidence)} 条逐字引文。")
    return summary, len(evidence)


if __name__ == "__main__":
    table, count = main()
    info = ["# v2 盲化研报 v1.1 标注汇总", "",
            "样本共 150 篇。A 组 30 篇与 B 组 115 篇由 GPT 标注，另有 5 篇按查重清单复用成员终分与证据理由。统计以报告为单位，两组各自计算。",
            "", *table, "## 来源与核验", "",
            f"每个 2–5 分维度均有证据。{count}/{count} 条引文在本地指定段落逐字匹配，终表与索引一致。750 个维度分、150 个 HCS 及阳性标签通过复算。",
            "", "B004、B033、B065、B073、B117 复用成员标注。B004 的两条 D5 引文和 B033 的一条 D5 引文按当前盲文重新摘录，另三条沿用可匹配的引文。保留全部六条原判定理由。",
            "", "新标按 v1.1 判断公司暴露、传导方向及期限。D2 排除已经出现恢复迹象的短期盈利压力，分别核对营收、毛利率、净利率及对应业务。D5 比较同一机构对同一期间的预测，包含正文之外可核对的预测表。",
            "", "表头沿用成员版。report_id 使用本地盲号。公司、股票代码、资料发布日期、机构、正式60篇与 PDF 页码留空，定位使用当前盲文段号和物理行。盲文中仍有少量评级或行情残留，未作为判分依据。",
            "", "新标来源为 gpt_v1.1。本次没有新增两名人工标注员的独立评分，无法据此计算人际一致性。用于课程文本评测时应披露标签来源。逐字匹配检验引文存在性，不能验证语义评分正确性。",
            "", "从 project 目录运行 `python3 src/verify_annotations_v11.py` 可复核并刷新本汇总。"]
    (OUT / "annotation_summary_v1.1.md").write_text("\n".join(info) + "\n", encoding="utf-8")
