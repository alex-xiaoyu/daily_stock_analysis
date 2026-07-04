# 每日量化选股（明日候选）

## 定位

本功能在**不改变**原有「自选股深度分析」主流程的前提下，增加可选的 **量化过滤 + 排序** 层，用于生成报告板块：

**「明日潜力介入标的（量化筛选）」**

- 系统从**全市场**流动性候选池扫描，应用技术面纪律（多头排列、乖离、量比等），与持仓/`STOCK_LIST` 无关。
- 输出 Top N 只及参考介入/止损模板，并附**明确风险提示**。
- **默认（`balanced`）** 偏「平衡实用」：兼顾纪律与翌日可跟踪的强势票；**不是**「保证明天涨」的荐股器。
- 若使用 `winrate` 或把 `DAILY_PICKS_CONSERVATIVE_MODE=winrate`，则退化为**极致保守纪律过滤器**，弱市/热点日 **0 只** 很常见——这是预设结果，不是故障。

### 容易觉得「怪」的常见原因

| 现象 | 原因 |
|------|------|
| 保守表经常 0 只 | `CONSERVATIVE_MODE=winrate` 或宏观三项 `REQUIRE_*` 全开 |
| 和预期「找明天有机会的票」不符 | 保守表目标是**低乖离回踩**，不是追当日涨停 |
| 强势表才有「今天偏强」 | Momentum 表专门做翌日分歧/回踩**观察**（默认 Top 8，触发阈值约 4% 涨跌/乖离） |

## 与自选股分析的区别

| 能力 | 自选股分析 | 每日选股 |
|------|------------|----------|
| 输入 | 你配置的 `STOCK_LIST` | **全市场**流动性 Top N（大盘/板块/技术面过滤，与持仓无关） |
| 输出 | 每只深度报告、持仓次日操作等 | 候选表 + 简要介入/止损 |
| LLM | 规则初筛 + **模型交叉复核**（默认开） | `DAILY_PICKS_LLM_ENABLED`；对照环境、标注数据缺口 |
| 默认 | 开启 | **关闭**（`DAILY_PICKS_ENABLED=false`） |

## 模式一键切换（推荐）

```bash
# 推荐日常使用（平衡实用，非极致保守）
DAILY_PICKS_MODE=balanced
DAILY_PICKS_CONSERVATIVE_MODE=balanced
```

| 模式 | 特点 |
|------|------|
| `balanced` | **默认推荐**：技术分≥58、乖离±5%、涨幅上限约 9.5%/19%，宏观默认不硬挡 |
| `winrate` | 极致保守：三重宏观 + 严乖离，适合只要「教科书回踩」 |
| `opportunity` | 放宽板块/资金，Top10，适合强市 |
| `conservative` | 最严，Top5，技术分≥72 |
| `custom` | 完全由下方 `DAILY_PICKS_*` 手动项决定 |

### 只看主板 + 创业板

```bash
DAILY_PICKS_MARKET_BOARDS=main,cyb
```

- `main`：沪市 600/601/603/605、深市 000/001/002/003  
- `cyb`：创业板 300/301（涨跌幅上限用 `DAILY_PICKS_MAX_TODAY_GAIN_KC_CY`）  
- 不写 `star` 即 **不扫科创板 688**；北交所本来就会排除  

### 双表输出（默认开启）

| 表格 | 预设 | 用途 |
|------|------|------|
| **保守推荐** | `DAILY_PICKS_CONSERVATIVE_MODE=balanced`（默认） | 多头+乖离+买入信号，面向翌日回踩；勿默认 `winrate` |
| **强势观察（Momentum）** | 内置 `momentum` | 当日涨幅≥4% 或乖离≥4%，翌日分歧/回踩跟踪，**禁止追涨** |

```bash
DAILY_PICKS_DUAL_TABLE=true
DAILY_PICKS_MOMENTUM_TOP_N=8
DAILY_PICKS_INCLUDE_GLOBAL=true
```

弱市时保守表可能为空，但强势表仍会扫描（不受大盘整日禁选影响）。

### 收盘后跑：面向下一交易日 + 外围市场

- 报告日期 = **下一 A 股交易日**；技术面 = **最近已收盘 K 线**
- 外围：**美股 + 港股 + 亚洲主要指数**，输出综合情绪；弱市且外围未大跌时仍可双表扫描
- `.env` 中 `DAILY_PICKS_MIN_SCORE` 等数值会**覆盖**模式预设，便于 `balanced` + 自定义阈值

## 配置（`.env`）

```bash
# 主开关：完整分析结束后自动跑选股并写入 reports/
DAILY_PICKS_ENABLED=false

# 展示 Top N
DAILY_PICKS_TOP_N=8

# 候选池：liquidity（默认，全市场成交额 Top N）| watchlist（仅 STOCK_LIST，调试用）
# hybrid 与 liquidity 等价，不再合并自选股
DAILY_PICKS_UNIVERSE_MODE=liquidity
DAILY_PICKS_UNIVERSE_SIZE=400

# 硬过滤（与 StockTrendAnalyzer 一致）
DAILY_PICKS_MIN_SCORE=60
DAILY_PICKS_MAX_BIAS=3.0
DAILY_PICKS_MIN_BIAS=-3.0
DAILY_PICKS_MIN_VOLUME_RATIO=0.8
DAILY_PICKS_MAX_TODAY_GAIN=7.0
DAILY_PICKS_MAX_TODAY_GAIN_KC_CY=12.0
DAILY_PICKS_MIN_TURNOVER_PCT=0.3
DAILY_PICKS_MIN_AMOUNT_YI=0.5

# 扫描并发（建议 2，防封禁）
DAILY_PICKS_WORKERS=2

# 可选：对 Top 候选做 LLM 补充点评（额外 Token）
DAILY_PICKS_LLM_ENABLED=true
DAILY_PICKS_LLM_MAX_WINRATE=10
DAILY_PICKS_LLM_MAX_MOMENTUM=8

# 胜率优先：大盘 + 板块 + 主力资金流（默认 false，与旧版兼容）
DAILY_PICKS_REQUIRE_MARKET_UPTREND=false
DAILY_PICKS_REQUIRE_SECTOR_STRENGTH=false
DAILY_PICKS_REQUIRE_FUND_FLOW=false
DAILY_PICKS_FAIL_OPEN=false
DAILY_PICKS_REQUIRE_FULL_SPOT=true
DAILY_PICKS_MIN_SPOT_ROWS=1500
DAILY_PICKS_MARKET_INDEX_CODE=sh000001
DAILY_PICKS_SECTOR_TOP_PCT=0.35
DAILY_PICKS_MIN_INFLOW_5D=0
```

### 宏观过滤（可选）

开启 `DAILY_PICKS_REQUIRE_MARKET_UPTREND` 后：

- 参考指数（默认上证 `sh000001`）须 **MA5 > MA20**，或近 5 日累计涨跌在 `[-2%, +3%]` 震荡区；
- 若 **MA5 < MA20 且当日跌幅 > 1.5%**，当日直接 **0 只**（不扫个股）。

开启 `DAILY_PICKS_REQUIRE_SECTOR_STRENGTH` 后：个股所属行业须落在当日涨幅 **前 35%** 板块，或板块主力净流入为正。

开启 `DAILY_PICKS_REQUIRE_FUND_FLOW` 后：个股近 5 日主力净流入 ≥ `DAILY_PICKS_MIN_INFLOW_5D`（默认 0）。

**数据完整性（默认严格）**

- `DAILY_PICKS_REQUIRE_FULL_SPOT=true`：全市场现货须含换手率；拉取顺序为 **缓存 → 代码表+腾讯批量 → adata → 东财 → efinance → 新浪**。东财 `push2` 被代理拦截时，默认用腾讯批量行情（`DAILY_PICKS_SPOT_TENCENT_BATCH=true`）；**仅新浪现货（无换手率）在 require_full 时会中止**。
- `DAILY_PICKS_MIN_SPOT_ROWS=1500`：现货行数过少视为未拉全市场，中止任务。
- `DAILY_PICKS_FAIL_OPEN=false`（默认）：板块/资金流等数据缺失时**不放行**该条过滤，避免「缺数据却当通过」。

仅本地调试可设 `DAILY_PICKS_REQUIRE_FULL_SPOT=false` 或 `DAILY_PICKS_FAIL_OPEN=true`。

### 模型交叉复核（默认开启）

流程：**量化规则初筛** → 取通过池前 N 只送 **LLM** → 报告增加「模型交叉复核」章节。

模型需完成：

1. 对照 `data_gaps`（现货来源、缺换手率、指数/板块/资金缺失等）说明影响，**禁止编造**未提供字段。
2. 对保守表、强势表分别：是否同意规则、主要风险、数据不足时的明确表述。
3. 每表 Top3 优先级（可与规则排序不同）。
4. 明日整体宜开仓 / 观望。

关闭：`DAILY_PICKS_LLM_ENABLED=false`（仅保留规则表）。未配置 API 时会降级提示，不阻断报告生成。

### 全市场现货拉取失败（东财）如何缓解

每日选股拉全市场时顺序为：**主流程东财缓存** → **代码表+腾讯批量** → **adata** → **东财/efinance** → **新浪**。

| 手段 | 配置 / 行为 |
|------|-------------|
| 腾讯批量（推荐） | 默认 `DAILY_PICKS_SPOT_TENCENT_BATCH=true`；东财全挂时仍可扫全市场 |
| 东财补丁 | `ENABLE_EASTMONEY_PATCH=true`（降低限流断连） |
| 复用缓存 | 先跑过首页单股分析或任意东财实时行情后，选股会复用 20 分钟内缓存，少打一次 push2 |
| 重试 | `DAILY_PICKS_SPOT_RETRIES=4`（默认 4，间隔递增） |
| 降并发 | `DAILY_PICKS_WORKERS=1`、`MAX_WORKERS=1`，避免与板块/指数同时猛打东财 |
| 网络 | 确保能访问 `*.eastmoney.com`；需要代理时配置 `USE_PROXY` |

## 命令行

```bash
# 仅跑选股（收盘后）
python main.py --daily-picks --no-notify

# 强制执行（非交易日测试）
python main.py --daily-picks --force-run

# 完整流程中启用选股
# .env: DAILY_PICKS_ENABLED=true
python main.py --no-notify

# 显式跳过选股
python main.py --no-daily-picks
```

## 产物路径

- `reports/daily_picks_YYYYMMDD.md` — 独立选股报告
- 若当日已有 `reports/report_YYYYMMDD.md`，会**追加**选股板块
- `data/daily_picks_history.json` — 选股快照；目标交易日收盘后写入 `outcome`（次日验证）

## 次日自动验证（默认开启）

跑选股前（或单独命令）会回填**已收盘目标交易日**的推荐结果，无需手动画表。

| 项 | 说明 |
|----|------|
| 触发 | `DAILY_PICKS_AUTO_VALIDATE=true`（默认）；每次 `run_daily_picks` / `--daily-picks` 前自动执行 |
| 仅验证 | `python main.py --daily-picks-validate` |
| 数据 | 目标日开盘/收盘 vs 推荐日昨收；跳空落入「不买/可买/超预期/禁追」 |
| 纪律胜率 | 仅统计落入「可买/超预期」后的**日内** (收-开)/开；禁追/不买不计入 |
| 报告 | 「历史复盘」+「上一交易日推荐验证」表 |

关闭自动验证：`DAILY_PICKS_AUTO_VALIDATE=false`。

**午盘/盘中**：目标交易日尚未收盘时，若仍在交易时段，会用**实时行情**写入 `outcome.status=partial`（盘中快照）；收盘后再次运行会覆盖为 `complete`（正式收盘 K 线）。

```bash
python main.py --daily-picks-validate   # 盘中也会对比「今日」推荐
```

## 风险提示（必读）

1. 无策略可保证每日稳定盈利；候选仅供研究，须结合大盘复盘与仓位管理。
2. 过滤条件偏严，大量交易日无推荐是设计结果，不是故障。
3. 改参数后请用项目内 **回测** 验证历史表现，再考虑实盘。
4. 单票建议风险敞口 1–2%，严禁为「每天有推荐」放宽 `BIAS_THRESHOLD` 等纪律。

## 实现说明

- 核心模块：`src/services/daily_stock_selector.py`
- 宏观过滤：`src/services/daily_picks_filters.py`
- 报告编排：`src/core/daily_picks.py`
- 技术面评分复用：`src/stock_analyzer.py`（`StockTrendAnalyzer`）
