# stock-analyzer-skill：数据层 vs 本仓库逻辑层

架构一句话：

| 层 | 负责方 | 做什么 |
|----|--------|--------|
| **数据** | [AltenLi/stock-analyzer-skill](https://github.com/AltenLi/stock-analyzer-skill)（vendored `fetch_stock.py`） | 搜索、实时行情（含市值/涨跌停）、zjlx 资金流全字段 |
| **逻辑** | 本仓库 `src/` | 跟踪复盘对错判定、反思 Agent、每日选股规则、系统打分 |

**不用** skill 的 HTML 报告模板和 SKILL 里的打分表；只复用它的拉数程序。

## 代码入口

```python
from data_provider.stock_analyzer_skill_data import fetch_skill_complete_data

snap = fetch_skill_complete_data("600519")
if snap.ok:
    quote = snap.realtime_dict()       # 行情
    flow = snap.capital_flow_dict()    # 主力净比/超大单/5日10日等
```

- 底层实现：`data_provider/eastmoney_skill_bridge.py`（上游脚本 → 内联 API fallback）
- 实时行情优先级：`REALTIME_SOURCE_PRIORITY` 含 `eastmoney_skill` 时走同一套数据

## 配置

```bash
EASTMONEY_SKILL_ENABLED=true
EASTMONEY_SKILL_USE_UPSTREAM_SCRIPT=true
EASTMONEY_SKILL_USE_HTML=true   # 默认：Playwright 读东财页面（zjlx/quote）
EASTMONEY_SKILL_BROWSER=false   # 与 USE_HTML 等效
EASTMONEY_SKILL_COMPLETE_DATA=true  # 默认：A 股 enrich 走 skill 全量行情+zjlx
EASTMONEY_SKILL_HTML_PAGES=all              # 默认全页：quote/zjlx/f10/news/report/公告/数据中心/股吧
EASTMONEY_SKILL_AUTO_FETCH_ALL=true         # 不按场景缩减抓取
EASTMONEY_SKILL_HTML_TEXT_MAX_CHARS=16000
```

复盘时 `supplemental.skill_data` 自带行情、资金流与各页 `html_pages.text`；Agent **先读这些正文** 再决定是否调工具。

## 跟踪复盘

`stock_memory_enrich.enrich_review_supplemental` 在 `EASTMONEY_SKILL_COMPLETE_DATA=true` 时**先**调 `fetch_skill_complete_data`（与 skill 同路径：API 行情 + Playwright zjlx），写入 `supplemental.skill_data`（含 `fund_flow`）；失败再 fallback `DataFetcherManager`。打分与 LLM 反思仍在 `stock_memory` / `stock_reflection_agent`。

## 短线评分（主力净比）

`short_term_scoring` 在 `SHORT_TERM_USE_SKILL_FUND_FLOW=true`（默认）时，对每只候选股调用上游 `fetch_stock.py --fund-flow`，从 `https://data.eastmoney.com/zjlx/{代码}.html` 解析**主力净比**参与资金维 35% 打分；失败再 fallback Tushare/东财 API。

首次使用需安装浏览器：

```bash
pip install playwright
python -m playwright install chromium
```
