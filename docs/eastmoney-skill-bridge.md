# 东财 stock-analyzer-skill 数据桥

仅接入 [stock-analyzer-skill](https://github.com/AltenLi/stock-analyzer-skill) 的**拉数能力**；**打分与复盘逻辑在本仓库 `src/`**。详见 [stock-analyzer-skill-data.md](./stock-analyzer-skill-data.md)。

## 实现位置

- **上游脚本（优先）**：`scripts/vendor/stock_analyzer_skill/fetch_stock.py`（与 GitHub 同源）
- **调用器**：`data_provider/stock_analyzer_skill_runner.py`
- **项目内封装**：`data_provider/eastmoney_skill_bridge.py`（接实时行情 / 资金流 / 复盘）

## 能力对照

| skill 步骤 | 本仓库 |
|------------|--------|
| 搜索代码 | `search_stock_code()` → `searchadapter.eastmoney.com` |
| 实时行情 | `fetch_stock_snapshot()` → `push2` / `82.push2` 的 `stock/get` |
| 主力净比 / zjlx | `fetch_fund_flow_via_browser()`（需 Playwright） |
| 全市场现货 | 仍用每日选股「腾讯批量」等，**不用** skill |

## 配置

```bash
EASTMONEY_SKILL_ENABLED=true
EASTMONEY_SKILL_USE_UPSTREAM_SCRIPT=true   # 默认 true：先跑 vendored fetch_stock.py
# EASTMONEY_SKILL_SCRIPT_PATH=/path/to/fetch_stock.py
REALTIME_SOURCE_PRIORITY=   # 留空时自动前缀 eastmoney_skill
EASTMONEY_SKILL_USE_HTML=true    # 默认：Playwright 打开 zjlx/quote 等页面（与 skill 一致）
EASTMONEY_SKILL_PAGE_DELAY_S=1.0 # 连续打开页面间隔（秒）
EASTMONEY_SKILL_BROWSER=false    # 与 USE_HTML 等效；仅两者皆 false 时禁用 --fund-flow
```

Playwright（仅资金流）：

```bash
pip install playwright
playwright install chromium
```

## 与「浏览器已登录东财」

后端请求**不会**自动带上你 Chrome 里的登录 Cookie。登录对 `quote.eastmoney.com` 网页有用；`stock/get` 与 searchadapter 通常无需登录。主力净比页面若需登录才显示完整数据，可开 `EASTMONEY_SKILL_BROWSER=true` 或后续接「用户 Chrome Profile」。
