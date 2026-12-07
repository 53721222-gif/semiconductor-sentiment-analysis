# 步骤 2 运行说明

全部命令从 `project/` 执行，也可使用解释器和脚本的绝对路径从其他目录执行。主配置为 `config/stage2.json`，seed=42；开发/测试边界为 2024-07-01。

## 2A：已执行的流程

```sh
.venv/bin/python src/run_stage2.py --stage 2a
```

依次调用：只读快照与 FTShare 补采 → 全量页块解析、保守门禁与文档去重 → 同起止日期 Alpha → 先预留 B、生成完整盲化输入 → CSMAR 到件检测 → 自动质量报告。

- 旧版：`data/backups/pre_step2/`，独立文件副本、0444 权限与哈希清单。未修改旧 `report_texts.csv`、`analysis_panel.csv` 和试标 ZIP。
- 补采：`data/raw/ftshare_backfill/`。固定 targets、列表缓存、下载 manifest；SHA256/URL hash 已知相同时复用，已完成文件不重复下载。
- 页块原文：`data/processed/v2/pages/`，每篇 JSON 保留完整原文及来源页块，含声明页和图表页，没有长度预算或 OCR 混入。
- 合格/隔离：`v2/qualified_reports.csv`、`v2/quarantine.csv`。自动规则保守放行，待核验项隔离；不是人工证明每页完整。文本层稀疏的图像件不能靠相同页码指纹去重。
- 元数据：`data/raw/reports_metadata_v2.csv`、`v2/report_metadata.csv`。原 report_id 保留，另加 document_group_id，重复文档只取合格代表。
- 收益：`v2/alpha_panel.csv`。仅现有主行情；股票/中证/申万/沪深300 同实际建仓及退出日期。缺失不填零。
- B：`v2/samples/B_reservation.csv` 冻结 120 篇，每年40、记录入样概率和设计权重；其开发期部分先于 A 预留。正式 ZIP 是 `v2/samples/B_blind.zip`，仅向标注员交付 ZIP，不要交付整个数据目录或 reservation。
- C：`v2/samples/C_features.csv` 为发布前特征/角色；`C_scoring_inputs.jsonl` 才是评分器输入，含全部段落，不含评级元数据或结果。完整结果只在独立流程读取。
- B/A 映射与页块审计：`data/restricted/`，目录0700、文件0600；不打入 ZIP。首次 A 尚未生成。

可单独复现各步：

```sh
.venv/bin/python src/backfill_ftshare.py
.venv/bin/python src/parse_reports_v2.py
.venv/bin/python src/build_panel.py
.venv/bin/python src/prepare_samples_v2.py
.venv/bin/python src/ingest_csmar.py --check-only
.venv/bin/python src/make_step2_report.py
```

CSMAR 后到不会改变 B。若发布前质量规则/特征池发生变化，程序拒绝静默重抽 B；需显式版本化新的实验，而不是覆盖已用过的盲测集。

## 2B：导出到件后一键运行

将 5 张必需 CSV 和字段说明放入 `data/external/csmar/`，运行：

```sh
.venv/bin/python src/run_stage2.py --stage 2b
```

接口支持编码、中文字段/单位头行和字段字典自动探测，详见该目录 README。缺表退出码2；有语义缺口则生成 intake_report 和逐报告状态，不强算 Miss。不要把缺表返回码视为数据处理完成。

输出：

- `v2/csmar/intake_report.json`：实际文件哈希、识别角色、字段映射、编码、说明文件和歧义。
- `v2/csmar/{forecast,income,releases,industry,dictionary}.csv`：规范化表；无法确认科目或单位的行不会成为 A 的有效结果。
- `v2/earnings_miss.csv`：同篇预测、明确财年、同合并归母利润口径、首次实绩日期/版本、绝对与相对意外、缺失原因。
- `v2/samples/A_blind.zip`：有实际配对时生成 A001–A030（不足15对时按实际数量编号），不含日期、公司名、评级、组别、收益、实际财报结果；混合块保留声明前的经营风险，禁止整页附录误删正文。
- `data/restricted/A_mapping.csv`：配对键、Case/Control、匹配档位、原始 ID 和结果。
- `v2/samples/ABC_summary.json`：收益/业绩阈值不变情况下，各匹配档位数量、跨界清退后实际候选和配对数、A/B 组重叠验证。
- `data/restricted/C_outcomes.csv`：全量 C 的独立事后结果；不进入 C 评分输入。

A 主筛：发布日、20日退出日、实际首次披露日均 <2024-07-01；明确维持买入/增持；Case alpha20≤-10pp 且 Miss≤-10%；Control alpha20≥-2pp 且 Miss≥-5%。同季度、同实际类型、同预测财年、实际披露期限差≤45天，先三级/±10交易日。不足10对才放宽到三级/±20；仍不足10再到二级/±20。每档达到10对则停止放宽，最多15对。如实保留不足数，不放宽收益或 Miss。

没有共同报告 ID 时，仅允许股票+明确报告日期+机构键唯一对应一个文档组；同机构同天多报告歧义不猜配。首次实际值不能用“最新调整值+最早公告日期”拼凑，净利润不能自动视为归母净利润。业绩已在报告前披露的年份会跳过，零/近零预测不进入相对阈值。

## C：评分冻结后才合并结果

先使用 `C_scoring_inputs.jsonl` 完成全量评分。评分 CSV 至少含 report_id、input_hash、score 或 HCS；规则文件记录固定提示词、模型版本、维度和阈值。冻结：

```sh
.venv/bin/python src/freeze_scoring.py --scores results/c_scores.csv --rules config/locked_scoring_rules.json
.venv/bin/python src/run_stage2.py --stage 2b --join-c-outcomes
```

程序核对全部 C 报告覆盖、逐篇输入哈希、冻结文件哈希，未锁定时拒绝合并。严格样本外分析只用 strict_oos_eligible=true；开发期训练还需核对 development_alpha60_available / development_earnings_available，不能用跨界标签校准早期规则。A 不能计入正式 F1；B 的正式指标应按设计权重报告，不能用 B 的结果重新调参后仍称其为盲测。

验证：

```sh
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/python src/verify_stage2.py
```

测试中的预测/业绩和停牌数据是独立构造的临时夹具，不会写入研究面板；本轮没有调用大模型评分接口。
