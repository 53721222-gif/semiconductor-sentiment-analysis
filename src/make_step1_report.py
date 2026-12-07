"""Generate the step-1 quality report from audit/probe evidence, without rebuilds."""
from __future__ import annotations

import json
from collections import Counter
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

from config import DOCS_DIR, PDF_DIR, PROCESSED_DIR, RAW_DIR

PROJECT = Path(__file__).resolve().parents[1]


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def table(headers, rows):
    return "\n".join(["| " + " | ".join(headers) + " |", "| " + " | ".join(["---"]*len(headers)) + " |"] +
                     ["| " + " | ".join(str(v).replace("\n"," ").replace("|","/") for v in row) + " |" for row in rows])


def main():
    root = PROCESSED_DIR / "diagnostics"
    s = load(root / "integrity_summary.json")
    probe = load(PROJECT / "data/external/ftshare_probe/summary.json")
    results = {r["name"]:r for r in probe["results"]}
    docs = pd.read_csv(root / "pdf_integrity.csv")
    pages = pd.read_csv(root / "page_integrity.csv")
    drops = pd.read_csv(root / "rating_history_drops.csv")
    meta = pd.read_csv(RAW_DIR / "reports_metadata.csv",dtype={"stock_code":str})
    pilot = pd.read_csv(root / "pilot_integrity.csv")
    visual = load(root / "visual_review.json")
    reviewed = [r for r in visual["reviews"] if r["category"] in ("image_text_without_text_layer","blank_source_page","damaged_pdf_or_blank_render")]
    visual_rows = [(r["report_id"],r["category"],",".join(map(str,r["pages_checked"])),r["action"]) for r in reviewed]
    nraw = len(docs[docs.in_metadata])
    drop_merged = drops.merge(docs[["report_id","n_pages"]],on="report_id").merge(meta[["report_id","institution"]],on="report_id")
    appendix_only = bool(((drop_merged.n_pages-drop_merged.approx_pdf_page)==1).all())
    eligibility = docs[docs.in_metadata].merge(meta[["report_id","publish_date","rating","last_rating"]],on="report_id")
    panel = pd.read_csv(PROCESSED_DIR / "analysis_panel.csv",usecols=["report_id","alpha_20"])
    eligibility = eligibility.merge(panel,on="report_id")
    preliminary = eligibility[(eligibility.total_cjk>=1000)&(eligibility.cjk_ratio_all>=.2)&
                              (eligibility.interior_low_pages=="[]")&eligibility.rating.isin(["买入","增持"])&
                              (eligibility.rating==eligibility.last_rating)&eligibility.alpha_20.notna()&
                              (eligibility.publish_date<"2024-07-01")]
    cross = []
    stock = pd.read_csv(PROCESSED_DIR / "stock_prices.csv",dtype={"stock_code":str})
    idx = pd.read_csv(PROCESSED_DIR / "industry_index.csv",dtype={"index_code":str})
    tz = ZoneInfo("Asia/Shanghai")
    for name,code,frame,col,value_col in [("stock_daily","600460",stock,"stock_code","close"),
                                         ("csi_index","931865",idx,"index_code","close"),
                                         ("sw_index","801081",idx,"index_code","close_index")]:
        for row in results[name].get("samples",[]):
            day = datetime.fromtimestamp(row["ts_millis"]/1000,tz).date().isoformat() if "ts_millis" in row else row["trade_date"]
            local = frame[(frame[col]==code)&(frame.trade_date==day)]
            if not local.empty:
                a,b = float(row[value_col]),float(local.iloc[0]["close"])
                cross.append((name,day,a,b,f"{(a/b-1)*100:.6f}%"))
    stat_rows = [
        ("元数据",s["metadata"],"157 只股票；2023–2025"),
        ("本地 PDF 文件",s["pdf_files"],f"其中 {nraw} 份匹配元数据，另有孤立 _probe.pdf"),
        ("未下载",s["missing_pdf"],f"分年 {s['missing_by_year']}"),
        ("PDF 页面总数",s["total_pages"],"含孤立探针文件；逐页记录见 page_integrity.csv"),
        ("原始重解析与存量全文不一致",s["raw_mismatch"],"逐篇全文严格相等，不只是长度相等"),
        ("中间有中文数 <80 页",s["interior_low_reports"],"疑似标记，含纯数字财务表/图表/英文页，不等于 407 篇残缺"),
        ("中间有零文本页",s["interior_empty_reports"],".strip() 后为空；以下逐项核验"),
        ("首尾中文 ≥80 且中间低字数",s["head_tail_middle_gap"],"粗筛标记；不能单独用来判断完整性"),
        ("中文占全字符 <20%",s["cjk_ratio_all_lt_20pct"],"混有英文、图像化与低文本件，尚未逐篇语言定性"),
        ("空全文",s["empty_stored_texts"],"不能进入任何合格样本"),
        ("rating_history 触发过滤",s["history_dropped_reports"],"仅国金证券，124 篇，590 个块"),
        ("rating_history 未闭合",s["history_unclosed_reports"],"目前无吞至文末现象"),
        ("建模表 8000 字截断",s["modeling_8000_truncated"],"真正的硬截断，发生在 make_modeling_table.py"),
        ("重算默认 LLM 预算未覆盖全部安全片段",s["llm_budget_omitted"],"全库重算口径，含不符合旧中文筛选的文件"),
    ]
    api_rows = []
    for name,label in [("reports_stock","半导体个股研报列表"),("reports_historical","2025 年历史研报列表"),
                       ("reports_integrity_case_pdf","同篇异常研报 PDF"),("income","利润表"),
                       ("earnings_express","士兰微业绩快报"),("earnings_express_period","2025 年报快报小样"),
                       ("company_guidance","上市公司业绩预告"),("industry_members","半导体行业归属"),
                       ("industry_overview","2025-12-31 行业概况"),("industry_overview_recent","2026-06-23 行业概况"),
                       ("stock_daily","前复权日线"),("csi_index","中证半导体 931865"),
                       ("sw_index","申万半导体 801081"),("periodic_reports","定期报告及披露/版本元数据")]:
        r = results[name]
        api_rows.append((label,r["status"],r.get("returned_rows",r.get("n_pages","—")),r["path"]))
    pilot_rows = [(r.report_id,r.n_pages,int(r.total_cjk),int(r.history_dropped_chars),int(r.blind_chars)) for r in pilot.itertuples()]
    content = f"""# 数据质量报告：步骤 1 根因诊断与 FTShare 探查

自动生成时间：{datetime.now(tz).isoformat(timespec='seconds')}。程序：`src/diagnose_text_integrity.py`、`src/probe_ftshare.py`、`src/make_step1_report.py`。本轮只做只读诊断和接口小样本，没有批量补采、覆盖旧全文/试标包或重建面板。

## 1. 核心结论

原始解析函数遍历全部物理页，**{s['raw_mismatch']} 篇与现存全文不一致**，未发现原始层首尾硬截断。真实问题分为源 PDF 图像化/损坏/空白、建模表硬截断、LLM 输入衍生选段；不能把这三层混为“PDF 丢页”。

旧 15 篇试标 ZIP 均与当前 `blind_blocks` 的全文输出一致，中间低字数页为 {s['pilot_interior_low']}，中间零文本页为 0。试标中 3 篇触发评级附录过滤，但未发现核心正文误删。**目前证据不能确认这份 ZIP 存在所述的中间分析段落被吞问题**；长文建模表/LLM 摘录确实会丢掉可用内容，短篇财报点评本身也常只有一页叙述、后接财务预测和声明。建议用本报告的逐篇表核对标注员实际拿到的版本。

## 2. 全库逐页体检

{table(['项目','数量','解释'],stat_rows)}

`pdf_integrity.csv` 以 PDF 为行；`page_integrity.csv` 以物理页为行，记录总页数、有效文本页数、中间连续低字数页、中文总数、中文占全字符/非空白字符比例、图像数量和声明标记。`effective_body_page_proxy` 排除了若干声明文本模式，仍是待核验代理值，正文有效页数的精确判定留待逐页类型标注。没有用全文平均长度掩盖中间缺失。

### 2.1 九篇中间零文本件的图像核验

{table(['报告 ID','观察类别','抽查物理页','处置建议'],visual_rows)}

其中 5 篇可见图像文字而缺少可用文本层，1 篇同时出现 PDF 语法/xref 错误，3 篇是真正渲染空白页。对损坏件另用 Poppler 核对第 18 页仍空白，排除仅 PyMuPDF 单一渲染器表现的解释。图像证据与核验范围写在 `visual_review.json`，只对抽查页做目视结论；没有宣称已人工确认所有 407 篇疑似件。

最明确的核心分析缺失案例是 `AP202406281637000781`（兆易创新）：33 页，中文提取总数 2063；第 11 页可见完整经营分析，提取只有 8 个字符。FTShare 下载同 report_id 的 SHA256 与本地一致，缺失文本层不会因换下载源自动恢复。`AP202301131581982411` 第 2 页是少量中文加大量数值的财务表，是低中文字数的已核验误报示例。

另有 `AP202411011640673069` 元数据 31 页、本地 29 页，但最后一页页脚为 29/29；应标记元数据冲突，不能据此直接宣称丢了 2 页。

### 2.2 过滤与截断定位

- `parse_pdfs.py`：逐页 `get_text('text')` 后合并，无全文截断；`risk_section` 的 1500 字上限只影响单独风险字段。旧解析不做 OCR，也不保留逐页质量指标，因此默默接收扫描/图像化页。
- `make_annotation_pilot.py`：`rating_history` 状态机存在潜在跨块误删风险，但实测 {s['history_dropped_reports']} 篇均国金证券，{len(drops)} 个删除块均在倒数第二页：{appendix_only}；总删除长度每篇至多 {int(docs.history_dropped_chars.max())} 字，内容为市场评级表/历史推荐/来源，未见经营分析误删。未闭合 {s['history_unclosed_reports']} 篇。遮蔽和空白合并之外，原 ZIP 未另做长度预算。
- `make_modeling_table.py`：`text[:8000]` 硬截断 {s['modeling_8000_truncated']} 篇；这是长报告丢后文的确定性原因。旧 `sample_annotation.csv` 携带截断字段，还含评级与 Alpha，不能当新版盲化交付包。
- `prepare_llm_inputs.py`：继承 `blind_blocks`，再按句/逗号过滤股价和正式评级并选择片段，默认序列化预算 12000 字。全库重算有 {s['llm_budget_omitted']} 篇遗漏至少一个安全片段；已经落盘的 `dev.jsonl` 为 2574 篇，其中 400 篇预算未全覆盖。即使未超预算，敏感句过滤也会删除部分文字。它不是原始全文，亦不等于人工完整盲标材料。

## 3. 十五篇试标包核对

{table(['报告 ID','物理页','全文中文数','评级附录删除字符','盲化正文字符'],pilot_rows)}

所有 15 篇均未触发中间 <80 中文字符页；所有 ZIP 正文均与当前函数再生成结果一致。37 页艾森股份报告的第 15 页经营分析同时在源 PDF、原始全文和完整盲化段落中；默认 LLM 预算只留下其中一部分。这里的“未发现缺失”不是对每幅图表文字完整抽取的认证。

## 4. FTShare 实际账号探查

鉴权仅从本地读取，没有硬编码或输出明文。实际 `project/.env` 是目录，密钥在 FTShare `.textClipping` 的 UTF-8 plist 字段；脚本兼容普通 dotenv 文件和系统环境变量。凭据没有写入输出 JSON。请求路径来自官方文档，不试猜未公布的预测接口。

{table(['能力','实际状态','返回行数/页数','GET 路径'],api_rows)}

`ok` 表示 HTTP 与业务状态成功且该次非空；`empty` 表示接口成功但该次查询无记录，不等于无权限。单一股票/日期小样本不保证历史全覆盖。本轮下载 3 份探查 PDF，其中 1 份为项目期外技术探针、1 份为全市场历史探针、1 份为已知半导体异常件；它们独立存于 `data/external/ftshare_probe/`，未并入研究池。

每个接口已打印字段结构与最多 2 条样例，详见 `data/external/ftshare_probe/summary.json`；非分页接口返回的行数可能多于 2，但仅持久化 1–2 条样例和字段结构，不做全市场批量拉取。

- 研报字段：report_id、report_time、report_title、report_institution、report_rating_name、last_report_rating_name、rating_change、rating_researcher、url_hash；正文通过 url_hash 下载 **PDF**，本次未发现独立结构化正文接口。
- 分析师预测/一致预期：在已发布官方目录 {probe['catalog']['published_catalog_nodes']} 个节点中，专用标题命中数 {len(probe['catalog']['analyst_forecast_title_matches'])}。结论是“公开目录未找到，未验证可用”，不是证明供应商内部绝无该数据。研报 PDF 中的明确财年预测表可后续抽取；接口的上市公司业绩预告不能替代分析师预测。
- 实际财报：income 样例有 year、report_type、publish_date、report_form_type、t_revenue、n_profit、parcomp_n_profit。样例 2025 年归母利润 398550840.03 元，正式披露日期 2026-04-25；另一个 2025 q3 记录却是合并调整、日期 2026-10-31。默认取较新调整版本，**不能把这个日期当 2025 三季报首次披露日**。EPS 需由快报/正式财报同口径补充，利润表样例未返回 EPS。
- 行业：801081.SI 返回 364 条当前有效归属记录（非去重股票数），包含三级代码/名称与 inDate/outDate，但文档明确是当前有效记录，不能还原全部历史调出者；2025-12-31 概况查询为空，2026-06-23 非空。
- 评级/日期：样例本次与上次评级相同但 rating_change=首次覆盖，不能只用此枚举认定维持；历史列表样例平台日期与 PDF 落款不完全一致，需双日期留痕。

### 4.1 与现有行情小样本交叉核对

{table(['接口','交易日','FTShare 收盘','本地收盘','相对差'],cross)}

申万指数样例完全相等，中证指数只有本地两位小数的舍入差。股票前复权绝对水平约有 0.08%–0.09% 差异，原因尚未确认；不能把它直接判成任一来源错误，也不能未经复权基准/分红核对就拼接价格。两日样例收益亦不完全相等，应在补采阶段查证。日线请求使用 Asia/Shanghai 毫秒时间戳，避免 UTC 跨日。

官方来源：[研报列表](https://market.ft.tech/gateway/doc/p/g7615auf)、[利润表](https://market.ft.tech/gateway/doc/p/dv3kxyb2)、[业绩预告](https://market.ft.tech/gateway/doc/p/zl1f9z4u)、[行业成份](https://market.ft.tech/gateway/doc/p/os0w8opk)、[股票 K 线](https://market.ft.tech/gateway/doc/p/owq0364i)。本次调用保存了公开文档快照，文档与实际响应分别留证。

## 5. 补采与 A/B/C 设计交付

详细可审阅方案见 [STEP1_DATA_PLAN.md](STEP1_DATA_PLAN.md)，包含 CSMAR 子库/表名/最少字段、首次披露版本、防泄露边界、配对条件与盲化规则。建议 CSMAR 补分析师单篇预测、首次财报/披露日期和历史申万三级归属；一致预期作可选补充。未验证校园网当前权限，未编造内部英文表号。

A 建议 15 对：Case 的 alpha_20 ≤ -10pp 且归母利润 surprise_pct ≤ -10%；Control 的 alpha_20 ≥ -2pp 且 surprise_pct ≥ -5%。同季度、同三级细分、同实质报告类型、发布差 ≤10 交易日，无放回匹配。以上是经济幅度阈值，不是统计显著性证明。

可行性粗筛仅供估量：旧行情中，发布于 2024-07-01 以前、中文 ≥1000、中文占比 ≥20%、中间无 <80 中文页、评级与上次相同且为买入/增持、20 日 Alpha 非空者 {len(preliminary)} 篇，其中 Alpha ≤ -10pp 为 {int((preliminary.alpha_20<=-.1).sum())} 篇。**这不是已选 Case 数**：尚未核对预测与实际、报告实质类型、重复文档、历史细分、首次披露日期及标签跨界，最终数量可能明显减少。

A/B 在文档组层面零重叠；C 按定义是完整底座，无法同时与 A/B 数学互斥，必须用用途/时间角色隔离。B 只依赖发布前特征，开发期部分先预留再从其余报告挖掘 A；C 在评分冻结后再合入未来结果。旧 15 篇跨越拟定测试期，继续用于校准时必须登记暴露并从严格样本外主检验剔除，不能照旧把 2024H2–2025 全部称为未见测试。

## 6. 复现与本轮边界

从 `project/` 执行：

```sh
.venv/bin/python src/diagnose_text_integrity.py
.venv/bin/python src/probe_ftshare.py
.venv/bin/python src/make_step1_report.py
```

PDF 诊断按文件 SHA256、存量文本 SHA256 与程序版本逐篇缓存；中断后重跑复用相同输入，`--refresh` 强制重算。API 探查对成功/空响应按请求指纹复用，错误状态重试；缓存包含观测时间，核查最新权限用 `--refresh`。没有给 FTShare 上传本地 PDF、文本或研究标注，只提交必要证券代码、报告哈希和日期查询参数。

旧报告首次覆盖前备份为 `data_quality_report_legacy.md`。本报告不会替换完整性审查后的合格池，也不声称已完成批量数据工程。等待用户确认步骤 1 的方案及阈值后再进入步骤 2。
"""
    path = DOCS_DIR / "data_quality_report.md"
    backup = DOCS_DIR / "data_quality_report_legacy.md"
    if path.exists() and not backup.exists():
        backup.write_bytes(path.read_bytes())
    temp = path.with_suffix(".md.tmp")
    temp.write_text(content,encoding="utf-8")
    temp.replace(path)
    print("Generated docs/data_quality_report.md")


if __name__ == "__main__":
    main()
