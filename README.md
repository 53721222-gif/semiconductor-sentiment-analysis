# 半导体行业研报“隐性保守”情绪的抗干扰识别

GitHub 仓库包含代码、提示词、文档、最终结果表与图，以及 `data/paper/` 中的脱敏离线复现数据。原始研报、数据库文件、私有映射、调用响应缓存、备份、虚拟环境和本地 `.env` 不上传；这些文件在原工作区保留。克隆仓库后可按下方命令离线复现已冻结实验，历史数据采集流程需要另行获取原始数据。

## 助教入口：已冻结实验的离线复现

报告见 [PDF 草稿](docs/FINAL_REPORT_DRAFT.pdf) 和 [Markdown 源稿](docs/FINAL_REPORT_DRAFT.md)。正文按 A4、11pt 排版，图表计入正文。以下命令从含 README 的目录执行，使用 Python 3.12（项目验收环境 3.12.15）。首次安装依赖需网络或本地 wheel，之后复现全程使用本地数据，无需 API Key、校园网或配置 .env。抽样种子为 42，离线复现使用已锁定的样本和观测。

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python scripts/submission.py --offline
```

一次重建 B 组七种方法的未加权和 IPW 指标、C 组实证 CSV、Markdown 摘要及四幅 300 DPI PNG。耗时通常为数十秒，依赖安装和字体首次建缓存另计。B 的合法弃判计入覆盖率，仅对有效预警计算分类指标。缺少缓存、样本不齐或校验失败会报错；离线复现不会补调 API。

| 路径 | 内容 |
|---|---|
| docs/FINAL_REPORT_DRAFT.md、同名 PDF | 论文、分工与 AI 使用记录 |
| src/、prompts/v1.1.1/、config/ | 数据与评分实现、冻结提示词和外置词典 |
| data/paper/ | 教学提交目录内的 B 逐篇已核验预测 JSONL（含标签、设计权重、调用质量计数）、冻结后 C 的最小分析字段 CSV 及 SHA256 清单；另附评级分布、A023 案例和一致性来源节选 |
| results/v2/v1.1.1/evaluation/B/all/metrics.csv | 文本识别表 |
| results/v2/v1.1.1/empirical/ | 实证摘要、覆盖率、检验、回归、分档、成本 |
| results/v2/v1.1.1/figures/ | 01 文本、02 收益、03 分档兑现、04 年度差 |

工作区内同一命令从五组 B 原始调用缓存逐段重验，并按 C 锁及合表回执重新生成实证。精简提交目录从经核验的逐篇观测重新计算指标，保留首次 Schema、引文数量及匹配数；不分发原始研报、数据库整表、分析师联系字段或 API 响应全文。数据采集及首披核验见 [数据质量报告](docs/data_quality_report.md)。需要从原始数据重建时，按下文工作区流程，在有相应数据库和研报使用权限的环境获取数据。在线环境在本地配置 LLM_API_KEY、LLM_BASE_URL、LLM_MODEL；提交包不需要凭据文件。

## 提交前自检

在原工作区运行以下命令，目标须为尚不存在的目录。它先回查冻结来源，再按允许清单复制代码和生成脱敏数据，在独立目录无密钥实跑复现，逐表对照已验收 CSV，最后再扫描文件。检查覆盖 .env、常见明文密钥特征、意外的大文件及报告以外的 PDF。敏感值不写入日志。不要压缩整个工作区。下列命令在项目已有 Python 环境下执行。

```bash
.venv/bin/python scripts/submission.py --stage ../课程提交待核
```

在准备好的提交目录中，可用目录外的 Python 环境执行 `python scripts/submission.py --check` 复查。将填好组号、姓名、学号及分工的最终 PDF 放回 docs/FINAL_REPORT_DRAFT.pdf 后再检查，按“组号_选题二_项目名称.zip”压缩经过检查的目录。互评由每位同学单独保密提交。组内另一位成员请记录异机复现日期、环境、退出码与表格核对结果。

---

## 工作区历史数据与阶段入口

### 原始工程目录

```
project/
├── README.md                     # 本文件
├── requirements.txt
├── src/
│   ├── config.py                 # 路径、接口地址、参数常量
│   ├── http_utils.py             # 限速/重试/断点续传/PDF 校验
│   ├── collect_reports.py        # 采集研报元数据（个股 + 行业）
│   ├── download_pdfs.py          # 下载研报 PDF
│   ├── parse_pdfs.py             # PDF 文本抽取 + 风险提示章节定位
│   ├── collect_prices.py         # 个股前复权行情 + 行业/市场指数
│   ├── build_panel.py            # 事件日 + 未来 5/20/60 日 Alpha 面板
│   ├── make_modeling_table.py    # 面板 + 文本截断 → 建模宽表
│   ├── make_sample.py            # 分层抽样 120 份标注样本（seed=42）
│   ├── fetch_missing_pdfs.py     # 断点补下缺失 PDF（长退避）
│   └── make_data_report.py       # 数据质量报告
├── data/
│   ├── raw/
│   │   ├── reports_metadata.csv          # 3,259 份个股研报
│   │   ├── industry_reports_metadata.csv # 1,505 份行业研报
│   │   ├── pdfs_manifest.csv             # 下载状态清单
│   │   └── pdfs/                         # 研报 PDF（约 2.2 GB，不随提交包分发）
│   └── processed/
│       ├── report_texts.csv              # 全文 + 风险提示章节（52 MB）
│       ├── stock_prices.csv              # 个股日线（前复权）
│       ├── industry_index.csv            # 931865 / 801081 / 000300
│       ├── stock_list.csv                # 股票清单与行情可得性
│       ├── analysis_panel.csv            # 每份研报一行：事件日与未来收益
│       ├── panel_summary.json
│       ├── data_metrics.json             # 质量指标（机器可读）
│       ├── modeling_table.csv            # 面板 + 截断文本，建模直接可用（37 MB）
│       └── sample_annotation.csv         # 120 份分层样本 + 空白标注列
└── docs/
    ├── DATA_COLLECTION.md        # 来源、接口参数、清洗口径、复现步骤
    ├── DATA_DICTIONARY.md        # 全部字段说明与派生指标约定
    └── data_quality_report.md    # 自动生成的数据质量报告
```

## 2. 环境与依赖

- Python 3.10+（本地 3.14.9 验证）；`pip install -r requirements.txt`
- `baostock` 为纯 Python 包，若安装受限可用：
  `pip install --no-deps --target vendor baostock`，运行时把 `vendor/` 加进 `sys.path`
  （`src/collect_prices.py` 已做自动探测）。
- 不需要任何付费数据库账号；数据采集模块使用公开接口。
- 无需 API Key；仅在线模型评分需要本地密钥，配置见阶段 3。

## 3. 快速开始（直接用现成数据）

```python
import pandas as pd
panel = pd.read_csv("data/processed/analysis_panel.csv", dtype={"stock_code": str},
                    parse_dates=["publish_date", "t0_date"])
texts = pd.read_csv("data/processed/report_texts.csv")
df = panel.merge(texts[["report_id", "text", "risk_section"]], on="report_id", how="left")
print(len(df), df["alpha_20"].notna().sum())   # 3259 3193
```

- 建模样本：`analysis_panel.csv` 中 `alpha_5/20/60` 非缺失的 3,193 份研报；
- 文本评分输入由 `src/prepare_llm_inputs.py` 从 `report_texts.csv` 全文生成；
- 排除项：北交所 920179、920139 无行情，面板中 `t0_date` 为空，分析时剔除。

## 4. 复现全部步骤

```bash
cd project
python src/collect_reports.py             # 元数据     ~1 min
python src/download_pdfs.py --workers 3   # PDF 下载   ~60–90 min（站点限流，可中断续传）
python src/parse_pdfs.py --workers 8      # 文本解析   ~3 min
python src/collect_prices.py              # 行情       ~6 min
python src/build_panel.py                 # 面板       ~1 min
python src/make_data_report.py            # 质量报告   ~1 min
```

脚本全部使用相对路径，可从任意目录以 `python -m src.xxx` 之外的方式直接运行；
重复运行会覆盖输出，`download_pdfs.py` 会跳过已存在文件。
数据采集与面板构建不含随机过程；后续若做抽样标注，请固定 `random_state=42`。

## 5. 样本与口径速览

| 指标 | 数值 |
| --- | --- |
| 个股研报 | 3,259 份，157 只股票，39 家机构，2023-01-03 ~ 2025-12-31 |
| 评级分布 | 买入 2,353 / 增持 801 / 缺失 85 / 持有 11 / 中性 9 |
| 目标价覆盖 | 9.0%（不宜作主因变量） |
| PDF 全文 | 2,752 份，覆盖率 84.4%；解析 2,751 份，风险章节定位 97.2% |
| 行情 | 155 只个股前复权日线（2022-01-04 ~ 2026-06-30） |
| 面板 | 3,259 行，3,193 行有事件日与 5/20/60 日 Alpha |
| Alpha 均值 | 5 日 −0.26%、20 日 −0.45%、60 日 −0.35%（相对中证半导体 931865） |

## 6. 与作业要求的对应

- **数据可复现**：接口、参数、清洗规则、随机性说明均记录在 `docs/DATA_COLLECTION.md`；
- **数据字典**：`docs/DATA_DICTIONARY.md` 覆盖全部字段与 HCS/GAP/ΔHCS 派生约定；
- **质量报告**：`docs/data_quality_report.md` 与 `data_quality_report.md` 同源，数字由
  `src/make_data_report.py` 自动生成，可用于报告"数据与样本"章节；
- **提交边界**：PDF 原文体量大且涉及第三方版权，提交包只含元数据、解析文本与行情面板；
  需要 PDF 时运行 `download_pdfs.py` 即可复原。

## 7. 已知限制

1. 目标价字段缺失约 91%，实证应以评级、EPS/PE 预测与文本信号为主；
2. PDF 覆盖率 84.4%：2023/2024 年 100%，2025 年仅 48.8%（下载按时间顺序，站点限流卡在最新部分）；
3. 研报发布时刻未披露，事件日统一取发布日之后首个交易日（保守，无前视）；
4. 部分 PDF 为英文（招银国际等）或含图表轴标签噪声，LLM 输入前建议清洗/截断；
5. 北交所 2 只股票无行情，已在面板中自然缺失。

## 8. 历史阶段 3 · 旧版接口归档

在项目根目录执行，使用 Python 3.10+。首次可用 `uv venv --python 3.12 .venv`、`uv pip install --python .venv/bin/python -r requirements.txt` 创建环境，也可用现有环境安装相同依赖。以下命令中的 `python` 指该环境的解释器。

### 本地配置

环境变量优先。通常将 `.env.example` 复制为项目根目录的 `.env` 并在本机填写。若 `.env` 已是目录，复制到目录内的 `.env`，即 `.env/.env`，原有文件可保留。引擎只读取这一个约定的 dotenv 文件。切换服务时同时更新 `LLM_BASE_URL`、`LLM_MODEL` 和该端点的 `LLM_API_KEY`。默认使用用户指定的 `https://api.deepseek.com` 和 `deepseek-chat`。若别名不可用，将模型名改为账户支持的 ID；交大地址为 `https://models.sjtu.edu.cn/api/v1`。端点后缀由客户端拼接。[DeepSeek 接口说明](https://api-docs.deepseek.com/) · [交大接口说明](https://apps.hpc.sjtu.edu.cn/posts/claw-guide-sjtu-api)

### 三篇开发集烟雾测试

```bash
python src/prepare_llm_inputs.py --split dev --limit 3
python src/run_baselines.py --split dev --limit 3
python src/run_llm_eval.py --split dev --limit 3 --group full
python src/run_llm_eval.py --split dev --limit 3 --group full --offline
```

前两步可以离线执行。第三步在本地配置密钥后调用服务。第四步从本地真实缓存重建结果；缺失或核验失败时输出每个报告的状态并返回退出码 2，全部有效时返回 0。首次无缓存执行第四步会列出三个缺失 ID，首次合格率记 null。单元检查使用 `python -m unittest discover -s tests -v`。

### 数据口径与实验组

- 先按非空、全文中文占比 ≥20% 筛选。开发集在生成和消费端均读取 `sample_annotation.csv` 的 120 个唯一 ID 并排除，随后按固定种子 42 的稳定哈希排序再取 limit。新生成的限量文件有独立名称；不加 limit 时读写完整分组。显式 `--split all` 包含预留候选，适用于冻结后的全语料推断。
- 输入仅取全文以及元数据白名单中的目标公司名。直接调用试标包的 `blind_blocks`，保留原 `Pnnn`。对编号段落再去除含正式评级、目标价和行情字段的句或分句；发给模型的每个片段都能在该原段落精确定位。长文先从经营、预测估值、风险提示抽取具体变化及首中尾片段，再按原文顺序填充预算。同一段可对应多个片段，引文不得跨片段。默认预算 12,000 **字符**，包含文档 JSON 和章节标签，系统提示与输出额度单独计算。用 `--budget` 重建相同范围会更新该底稿；`input_hash` 标识内容。保留 `safe_spans` 与 `selected_spans` 供审计。章节分类属于文本启发式，长文仍可能遗漏细节。
- B0 按显性评级分档：买入 0、增持 1、持有或中性 2、减持 3、卖出 4；分数 ≥2 预警，缺失时弃判。B1 对同一底稿逐片段匹配外置负面词典，长词优先、匹配不重叠；千字密度为 1,000 × 命中数 / 片段非空白字符数。初始阈值为每千字 2 次，属于 v0.1 约定，冻结前可在开发材料上校准。两组 `score` 保留各自量纲，HCS 与五维列留空。
- 完整组 `full` 使用锚点、章节提示、语义反例和逐条证据。`ablate_section` 仅撤去章节标签及其处理指令，共同预算抽段仍保留；`ablate_semantic` 仅撤去五类噪声规则与示例；`ablate_evidence` 仅撤去证据生成与核验。`b2_zero_shot` 只给出五维名称、评分范围与输出结构。五组共用同一文本，支持相同 `--group`、`--temperature`、`--max-tokens` 参数。所有组严格校验对应 Schema，证据组要求 2–5 分有指定段号内逐字引文，1 分的证据数组为空。格式或证据失败的报告不生成 HCS 与二元预警。合格报告用 `5 * (sum(D1..D5) - 5)` 和 `max(D1..D5) >= 3` 聚合。
- 每次 HTTP 尝试单独追加并刷盘，记录原始服务响应、用量、耗时、重试计数与校验。429、暂时性服务错误、连接故障及无效输出采用有限退避重试；同批显式拒绝请求时保存进度并停止继续发送。默认每篇每次启动至多重试两次；再次在线运行会跳过成功键、重试失败键。一个实验组同时只允许一个写入者。无 Key 回放随交付包提供真实 JSONL、同版底稿、模板与运行配置。缓存键区分端点、模型、温度、输出上限、输入哈希、实际消息哈希、实验组、Prompt/Schema 版本及内容哈希。
- 汇总同时给出首个模型回复的 JSON 语法通过率与首次 Schema 通过率，以收到模型内容的报告为分母。无回复和缓存缺失单独计数；核对 `statuses`、`first_response_count` 与总篇数。证据检查是逐字存在性核验；语义是否支持评分由人工评估。用量字段保留服务端返回值，缺失留空。

### 文件位置

```text
config/negative_terms.json          B1 词表与阈值
prompts/experiments.json            v0.1 版本与五个实验组的组装方式
prompts/*.txt、*.schema.json        锚点、抗噪规则、输出契约
src/prepare_llm_inputs.py           构建带段号共同输入
src/run_baselines.py                运行 B0/B1
src/run_llm_eval.py                 批量调用、断点续跑、离线汇总
src/llm_client.py                   兼容端点与本地凭据加载
src/verify_outputs.py               Schema、逐字引文及 HCS 校验
data/processed/llm_inputs/          按 split 与 limit 生成的盲化底稿
data/cache/llm/<group>.jsonl         真实调用后生成的逐次尝试记录
results/stage3/baselines-*.csv      每篇每种传统基线一行
results/stage3/<范围>/<实验组>/      run.json、在线/离线结果 CSV 与汇总 JSON
```

15 篇试标仲裁后，先同步人工指南、`anchors.txt`、`noise.txt`、`evidence.txt`，若调整章节规则则同步 `sections.txt` 或输入切分；字段契约变化时更新对应 Schema。最后在 `experiments.json` 提升版本并冻结，重新生成受影响底稿和评分。

## 阶段 3A · v2

在 project 目录运行。A/B 从 samples 下的原段号盲文读取，C 从 C_scoring_inputs.jsonl 读取。B0 单独从评级元数据取值。B1 和 full 共享相同的可见段落。每篇最多取 12,000 个文本字符。覆盖模式为经营、预测估值和风险段保留位置，再按原顺序补齐。硬截断组使用相同的基础盲化与字符预算。实验组合见 prompts/v1.1/experiments.json。

若 .env 是目录，在 .env/.env 中按 .env.example 的字段填写配置。若 .env 是普通文件，直接编辑该文件即可。致远一号使用相应端点、校园账户可用的模型 ID 和密钥。环境变量优先。

```sh
source .venv/bin/activate
python -m pip install -r requirements.txt
python src/run_baselines_v2.py
python src/analyze_set_a.py
python -m unittest discover -s tests -p 'test_stage3*.py'
python src/run_llm_eval_v2.py --dataset A --exp full --limit 5 --workers 2
```

五组校准与离线复现命令如下。失败的组可用相同参数续跑，缓存按请求与规则哈希识别。

```sh
run_groups() {
  for exp in full b2_zero_shot ablation_no_section ablation_no_antinoisy ablation_no_evidence; do
    python src/run_llm_eval_v2.py --dataset "$1" --exp "$exp" --workers 2 --rpm 30 || return 1
  done
}
run_groups A && python src/evaluate_text_v2.py --dataset A --offline
```

确认 A 的分歧复盘完成后，若改动提示词、模型或评分实现，重新运行上一步。冻结时逐组重放当前配置的完整 A 缓存。B 只在确认冻结后运行。

```sh
python src/run_llm_eval_v2.py --dataset A --freeze-rules &&
run_groups B &&
python src/evaluate_text_v2.py --dataset B --offline
```

results/v2/cache 保存逐次请求日志，scores 保存预测与运行参数，evaluation 保存 metrics.csv 和 F1 图。离线交付保留缓存、scores 下的 run.json、development_freeze.json、传统基线及对应版本代码和输入。对 A 或 B 执行 evaluate_text_v2.py --dataset A 或 B 并加 --offline 即可重建该组指标和图。冻结 C 全量分数仍须单独运行 src/freeze_scoring.py。

二元任务按有预测的报告计算，同时报告有效覆盖率。B0 对缺评级弃判，B1 每千非空白字符命中至少 2 次预警。B 的 design_weight 行以抽样设计权重加权混淆计数、误差和秩相关。五维相关取 Spearman，常数维度留空。首次 JSON 和 Schema 合格率以收到模型内容的报告为分母，引文率按引文条数计算，同时报告首次和最终返回的核验率。无引文或无可评维度时留空。耗时累计同一篇的各次 HTTP 请求，不含等待配额的时间。总 token 优先采用 API 用量，缺报时按发送与返回文本长度估算。A/B 中 label_source 为 gpt_v1.1 的参考标签属于模型标注，论文应单列独立人工复核情况。

## 阶段 4 · C 评分冻结、事后合表与离线实证

等待 C 全量评分进程结束，并确认最终的 v1.1.1/scores/C/full/results.csv 已经写出。若评分进程因最终存在 invalid_output 返回 2，查看该次运行的 summary.json。以下三条命令独立于评分进程的退出码，从 project 目录执行。

```bash
.venv/bin/python src/freeze_scoring.py &&
.venv/bin/python src/run_stage2.py --stage 2b --join-c-outcomes &&
.venv/bin/python src/analyze_stage4_empirical.py --offline --figures
```

冻结器使用全体 C 输入原文哈希及完整报告编号集合，检查 full 分组、开发规则摘要、分数、HCS 和预警公式。仅接受 ok 和已完成的 invalid_output，后者的预测字段须全部为空。锁中的 n、n_ok、coverage、failed_report_ids 可用于报告。重复运行可核验同一锁；不同评分版本另行归档。合并入口只读取已锁定的评分副本和已存在的 C_outcomes.csv，输出保留全体报告，一对一匹配，并记录合表及锁的摘要。

实证从 results/v2/v1.1.1/baselines/C.csv 校验 B0/B1 的输入哈希，将缺评级保留为缺失。results/v2/v1.1.1/empirical/ 中的 summary.md、coverage.csv、group_tests.csv、means.csv、regressions.csv、incremental.csv、monotonicity.csv、quintiles.csv、correlations.csv、costs.csv 可离线重新生成。OLS 控制可用年份、申万三级行业固定效应，标准误按股票聚类。分行业检验保留原始申万代码。报告级 t 与 U 检验按两侧计算，各自输出统计量和 p 值。指标按各自可用分母计算。

单篇预测子样本要求可定位的同篇归母净利润预测及合法的预测日期。业绩兑现进一步要求同会计期、首发数值已核实、首发日在研报可用日之后。严格样本外限定 2024-07-01 起的 strict_oos_eligible 且 role=C_prediction。HCS 档位预先固定，弱阴性单列；分位数遇并列保留同分同组。组间 Alpha 差是等权报告事件收益差。需要估算金额时可给实证脚本同时传入 --input-price 和 --output-price，按实际有效的每百万 token 同币种价格填写。

只重绘四张图可运行 ` .venv/bin/python src/make_paper_figures.py --offline `；加 --only-b 仅使用已有 B 盲测 CSV，评分期间也可运行。图片统一为 300 DPI PNG。
