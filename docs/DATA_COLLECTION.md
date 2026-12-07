# 数据采集说明（Data Collection）

本文件记录半导体研报"隐性保守"情绪项目的**全部数据来源、接口参数、清洗口径与复现方式**，
供组内复现与报告"数据"章节引用。所有数据均来自公开网页接口，仅用于课程作业研究。

## 0. 总览

| 数据集 | 来源 | 采集方式 | 时间范围 | 规模（截至 2026-11-30） |
| --- | --- | --- | --- | --- |
| 个股研报元数据 | 东方财富研报中心 | JSON API 分页 | 2023-01-03 ~ 2025-12-31 | 3,259 份 / 157 只股票 / 39 家机构 |
| 行业研报元数据 | 东方财富研报中心 | JSON API 分页 | 同上 | 1,505 份 |
| 研报 PDF 全文 | 东方财富研报附件 | 直链下载 | 同上 | 2,752 份，约 2.2 GB |
| 个股日线行情 | BaoStock | Python SDK | 2022-01-04 ~ 2026-06-30 | 139,736 行 / 155 只，前复权 |
| 行业与市场指数 | 中证指数、申万研究、BaoStock | HTTP / SDK | 同上 | 931865、801081、000300 共 3,248 行 |
| 文本与面板 | 自建 | 解析 + 计算 | — | report_texts、analysis_panel |

## 1. 研报元数据（东方财富研报中心）

- 接口：`https://reportapi.eastmoney.com/report/list`
- 关键参数：
  - `industryCode=1036`（东方财富行业分类下的"半导体"）
  - `qType=0` 个股研报；`qType=1` 行业研报
  - `beginTime=2023-01-01`、`endTime=2025-12-31`
  - `pageSize=100`，`pageNo` 递增翻页
  - 请求头需带 `Referer: https://data.eastmoney.com/report/`
- 清洗：
  - `report_id`（原始字段 `infoCode`）去重；
  - `publish_date` 统一为 `YYYY-MM-DD`；
  - `stock_code` 补足 6 位字符串（保留前导 0）；
  - 数值字段空串转缺失，不做插值；
  - 评级保留原始中文名 `rating`（买入/增持/中性/持有/减持/卖出），并保留 `rating_value` 与原始文本 `rating_raw`。
- 输出：`data/raw/reports_metadata.csv`、`data/raw/industry_reports_metadata.csv`

## 2. 研报 PDF 全文

- 直链规则：`https://pdf.dfcfw.com/pdf/H3_{report_id}_1.pdf`
- 下载策略（`src/download_pdfs.py`）：
  - 并发 2~4 线程；每份请求后随机 sleep 0.15~0.35s 限速；
  - 校验响应首块以 `%PDF` 开头，非 PDF（如 `{"msg":"附件未授权"}`）记为失败并跳过；
  - 失败按 2/4/8s 指数退避重试，最多 4 次；先写 `.part` 再原子重命名；
  - 每 100 份增量写 `data/raw/pdfs_manifest.csv`，中断可续传（已存在文件跳过）。
- 覆盖率：截至 2026-11-30 已下载 2,752 / 3,259（84.4%）。分年覆盖率：
  2023 年 1,051/1,051（100%）、2024 年 1,216/1,216（100%）、2025 年 484/992（48.8%）。
  缺失集中在 2025 年较新研报（下载按时间顺序，站点对高频请求限流）与部分机构附件权限受限
  （"附件未授权"）。可随时运行 `python src/fetch_missing_pdfs.py` 断点补下。
- 网络注意：`pdf.dfcfw.com` 部分 IPv4 节点会被站点风控返回 HTTP 567，而 IPv6 节点正常；
  因此代码**不强制 IPv4**（历史版本曾强制，导致批量失败）。

## 3. 文本解析（`src/parse_pdfs.py`）

- 使用 PyMuPDF（`import pymupdf`）逐页抽取文本层，保留段落换行。
- 风险提示章节定位：
  - 在全文匹配 `风险提示|风险因素|投资风险|风险分析`，取最后一组连续出现的条目
    （相邻匹配间距 < 200 字视为同组，回溯到组首）；
  - 截止标记：`免责声明|分析师声明|评级说明|投资评级说明|重要声明|法律声明|特别声明|请务必阅读|证券研究报告`；
  - 单条上限 1,500 字，避免把免责声明/评级说明混入。
- 输出字段：`report_id, n_pages, n_chars, risk_chars, text, risk_section`。
- 质量：2,751 份已解析，平均约 10,076 字，空文本 1 份；风险章节定位成功率 97.2%。

## 4. 行情数据

### 4.1 个股日线（BaoStock）

- `baostock.query_history_k_data_plus(code, "date,open,high,low,close,volume,amount,turn",
  start_date="2022-01-04", end_date="2026-06-30", frequency="d", adjustflag="2")`
- `adjustflag=2` 为前复权，保证跨除权除息的收益可比；代码前缀 `sh./sz.`。
- 覆盖 155 只 A 股；北交所 920179、920139 在 BaoStock 无数据（`stock_list.csv` 中 `has_price=False`）。
- 起点 2022 年是为了给 2023 年初的研报留出 60 个交易日的前置窗口。

### 4.2 行业与市场指数

| 代码 | 名称 | 来源 | 说明 |
| --- | --- | --- | --- |
| 931865 | 中证半导体产业指数 | 中证指数官网 `csindex-home/perf/index-perf` | 主基准，计算行业调整 Alpha |
| 801081 | 申万半导体指数 | 申万研究 `institute-sw/api/index_publish/trend/` | 稳健性对照 |
| 000300 | 沪深300 | BaoStock `sh.000300` | 市场调整 Alpha |

- 中证接口返回的首行可能重复区间起始日，已按 `trade_date` 去重（保留后出现的一行）。
- 申万接口证书链不完整，采集时 `verify=False`（仅公开指数点位）。

## 5. 分析面板（`src/build_panel.py`）

- 事件日 `t0`：研报发布日**之后**的第一个交易日（`calendar.searchsorted(pub, side="right")`）。
  由于接口不披露发布时刻，该规则对"收盘后/非交易日发布"是保守处理，不会引入未来信息。
- 未来收益：`ret_h = close[t0+h] / close[t0] - 1`，h ∈ {5, 20, 60} 个交易日。
- 行业调整 Alpha：`alpha_h = ret_h - 指数收益_h`（默认 931865）；另给 `alpha_mkt_h`（000300）。
- 停牌处理：t0 无行情时顺延至最近有行情日（≤5 个交易日，记 `t0_delay`）；
  未来窗口同理（≤10 个交易日，记 `t{h}_delay`）；顺延后仍无数据则置缺失。
- 输出：`data/processed/analysis_panel.csv`（每份研报一行）、`panel_summary.json`。

## 6. 复现步骤与耗时

```bash
cd project
python src/collect_reports.py          # 元数据，约 1 分钟
python src/download_pdfs.py --workers 3  # 全量 PDF，约 60~90 分钟（视限流）
python src/parse_pdfs.py --workers 8   # 文本解析，约 3 分钟
python src/collect_prices.py           # 行情，约 6 分钟
python src/build_panel.py              # 面板，约 1 分钟
python src/make_data_report.py         # 质量报告，约 1 分钟
```

单份 PDF 下载存在站点限流，全量下载是最耗时步骤；只做分析时可直接使用仓库内已生成的
`data/processed/*.csv`，无需重新下载。

## 7. 合规与使用边界

- 全部数据来自公开网页/公开接口，仅用于上海交通大学《人工智能与商业分析》课程作业；
- 不将 PDF 原文与衍生文本数据集对外分发；报告与答辩中引用研报观点时标注机构与日期；
- 采集脚本限速、可中断续传，避免对数据源造成压力。
