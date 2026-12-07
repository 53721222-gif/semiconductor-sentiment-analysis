# 数据字典（Data Dictionary）

所有 CSV 均为 UTF-8 with BOM（`utf-8-sig`，Excel 直接打开不乱码），日期为 `YYYY-MM-DD`，
缺失值为空串。路径相对 `project/`。

## 1. `data/raw/reports_metadata.csv` — 个股研报元数据（3,259 行）

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| report_id | str | 东方财富研报唯一 ID（原始 `infoCode`），PDF 文件名即 `{report_id}.pdf` |
| title | str | 研报标题 |
| stock_code | str(6) | 股票代码，补前导 0 |
| stock_name | str | 股票简称（以接口返回为准，含更名前后差异） |
| org_code | str | 机构内部代码 |
| org_full_name | str | 机构全称 |
| institution | str | 机构简称（分析时常用） |
| publish_date | date | 发布日期 |
| analyst | str | 分析师，多人以逗号分隔 |
| rating | str | 投资评级：买入/增持/中性/持有/减持/卖出；缺失 85 条 |
| rating_value | float | 评级数值化（接口原始值，越大越乐观） |
| rating_raw | str | 评级原始文本（含"买入(首次)"等修饰） |
| rating_change | str | 评级变动（维持/上调/下调/首次覆盖等，接口原值） |
| last_rating | str | 上次评级 |
| target_price_high | float | 目标价上限；覆盖率仅约 9% |
| target_price_low | float | 目标价下限 |
| eps_fy0/1/2 | float | 当年/未来 1 年/未来 2 年 EPS 预测 |
| pe_fy0/1/2 | float | 对应 PE 预测 |
| industry_name | str | 一级行业（半导体） |
| industry_code | str | 东方财富行业代码（1036） |
| industry_subname | str | 二级行业/细分（如"半导体"） |
| report_type | str | 研报类型（个股研报等） |
| pages | int | PDF 页数（元数据自带） |
| pdf_size_kb | int | 附件大小（KB） |
| listing_date | date | 股票上市日 |
| market | str | 市场（沪/深/北） |
| org_type | str | 机构类型（券商/外资等） |

## 2. `data/raw/industry_reports_metadata.csv` — 行业研报元数据（1,505 行）

字段同上（无 `stock_code/stock_name` 语义，接口仍返回空或行业代码）。
未纳入主面板，可作为"行业预期"层面的对照样本。

## 3. `data/processed/stock_prices.csv` — 个股日线（139,736 行）

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| stock_code | str(6) | 股票代码 |
| stock_name | str | 股票简称 |
| trade_date | date | 交易日 |
| open/high/low/close | float | 前复权价格（BaoStock `adjustflag=2`） |
| volume | float | 成交量（股） |
| amount | float | 成交额（元） |
| turnover | float | 换手率（%） |
| pct_chg | float | 日涨跌幅（%），由前复权收盘计算 |

## 4. `data/processed/industry_index.csv` — 指数日线（3,248 行）

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| index_code | str | 931865（中证半导体产业）/ 801081（申万半导体）/ 000300（沪深300） |
| index_name | str | 指数名称 |
| trade_date | date | 交易日 |
| open/high/low | float | 多数来源仅提供收盘，可能为空 |
| close | float | 收盘点位 |
| volume/amount | float | 成交量/额（部分来源为空） |
| pct_chg | float | 日涨跌幅（%） |

## 5. `data/processed/stock_list.csv` — 股票清单（157 行）

| 字段 | 说明 |
| --- | --- |
| stock_code | 股票代码 |
| report_count | 2023–2025 研报数量 |
| first_report / last_report | 首/末次研报日期 |
| market | 市场 |
| listing_date | 上市日 |
| stock_name | 最新一期研报中的简称 |
| has_price | 是否有行情（北交所 2 只为 False） |

## 6. `data/processed/report_texts.csv` — 研报全文与风险章节（2,751 行）

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| report_id | str | 关联元数据 |
| n_pages | int | PDF 页数 |
| n_chars | int | 抽取的正文字符数（去多余空白） |
| risk_chars | int | 风险提示章节字符数，0 表示未定位到 |
| text | str | 全文（可能含图表轴标签等噪声，LLM 输入建议截断前 6,000–8,000 字） |
| risk_section | str | 风险提示章节文本（≤1,500 字），定位失败为空 |

## 7. `data/processed/analysis_panel.csv` — 分析面板（3,259 行）

| 字段 | 说明 |
| --- | --- |
| report_id / stock_code / stock_name / institution / analyst / publish_date | 研报标识 |
| rating / rating_value / target_price_high / eps_fy1 / pe_fy1 | 研报观点变量 |
| industry_subname | 细分行业 |
| t0_date | 事件日（发布日之后第一个交易日） |
| t0_delay | 事件日因停牌顺延的交易日数（0 表示无顺延） |
| ret_5 / ret_20 / ret_60 | 个股未来 5/20/60 个交易日累计收益（小数） |
| t5_delay / t20_delay / t60_delay | 未来窗口末端因停牌顺延的交易日数 |
| ind_ret_5/20/60 | 中证半导体（931865）同期收益 |
| alpha_5/20/60 | **ret_h − ind_ret_h**，主因变量 |
| mkt_ret_5/20/60 | 沪深300 同期收益 |
| alpha_mkt_5/20/60 | ret_h − mkt_ret_h，稳健性对照 |

## 8. 派生指标约定（供建模同学）

- **HCS（隐性保守指数）**采用五维 1–5 分等权汇总，`HCS = 25 × (mean(D1..D5) − 1)`，范围 0–100，分数越高越谨慎。五维齐全且文本有效时计算。报告级预警与证据规则见[人工标注指南](ANNOTATION_GUIDELINE.md)。
- **评级—文本背离**的方向约定为评级越乐观、正文越谨慎，背离越大。评级应与同向的正文乐观度比较（如 `100 − HCS`）。评级缺失时保留 HCS，背离记缺失。具体评级映射与量纲在实证前冻结。
- **公司级聚合**：同一 `stock_code` 在自然年内按 `publish_date` 加权（近期权重更高）得到年度 HCS，
  年度差分 `ΔHCS` 衡量情绪转弱。
- 收益口径统一用 `alpha_5/20/60`；不使用未来信息，`t0_date` 已按发布日次一交易日处理。
