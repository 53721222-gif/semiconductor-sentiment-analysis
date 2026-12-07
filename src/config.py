"""项目级配置：路径、数据源参数。

所有路径均相对于本文件所在目录（src/），保证可复现、无绝对路径依赖。
"""
from __future__ import annotations

import os
from pathlib import Path

# ---------------------------------------------------------------- 路径
SRC_DIR = Path(__file__).resolve().parent
PROJECT_DIR = SRC_DIR.parent
DATA_DIR = PROJECT_DIR / "data"
RAW_DIR = DATA_DIR / "raw"
PROCESSED_DIR = DATA_DIR / "processed"
PDF_DIR = RAW_DIR / "pdfs"
DOCS_DIR = PROJECT_DIR / "docs"
RESULTS_DIR = PROJECT_DIR / "results"

for _d in (RAW_DIR, PROCESSED_DIR, PDF_DIR, DOCS_DIR, RESULTS_DIR):
    _d.mkdir(parents=True, exist_ok=True)

# ---------------------------------------------------------------- 研报数据源
# 东方财富研报中心公开接口（数据中心 -> 研究报告）
REPORT_API = "https://reportapi.eastmoney.com/report/list"
REPORT_REFERER = "https://data.eastmoney.com/report/"
PDF_URL_TEMPLATE = "https://pdf.dfcfw.com/pdf/H3_{info_code}_1.pdf"

# 东方财富行业分类：1036 = 半导体（申万/东财行业口径下的"半导体"）
INDUSTRY_CODE = "1036"
INDUSTRY_NAME = "半导体"

# 研究区间：2023-01-01 至 2025-12-31（与选题"2023—2025年"一致）
BEGIN_DATE = os.getenv("REPORT_BEGIN", "2023-01-01")
END_DATE = os.getenv("REPORT_END", "2025-12-31")

# qType: 0=个股研报, 1=行业研报
QTYPE_STOCK = 0
QTYPE_INDUSTRY = 1

PAGE_SIZE = 100

# ---------------------------------------------------------------- 行情数据源
# 主源：腾讯行情（前复权日线，稳定、无需鉴权）
TENCENT_KLINE_API = "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"
# 备用源：东方财富行情（字段更全，但 CDN 节点偶发不可达）
KLINE_API = "https://push2his.eastmoney.com/api/qt/stock/kline/get"
# 行情起点：需要覆盖最早研报（2023-01）前约 1 年，用于估计 beta / 计算基准
PRICE_BEGIN = os.getenv("PRICE_BEGIN", "20220101")
# 行情终点：需要覆盖最晚研报（2025-12-31）后 60 个交易日，留足缓冲
PRICE_END = os.getenv("PRICE_END", "20260630")
KLINE_FIELDS1 = "f1,f2,f3,f4,f5,f6"
KLINE_FIELDS2 = "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61"

# 基准指数
# 行业基准：中证半导体产业指数（931865，40 只成分股，中证指数公司官网）
# 稳健性基准：申万半导体指数（801081，申万宏源研究官网）
# 市场基准：沪深300（000300）
CSI_API = "https://www.csindex.com.cn/csindex-home/perf/index-perf"
SW_API = "https://www.swsresearch.com/institute-sw/api/index_publish/trend/"
BENCHMARKS = {
    "931865": {"name": "中证半导体产业指数", "kind": "industry", "source": "csindex"},
    "801081": {"name": "申万半导体指数", "kind": "industry", "source": "sw"},
    "000300": {"name": "沪深300", "kind": "market", "source": "baostock",
               "bs_code": "sh.000300"},
}

# ---------------------------------------------------------------- 网络
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)
REQUEST_TIMEOUT = 30
MAX_RETRIES = 4
SLEEP_BETWEEN_REQUESTS = 0.25  # 秒，控制访问频率，避免给数据源造成压力
