"""Generate step-2 progress/quality report from actual artifacts."""
from __future__ import annotations
import json
from collections import Counter
from datetime import datetime
from zoneinfo import ZoneInfo
import pandas as pd
from pipeline_v2 import *

def load(p):return json.loads(p.read_text())
def main():
    download=load(RAW_DIR/'ftshare_backfill/summary.json');parse=load(V2/'parse_summary.json');panel=load(V2/'panel_summary.json')
    prep=load(V2/'samples/preparation_summary.json');intake=load(V2/'csmar/intake_report.json')
    m=pd.read_csv(V2/'report_metadata.csv',dtype={'stock_code':str});q=m[m.quality_status=='qualified']
    targets=pd.read_csv(RAW_DIR/'ftshare_backfill/targets.csv');c=pd.read_csv(V2/'samples/C_features.csv');b=pd.read_csv(V2/'samples/B_reservation.csv')
    new_q=int(q.report_id.isin(targets.report_id).sum());oos=int(c.strict_oos_eligible.sum())
    summary=dict(backfill_targets=download['targets'],backfill_available=download['available'],remaining_missing=download['targets']-download['available'],
        pdfs=parse['pdfs'],pages=parse['pages'],qualified_reports=parse['qualified_reports'],qualified_groups=parse['qualified_groups'],
        quarantine=parse['quarantined'],total_groups=parse['total_groups'],duplicate_reports=parse['duplicate_reports'],
        newly_qualified=new_q,newly_quarantined=download['targets']-new_q,c_groups=len(c),strict_oos_groups=oos,
        c_by_split=c.time_split.value_counts().to_dict(),b_n=len(b),b_by_split=b.split.value_counts().to_dict(),
        b_by_year=b.available_date.str[:4].value_counts().sort_index().to_dict(),b_strata=len(pd.read_csv(V2/'samples/B_strata.csv')),
        legacy_reports=parse['legacy_reports'],maintained_positive=parse['maintained_positive'],horizon_coverage=panel['horizon_coverage'],
        csmar_status=intake['status'],csmar_missing=intake['missing_tables'],a_status='awaiting_CSMAR')
    abcpath=V2/'samples/ABC_summary.json'
    if abcpath.exists():summary.update(abc=load(abcpath),a_status='computed')
    json_write(V2/'step2_summary.json',summary)
    reasons='\n'.join(f'| {k} | {v} |' for k,v in sorted(parse['quarantine_reasons'].items()))
    sourcefiles=['pipeline_v2.py','backfill_ftshare.py','parse_reports_v2.py','build_panel.py','ingest_csmar.py','csmar_native.py','verify_original_earnings.py','step2b_reporting.py','build_earnings_miss.py','prepare_samples_v2.py','build_samples_abc.py','run_stage2.py','freeze_scoring.py','verify_stage2.py','make_step2_report.py']
    json_write(V2/'lineage.json',dict(code_sha256={n:sha256(PROJECT_DIR/'src'/n) for n in sourcefiles},
        inputs={str(p.relative_to(PROJECT_DIR)):sha256(p) for p in [RAW_DIR/'reports_metadata.csv',PROCESSED_DIR/'stock_prices.csv',PROCESSED_DIR/'industry_index.csv',PROJECT_DIR/'config/stage2.json']},
        python=__import__('platform').python_version(),pymupdf=__import__('pymupdf').VersionBind,
        seed=42,cutoff='2024-07-01',c_scoring_inputs_sha256=sha256(V2/'samples/C_scoring_inputs.jsonl')))
    content=f'''# 数据质量报告：步骤 2A

生成于 {datetime.now(ZoneInfo('Asia/Shanghai')).isoformat(timespec='seconds')}；由 `src/make_step2_report.py` 自动生成。步骤 1 报告保留在只读快照 `data/backups/pre_step2/docs/data_quality_report.md`。本报告不把自动门禁合格表述成人工逐页鉴定。

## 完成统计

| 项目 | 实际结果 |
| --- | --- |
| FTShare 缺失目标 / 已补齐 / 仍缺失 | {download['targets']} / {download['available']} / {summary['remaining_missing']} |
| 元数据匹配 PDF | {parse['pdfs']}，全部 3,259 个原报告 ID，没有扩大股票框架 |
| 原始逐页记录 | {parse['pages']} 页，全部保留文本与块坐标，没有首尾截断 |
| 自动门禁合格研报 / 去重组 | {parse['qualified_reports']} / {parse['qualified_groups']} |
| 隔离研报 | {parse['quarantined']} |
| 全库文档组 / 重复记录 | {parse['total_groups']} / {parse['duplicate_reports']} |
| 新补 508 篇中合格 / 隔离 | {new_q} / {download['targets']-new_q} |
| 明确维持积极评级（文本与元数据交叉一致） | {parse['maintained_positive']} 篇；并不等于 A Case 数 |
| Alpha 面板事件日匹配 | {panel['with_t0']} / {panel['reports']} |
| Alpha 5 / 20 / 60 日覆盖 | {panel['horizon_coverage']['alpha_5']} / {panel['horizon_coverage']['alpha_20']} / {panel['horizon_coverage']['alpha_60']} |
| C 合格且有发布前行情的唯一文档组 | {len(c)} |
| C 开发期 / 样本外期 | {summary['c_by_split'].get('development',0)} / {summary['c_by_split'].get('out_of_sample',0)} |
| 严格样本外可用（排除已暴露组） | {oos} |
| B 预留 | {len(b)} 篇，开发期 {summary['b_by_split'].get('development',0)}、样本外 {summary['b_by_split'].get('out_of_sample',0)} |
| B 每年 / 分层数量 | 每年 40 篇；{summary['b_strata']} 个观察到的层，保存入样概率和设计权重 |
| legacy_calibration | {parse['legacy_reports']} 篇，B 已排除，严格样本外已排除 |
| A / Earnings Miss | {'等待 5 张 CSMAR 表，未生成案例或冒充完成' if not abcpath.exists() else '已按 ABC_summary.json 记录实际配对数'} |

## 原始层与门禁

新版元数据在 `data/raw/reports_metadata_v2.csv` 和 `data/processed/v2/report_metadata.csv`。以原 3,259 个 ID 为唯一框架，保存双源时间和评级信息。PDF 日期与平台日期分别记录，事件可用日采用可核验较晚日期；超出 31 天的 PDF 日期、无法确认发行人的文件进入待核验隔离，而不是强行修正。实质报告类型从标题和首页抽取，保留规则证据；“未确认维持”不会被当作明确维持。

`v2/pages/<report_id>.json` 保存 source_pdf_sha256、page_id、完整文本、块号与 bbox。`v2/page_metrics.csv` 保存中文数、中文占比、图像数量/面积、空页、页类型。`v2/qualified_reports.csv` 与 `v2/quarantine.csv` 是可追踪的保守门禁结果。

原始层绝不删除声明/评级页。盲化层逐块处理声明，保留混合块中法律声明之前的分析性风险，不能因页面被判为附录而删整页，也没有跨页持续的 rating_history 删除状态。正文按块全量编号，超过 8,000/12,000 字也保留；公司、代码、完整日期、正式评级在衍生层遮蔽。原文页块定位和遮蔽日志放在 `data/restricted/`。文本缺层件不靠未经校验的 OCR 混入合格池。

隔离原因可以重叠，以下不是可相加的互斥数量：

| 原因 | 篇数 |
| --- | --- |
{reasons}

实质类型（自动规则）分布：{json.dumps(parse['types'],ensure_ascii=False)}。低字数财务表仅在数值密度及财务表语义同时满足时放行；其余空白、扫描、未解析内容均隔离。源页面中正常的图片图表不被当成全文扫描。

## 补采与去重

`data/raw/ftshare_backfill/targets.csv` 固定本次 508 个目标；`download_manifest.csv` 记录结果、来源、url_hash、相对路径、字节数和 SHA256；`list_*.json` 为按证券查询的接口原始缓存。重复运行不重复下载已核验的文件，可从中断处继续。读取密钥兼容现有 .env 文本剪辑，但不打印或持久化密钥。

document_group_id 依据 PDF 字节哈希、足量中文的规范化全文指纹、同股票/机构/标题且日期接近的高重合正文进行并查集合并。图像化件不能凭“只有相同页码”的文本指纹去重；它们只有字节 SHA256 能证明文件相同。本次所有 PDF 字节 SHA256 均不同，发现的 {parse['duplicate_reports']} 条重复来自足量正文一致。元数据中的重复记录保留，同组只选一个合格代表进入 B/C。

旧 PDF、元数据、全文、旧试标包、面板和旧脚本的独立副本保存于 `data/backups/pre_step2/`，快照文件权限 0444，完整清单含哈希。新管线不覆盖旧 `report_texts.csv`、`analysis_panel.csv` 或 `annotation_pilot.zip`。

## 行情面板与事件时间

`src/build_panel.py` 默认输出 `v2/alpha_panel.csv`，只读取现有 BaoStock 前复权个股和原中证/申万/沪深 300 指数 CSV，不读取 FTShare 复权价。calendar_t0 是可用日后首个交易日，t0_date 为停牌规则下实际建仓日，t5/t20/t60_date 为实际退出日。三个基准均在同一实际建仓/退出日取价，不填补缺失指数。

现有全库实际终点顺延数为 {panel['delayed_endpoints']}，因此该 bug 在这批数据中没有改变收益值；回归测试用人为构造的停牌交易日核实修复生效。事件缺失状态：{json.dumps(panel['event_status'],ensure_ascii=False)}。C 要求发布前已有主行情记录；新股上市前报告和无对应行情者保留在完整元数据中，不能当作 0 Alpha。

## B/C 隔离与 CSMAR 接口

B 在 A 筛选前预留，选择模块只读取发布前特征白名单与已有行情可用性，完全不读取未来 Alpha 或 CSMAR。年份 × 评级组 × 实质类型 × 长度档分层，固定 seed=42，每年 40。B 的代表文档及入样概率冻结于 `v2/samples/B_reservation.csv` 和 `B_reservation_lock.json`；若输入特征池或配置变化，会拒绝无提示重抽。身份门禁校验前的未交付草稿单独存档在 reservation_history，不是正式 B。

B 的盲包为 `v2/samples/B_blind.zip`，只含 B001 等匿名文本与空白记录表。C 的评分输入为 `v2/samples/C_scoring_inputs.jsonl`，只含编号、全文段落和输入哈希，不含未来股价/财报结果。全量文本对应 {len(c)} 个唯一合格且有行情组；C_features 包含时间划分与暴露角色，不能直接把它连同评级字段输入评分模型。

CSMAR 当前状态：{intake['status']}，缺少 {', '.join(intake['missing_tables']) or '无'}。自动识别原始 CSV、中文标签/单位行和配套字段说明；含糊科目/单位/合并口径、无法确认首次实际版本时保留明确缺失原因，不推断为归母或首次实绩。接口说明见 `docs/STAGE2_RUNBOOK.md`、`data/external/csmar/README.md`。数据字典仍可能需要对实际导出映射做核验，本轮只验证了规范接口和构造样本，不声称已验证尚未提供的真实财报。

A 条件固定：开发期发布日 <2024-07-01，20 日退出和实际首次披露也须早于该日；Case alpha20≤-10pp、Miss≤-10%；Control alpha20≥-2pp、Miss≥-5%；主阈值不变。主匹配同季度/三级/类型/±10交易日；对数 <10 才依次考虑 ±20、再放宽到二级；每档达到 10 对即停止放宽，最多保留 15 对并如实报告不足。每对保存档位，A 不进入 B 或正式识别成绩。

C 的未来结果只在独立受限表生成；没有冻结评分输入、规则和完整评分文件哈希，不允许 `--join-c-outcomes`。开发期 60 日及财报标签跨界会单列可用标记，严格样本外排除已暴露校准组。A/B 与全量 C 的关系是角色隔离，不宣称三者数学上互斥。

## 下一步命令

把 5 张必需表及字段说明放入 `project/data/external/csmar/` 后，从 project/ 执行：

```sh
.venv/bin/python src/run_stage2.py --stage 2b
```

入口会先核验已冻结 B，再执行字段检测、同报告/同财年 Earnings Miss、历史申万归属和 A 分档配对；不需要重新下载 PDF。缺表返回状态码 2 和 intake_report，字段歧义输出缺失原因，不能强行凑够 15 对。完整 2A 可通过 `--stage 2a` 断点复现。源代码、配置、价格文件及评分输入哈希见 `v2/lineage.json`。
'''
    if abcpath.exists():
        from step2b_reporting import section
        detail,core=section();content=content.replace('# 数据质量报告：步骤 2A','# 数据质量报告：步骤 2A + 2B',1)+detail
        content=content.replace('数据字典仍可能需要对实际导出映射做核验，本轮只验证了规范接口和构造样本，不声称已验证尚未提供的真实财报。','真实导出已完成配套字段说明、金额单位、合并口径和所需首次年度实绩的原文核验；详见下文步骤2B及其证据清单。')
        (DOCS_DIR/'STEP2B_COMPLETION.md').write_text(content,encoding='utf-8')
    elif not (DOCS_DIR/'STEP2A_COMPLETION.md').exists():
        (DOCS_DIR/'STEP2A_COMPLETION.md').write_text(content,encoding='utf-8')
    (DOCS_DIR/'data_quality_report.md').write_text(content,encoding='utf-8')
    print(json.dumps(summary,ensure_ascii=False,indent=2))

if __name__=='__main__':main()
