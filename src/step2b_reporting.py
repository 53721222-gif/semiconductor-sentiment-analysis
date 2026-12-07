"""Generate requested intake, miss-coverage and A-screening evidence."""
import json
from collections import Counter
import pandas as pd
from pipeline_v2 import *

LABELS={
'no_same_report_forecast':'未对上同篇预测',
'ambiguous_report_match':'原框架同日机构报告键不唯一',
'ambiguous_csmar_report_match':'CSMAR 内部报告 ID 不唯一',
'actual_beyond_450_days':'首次实际披露距研报超过450天',
'missing_forecast_parent_profit':'对应同篇归母预测值缺失',
'forecast_semantics_unverified':'预测科目/单位/口径未核实',
'first_actual_value_unverified':'首次实际值未获原文补证',
'near_zero_forecast':'预测绝对值不足100万元',
'ok':'匹配成功'}
FUNNEL={
'development_qualified_groups':'开发期合格且有行情的去重文档',
'after_B_reservation':'预留 B 后',
'after_exposure_exclusion':'排除旧试标/已暴露后',
'maintained_positive_non_first_coverage':'明确维持积极评级、非首次覆盖',
'historical_SW2021_semiconductor':'历史申万半导体归属可确认',
'alpha20_available':'20日 Alpha 可用',
'alpha20_realized_before_cutoff':'20日退出日早于2024-07-01',
'same_report_first_actual_miss_verified':'同篇归母预测与首次年报实绩匹配',
'first_actual_disclosed_before_cutoff':'首次实绩披露也早于2024-07-01',
'case_joint_thresholds':'Case：Alpha≤-10pp 且 Miss≤-10%',
'control_joint_thresholds':'Control：Alpha≥-2pp 且 Miss≥-5%'}

def section():
    summary=json.loads((V2/'samples/ABC_summary.json').read_text());intake=json.loads((V2/'csmar/intake_report.json').read_text())
    c=pd.read_csv(V2/'samples/C_features.csv');miss=pd.read_csv(V2/'earnings_miss.csv');a=pd.read_csv(RESTRICTED/'A_mapping.csv')
    n=len(c);nd=int((c.available_date<'2024-07-01').sum());cs=summary['c_earnings_statuses'];ds=summary['development_earnings_statuses']
    proof=pd.read_csv(V2/'csmar/first_release_verification.csv');methods=proof.method.value_counts().to_dict()
    report=dict(intake_rows=intake['row_counts'],intake_mappings={r['role']:r['columns'] for r in intake['files']},
        units='CNY yuan; forecast ProfitParent, consolidated B002000101; original PDF units explicitly converted',
        raw_missing_parent_forecast=sum(p['file']=='analyst_forecasts.csv' for p in intake['validation_problems']),
        original_annual_targets=len(proof),original_verified=int((proof.status=='verified').sum()),original_methods=methods,
        c_coverage=dict(n=n,matched=cs.get('ok',0),rate=cs.get('ok',0)/n,statuses=cs),
        development_coverage=dict(n=nd,matched=ds.get('ok',0),rate=ds.get('ok',0)/nd,statuses=ds),
        funnel=summary['funnel'],pairs=summary['actual_pairs'],tiers=summary['match_tier_distribution'],
        A_ready_for_annotation=summary['a_blind_pack_created'],B_baseline_file='data/processed/v2/step2b_initial_b_hashes.json',
        no_outcome_join_for_model_scoring=not summary['c_outcomes_joined'])
    json_write(V2/'step2b_core_results.json',report)
    rows=intake['row_counts']
    intake_table=f'''| 表 | 读取行数 | 核心映射/口径 |
| --- | ---: | --- |
| analyst_forecasts | {rows['forecast']:,} | Stkcd、Rptdt、Fenddt、Brokern、ProfitParent；ReportID 为 CSMAR 内部 ID，不冒充 AP ID |
| income_first_release | {rows['income']:,} | Accper、Typrep、B002000101；A=合并 {intake['income_basis_counts']['consolidated']:,} 行，B=母公司 {intake['income_basis_counts']['parent_company']:,} 行单列排除 |
| earnings_release_dates | {rows['releases']:,} | Stkcd+Accper → Annodt（首次报告公布日期） |
| industry_history | {rows['industry']:,} | Symbol、IndustryCode、ImplementDate；P0218=申万2021，按发布日取最近有效归属 |
| industry_dictionary | {rows['dictionary']:,} | INDUSTRYCODE、P_INDUSTRYCODE、RANK；递归恢复三级/二级 |'''
    missing_table='\n'.join(f'| {LABELS.get(k,k)} | {cs.get(k,0)} | {ds.get(k,0)} |' for k in sorted(set(cs)|set(ds)) if k!='ok')
    funnel_table='\n'.join(f"| {FUNNEL.get(r['stage'],r['stage'])} | {r['remaining']} |" for r in summary['funnel'])
    tiers=summary['match_tier_distribution'];trial='；'.join(f"档{r['tier']} 可配 {r['max_pairs']} 对" for r in summary['tiers'])
    text=f'''
## 步骤 2B：真实导出执行结果

### 1. 接入、单位与首次版本

{intake_table}

严格只接入根目录这5张主表，`_raw/`、`_raw_zips/`、`_extra/` 不重复并入。每张表的哈希、列映射、配套字段说明、导出条件和排除原因保存于 `v2/csmar/intake_report.json`。表间口径已核实，不用通用 Fnetpro 替代 ProfitParent，不把母公司单表当合并报表。金额统一人民币元，导出说明的量纲另抽查了原研报预测表（如百万元×1,000,000）确认。

原始预测 ProfitParent 有 {report['raw_missing_parent_forecast']} 行空值，明确保留缺失；它们不是单位或列名歧义。利润表虽命名 first_release，实际是最新调整快照；IfCorrect=0 不能证明未追溯调整，DeclareDate 是差错更正日。为此补取 {len(proof)} 份原始年度报告，以 original 版本、同财年、实际公布日期和明确归母利润行补证：**{report['original_verified']}/{len(proof)} 核实**（含数字换行/标签跨页的2个目视核验；1份 FTShare 列表未收录的原文由巨潮官方补齐）。金额出现千元/万元时按原文单位换算；不把万元四舍五入差异一律解释为会计更正。

原件 PDF、SHA256、原文页号、逐行证据与实际值在 `data/external/original_annuals/` 和 `v2/csmar/first_release_verification.csv`；2个人工核验的页面图像/记录另保存。全部 C 所需首披目标已补证，不要求无关季度行或隔离报告也冒充完成首披核验。仅在全元数据（含非 C 的隔离/无行情报告）里，仍有 {int((miss.status=='first_actual_value_unverified').sum())} 篇未获首披补证，继续保留明确状态。

### 2. Earnings Miss 覆盖率

| 范围 | 分母 | 成功 | 匹配率 |
| --- | ---: | ---: | ---: |
| 全量 C 去重合格池 | {n} | {cs.get('ok',0)} | {cs.get('ok',0)/n:.2%} |
| C 中开发期（尚未移除 B/旧试标） | {nd} | {ds.get('ok',0)} | {ds.get('ok',0)/nd:.2%} |

成功要求同篇预测（相同报告键唯一对应且 CSMAR 内部 ID 唯一）、明确财年、合并归母利润、人民币同单位、报告后首次实绩和450日内披露。相同年份/股票但并非同报告的预测不能补位；缺失 Miss 不填0。

| 未匹配原因 | C 全量 | 开发期 |
| --- | ---: | ---: |
{missing_table}

### 3. A 筛选漏斗与配对

| 顺序条件 | 剩余篇数/文档组 |
| --- | ---: |
{funnel_table}

匹配结果：**{summary['actual_pairs']} 对 / {2*summary['actual_pairs']} 篇**，固定收益/Miss 阈值。试配顺序为 {trial}。优先保留已经取得的严格档位配对，放宽时仅补剩余 Case/Control，不用放宽档位替换严格档位。

| 最终档位 | 对数 |
| --- | ---: |
| 0：同季度、同三级、同类型、±10交易日 | {tiers.get('0',tiers.get(0,0))} |
| 1：同季度、同三级、同类型、±20交易日 | {tiers.get('1',tiers.get(1,0))} |
| 2：同季度、同二级半导体、同类型、±20交易日 | {tiers.get('2',tiers.get(2,0))} |

另要求同预测财年、预测到披露期限差≤45天。A/B 文档组交集为0；B 预留 CSV、冻结锁、分层表与 ZIP 的 SHA256 与执行前基线逐字节比较，未重抽。逐报告的首个清退条件在受限 `A_eligibility_audit.csv`；逐对档位与来源只在 `A_mapping.csv`。

### 4. 交付与标注顺序

`v2/samples/A_blind.zip` 仅含 A001–A030 匿名文本与空白 annotation_sheet。公司中英文简称、股票/报告标识、真实日历日期、正式评级、组别及事后结果均不交付；年份转为相对 FY 标记以保留原文的预测期限关系。原文中当时已知的经营业绩、盈利预测和分析性风险必须保留，不能把它们误当“事后业绩”删除。标注员无法从包内获得 Case/Control 或未来兑现数据。

映射及全文页块审计位于权限0700/0600的 `data/restricted/`，不分发。校验不仅扫描标识符，还用仅含发布前字段的原始页块重新构建 A 文本并逐字节比较，保证没有由结果字段拼入的新内容。正式分发前以 `v2/validation_receipt.json` 的 A 核验通过为准。

建议向两位标注员各发同一份 A ZIP，独立提交记录表，先校准原文证据锚点；A 的标签不计正式 F1。锁定评分逻辑后再开展 B 正式盲测。`data/restricted/C_outcomes.csv` 已生成，仍未合入评分输入或未冻结的样本外评估。
'''
    return text,report
