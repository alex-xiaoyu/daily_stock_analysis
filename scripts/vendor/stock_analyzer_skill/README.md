# Vendored: stock-analyzer-skill (data scripts only)

Upstream: https://github.com/AltenLi/stock-analyzer-skill  
File: `skill/scripts/fetch_stock.py`

本目录为**原样拉取**的上游脚本，供 `data_provider/stock_analyzer_skill_runner.py` 子进程调用。  
更新方式（maintainer）：

```bash
curl -sSL -o fetch_stock.py \
  'https://raw.githubusercontent.com/AltenLi/stock-analyzer-skill/main/skill/scripts/fetch_stock.py'
```

可选依赖见 `requirements.txt`（Playwright 仅 `--fund-flow` / `--browser` 需要）。
