# a-stock-data（上游参考）

逻辑来源：[simonlin1212/a-stock-data](https://github.com/simonlin1212/a-stock-data) `SKILL.md` V3.1。

上游仓库已 vendor 到 `upstream/`（本地 `git clone`，与 SKILL V3.1 对齐核对用）。

本仓库运行时代码在 `data_provider/a_stock_endpoints.py` + `data_provider/data_fetcher.py`（`AStockDataClient`），按 SKILL V3.1 **复刻端点**并加缓存/fallback；**不是** `pip install` 上游包（上游本身无 PyPI 包，只有 `SKILL.md` 内嵌 Python）。

拉数入口：`get_a_stock_data_client().get_market_facts()` / `get_capital_flow()`；冒烟：`python scripts/a_stock_data_smoke.py --date YYYY-MM-DD --no-cache`。
