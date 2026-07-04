# 规则选股（stock_screen）

独立链路：**全市场现货 → a-stock-data 补字段 → 11 条硬规则 → Markdown 报告**。不使用 LLM，不改动 `daily_picks` / `short_term_review`。

## 数据准备

```bash
python main.py --short-term-fetch-market --short-term-date 2026-06-03 --no-notify
```

依赖 `data/short_term_market/{date}.spot.csv.gz`（约 5000+ 行）。

## 运行

```bash
PYTHONPATH=. .venv/bin/python3 scripts/stock_screen.py --bar-date 2026-06-03
```

产物：

- `reports/stock_screen_YYYYMMDD.md` — 入选票 + 每条规则实际值 + 近 5 日走势表
- `data/stock_screen/YYYY-MM-DD.json` — 完整结构化结果

## 十一条规则（默认阈值）

| ID | 规则 |
| --- | --- |
| r1 | 非 ST/*ST |
| r2 | 沪深主板/创业板（不含 688/北交） |
| r3 | 流通市值 30–1800 亿元（腾讯行情） |
| r4 | 成交额 ≥ 1 亿元 |
| r5 | 换手率 1%–20% |
| r6 | 量比 ≥ 1.2 |
| r11 | 日涨跌幅 -3% ~ +9%（过滤放量大跌与涨停追高） |
| r7 | 近 5 日主力净流入合计 ≥ 0.5 亿元 |
| r8 | 近 20 日涨幅 0%–50% |
| r9 | MA5 > MA20 |
| r10 | 收盘价 > MA5 |

## 配置（`.env` 可选）

```bash
STOCK_SCREEN_FLOAT_MCAP_MIN_YI=30
STOCK_SCREEN_FLOAT_MCAP_MAX_YI=1800
STOCK_SCREEN_MIN_AMOUNT_YI=1
STOCK_SCREEN_TURNOVER_MIN_PCT=1
STOCK_SCREEN_TURNOVER_MAX_PCT=20
STOCK_SCREEN_MIN_VOL_RATIO=1.2
STOCK_SCREEN_MIN_DAY_CHANGE_PCT=-3
STOCK_SCREEN_MAX_DAY_CHANGE_PCT=9
STOCK_SCREEN_MIN_MAIN_INFLOW_5D_YI=0.5
STOCK_SCREEN_MIN_GAIN_20D_PCT=0
STOCK_SCREEN_MAX_GAIN_20D_PCT=50
STOCK_SCREEN_MAX_ENRICH=250
STOCK_SCREEN_REPORT_TOP_N=80
```

`MAX_ENRICH`：通过市值/量比后，最多对多少只做 K 线+资金流深度请求（按成交额排序取前 N）。
