# a-stock-data 数据桥

逻辑参考 [simonlin1212/a-stock-data](https://github.com/simonlin1212/a-stock-data) SKILL.md V3.1。

- 全量端点实现：`data_provider/a_stock_endpoints.py`
- 业务封装 + 缓存 + fallback：`data_provider/data_fetcher.py`（`AStockDataClient`）

## 高层 API（market_facts 等）

| 方法 | 说明 | 主数据源 | Fallback |
| --- | --- | --- | --- |
| `get_market_facts()` | 指数、成交额、涨跌家数、炸板率 | 腾讯行情 + 本地 `short_term_market` | DataFetcherManager |
| `get_hot_sectors()` | 板块涨跌 + 主力净流入 | 东财 push2 | 本地缓存 / AKShare |
| `get_capital_flow()` | 北向/大盘主力/板块资金 | 同花顺北向实时 + 东财板块资金 | AKShare |
| `get_sector_news_drivers()` | 板块新闻驱动 | 东财 7×24 + 财联社关键词匹配 | THS 本地快讯库 |
| `get_index_ma()` | 指数 MA5/10/20/60 | 百度 K 线 | 东财日线（digest） |

## 全量端点（28+）

| ID | 层 | 说明 | Client 方法 |
| --- | --- | --- | --- |
| `mootdx_bars` | 1 | mootdx K线 | `get_mootdx_bars` |
| `mootdx_quotes` | 1 | mootdx 五档 | `get_mootdx_quotes` |
| `mootdx_transaction` | 1 | mootdx 逐笔 | `get_mootdx_transaction` |
| `tencent_quote` | 1 | 腾讯行情 | `tencent_quote` |
| `baidu_kline_ma` | 1 | 百度 K 线+MA | `baidu_kline_with_ma` |
| `eastmoney_reports` | 2 | 东财研报 | `get_eastmoney_reports` |
| `ths_eps_forecast` | 2 | 同花顺一致预期 | `get_ths_eps_forecast` |
| `iwencai_search` | 2 | iwencai 语义搜索 | `get_iwencai_search` |
| `ths_hot_reason` | 3 | 同花顺热点归因 | `get_ths_hot_reason` |
| `hsgt_realtime` | 3 | 北向分钟实时 | `hsgt_realtime` |
| `northbound_history` | 3 | 北向历史 CSV | `get_northbound_history` |
| `baidu_concept_blocks` | 3 | 百度概念归属 | `get_baidu_concept_blocks` |
| `eastmoney_fund_flow_minute` | 3 | 个股分钟资金流 | `get_fund_flow_minute` |
| `dragon_tiger_board` | 3 | 个股龙虎榜 | `get_dragon_tiger_board` |
| `daily_dragon_tiger` | 3 | 全市场龙虎榜 | `get_daily_dragon_tiger` |
| `lockup_expiry` | 3 | 限售解禁 | `get_lockup_expiry` |
| `industry_comparison` | 3 | 行业涨跌排名 | `eastmoney_industry_rank` |
| `margin_trading` | 4 | 融资融券 | `get_margin_trading` |
| `block_trade` | 4 | 大宗交易 | `get_block_trade` |
| `holder_num_change` | 4 | 股东户数 | `get_holder_num_change` |
| `dividend_history` | 4 | 分红送转 | `get_dividend_history` |
| `stock_fund_flow_120d` | 4 | 120 日资金流 | `get_stock_fund_flow_120d` |
| `eastmoney_stock_news` | 5 | 东财个股新闻 | `get_eastmoney_stock_news` |
| `cls_telegraph` | 5 | 财联社电报 | `cls_telegraph` |
| `eastmoney_global_news` | 5 | 东财 7×24 | `eastmoney_global_news` |
| `mootdx_finance` | 6 | mootdx 财务 | `get_mootdx_finance` |
| `mootdx_f10` | 6 | mootdx F10 | `get_mootdx_f10` |
| `eastmoney_stock_info` | 6 | 东财个股信息 | `get_eastmoney_stock_info` |
| `sina_financial_report` | 6 | 新浪财报三表 | `get_sina_financial_report` |
| `cninfo_announcements` | 7 | 巨潮公告 | `get_cninfo_announcements` |

一键探测全部端点：

```bash
python scripts/a_stock_data_smoke.py --date 2026-05-29 --code 600519 --no-cache
# 或
python -c "from data_provider.data_fetcher import get_a_stock_data_client as g; print(g().fetch_all_endpoints(force_refresh=True))"
```

报告默认写入 `data/a_stock_data/smoke_{YYYYMMDD}.json`。

## 配置

```bash
A_STOCK_DATA_ENABLED=true   # 默认 true
A_STOCK_DATA_CACHE=true     # JSON 按日缓存 data/a_stock_data/cache/{YYYY-MM-DD}/

# 可选：mootdx TCP 端点（pip install mootdx）
# IWENCAI_API_KEY=           # iwencai 语义搜索
# IWENCAI_BASE_URL=https://openapi.iwencai.com
```

## market_facts 注入

`build_market_facts_for_chat()` / `build_market_digest()` 在 `A_STOCK_DATA_ENABLED=true` 时：

- 指数优先腾讯 + 百度 MA
- 资金流走 `get_capital_flow()`
- 板块新闻优先 a-stock 匹配，不足则 THS
- 返回字段 `data_sources` 含 `a_stock_data`

## 验证

```bash
python -m pytest tests/test_a_stock_data_fetcher.py tests/test_a_stock_endpoints.py -m "not network"
python -m pytest tests/test_a_stock_endpoints.py -m network  # 全端点在线冒烟
```
