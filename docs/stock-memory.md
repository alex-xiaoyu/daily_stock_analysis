# 跟踪池（Stock Memory）

在 `daily_stock_analysis` 内扩展「选股 → 观察 → 每日跟踪 → 昨日预测复盘 → 个股档案」，不依赖独立仓库，不微调模型权重。

## 数据文件

| 路径 | 说明 |
|------|------|
| `data/track_pool.json` | 跟踪池（含 `entry_reason`、`target_price`、`stop_loss_price`、`expected_period`、`last_review_date`） |
| `data/review_log/YYYY-MM-DD.json` | 当日机器事实 + 报告摘要 |
| `data/stock_profiles/{code}.json` | 个股长期档案（episodes、stats、recent_lessons） |
| `data/prompts/stock_memory_prompt.txt` | LLM 跟踪复盘 Prompt |
| `reports/stock_memory_YYYYMMDD.md` | 人类可读汇总 |

## 预测对错（机器判定）

程序先调用 `evaluate_daily_prediction()`（复用回测引擎方向推断），LLM 只解释、不得改判。

- 对比字段：昨日 DB 分析中的 `next_day_action`（及操作建议/趋势预测） vs 今日涨跌幅
- 中性带宽：`STOCK_MEMORY_REVIEW_BAND_PCT`（默认 1.5%）
- verdict：`correct` / `partial` / `wrong` / `false_negative` / `false_positive` / `baseline` / `unknown`

## 配置（`.env`）

```bash
STOCK_MEMORY_ENABLED=false          # 主流程收盘后是否自动跑跟踪池
STOCK_MEMORY_USE_LLM=true           # 是否用 LLM 写段落（否则结构化兜底）
STOCK_MEMORY_ENRICH_DATA=true       # 程序侧补全：实时/主力/筹码/基本面/新闻搜索
STOCK_MEMORY_REFLECTION_MODE=true     # 日 K + 盘中结构为主证据（推荐）
STOCK_MEMORY_REFLECTION_AGENT_ENABLED=true  # 反思 Agent 写错因（需 LITELLM_MODEL）
STOCK_MEMORY_REFLECTION_AGENT_MAX_STEPS=8
STOCK_MEMORY_REFLECTION_AGENT_TIMEOUT_S=180
STOCK_MEMORY_REFLECTION_DAILY_BARS=15
STOCK_MEMORY_ENRICH_FUNDAMENTAL=false # 复盘默认不拉财报块
STOCK_MEMORY_ENRICH_CHIP=false
STOCK_MEMORY_ENRICH_NEWS=true
STOCK_MEMORY_AGENT_ENABLED=false    # 旧版混合 Agent（与 REFLECTION_AGENT 二选一即可）
STOCK_MEMORY_AGENT_MAX_STEPS=6
STOCK_MEMORY_AGENT_TIMEOUT_S=120
STOCK_MEMORY_AUTO_ADD_FROM_PICKS=true
STOCK_MEMORY_WINRATE_ADD_N=0        # 保守表自动入池（0=关闭，建议手动入池）
STOCK_MEMORY_MOMENTUM_ADD_N=2       # 强势表自动入池 Top N（默认 1–2）
STOCK_MEMORY_MERGE_POOL_INTO_STOCK_LIST=true  # 全量分析合并跟踪池 watch/holding
STOCK_MEMORY_REVIEW_BAND_PCT=1.5
```

**反思复盘（推荐）**：`REFLECTION_MODE=true` + `REFLECTION_AGENT_ENABLED=true` + `USE_LLM=true`。程序先写入 `reflection_context`（近 N 日 K + 盘中结构），Agent 据此写错因；`system_verdict` 仅作标签。档案见 `data/stock_profiles/{code}.json` 的 `reflection_episodes`。

**混合补数（可选）**：`ENRICH_NEWS=true` 时尝试新闻；`ENRICH_FUNDAMENTAL/CHIP=false` 避免复盘变基本面报告。旧 `STOCK_MEMORY_AGENT_ENABLED` 与反思 Agent 可只开其一。

每日选股落盘后会按上表自动入池（可关闭 `STOCK_MEMORY_AUTO_ADD_FROM_PICKS`）。

## CLI

```bash
# 仅跟踪池日复盘
python main.py --stock-memory

# 选股 + 入池 +（若 STOCK_MEMORY_ENABLED=true）跟踪复盘
python main.py --daily-picks
```

与 `DAILY_PICKS_ENABLED=true` 的主流程：选股板块生成后，若开启 `STOCK_MEMORY_ENABLED`，会继续写 `reports/stock_memory_*.md`。

## Web API / 侧栏

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/api/v1/analysis/stock-memory/track-pool` | 跟踪池列表 |
| POST | `/api/v1/analysis/stock-memory/track-pool/from-pick` | 手动入池（`entry_reason` 15–60 字必填） |
| PATCH | `/api/v1/analysis/stock-memory/track-pool/{code}` | 更新理由/目标价/状态 |
| DELETE | `/api/v1/analysis/stock-memory/track-pool/{code}` | 从跟踪池移除 |
| GET | `/api/v1/analysis/daily-picks/picks` | 最近一次选股结构化列表（Web 入池按钮） |
| GET | `/api/v1/analysis/stock-memory/latest` | 最近一次 `reports/stock_memory_*.md` |
| GET | `/api/v1/analysis/stock-memory/dashboard` | 可视化面板：`judgment_basis`、`missing_data`、verdict 汇总；`?live=true` 实时拉行情 |

跟踪复盘补数（可选 `.env`）：`STOCK_MEMORY_FUNDAMENTAL_TIMEOUT_SECONDS`（默认 45）、`STOCK_MEMORY_FUNDAMENTAL_FETCH_TIMEOUT_SECONDS`（默认 12）、`STOCK_MEMORY_AKSHARE_NEWS_FALLBACK=true`（SearXNG 失败后东财个股新闻）、`CHIP_PREFER_TUSHARE=true`（筹码优先 Tushare，本机 MiniRacer 坏时跳过东财 `stock_cyq_em` 重试）。
| POST | `/api/v1/analysis/stock-memory` | 后台触发日复盘（202 + `task_id`） |

Web 侧栏 **跟踪复盘** → `/stock-memory`：上方**复盘可视化**（逐股判定、判断依据、缺失数据、全局规则），下方**完整报告（Markdown）**；支持搜索添加入池、单只移除、一键「运行日复盘」。

**首页个股分析**：报告页工具栏「加入跟踪池」（需 15–60 字理由，`source=home_analysis_manual`）。

**每日选股**：候选表可「加入跟踪池」或「移出池」。

## 手动入池

```python
from src.services.stock_memory import add_to_track_pool
add_to_track_pool("600519", "贵州茅台", source="manual")
```

## 与全量分析的关系

- 跟踪池**不替代** `main.py` 对 `STOCK_LIST` 的深度 LLM 报告。
- 复盘依赖库内**最近一条**早于当日有效交易日的分析记录中的 `next_day_action`。
- 若池内标的尚未跑过全量分析，仍会输出技术面与「首日不评判」（默认**不调用 LLM**，见 `STOCK_MEMORY_SKIP_LLM_WHEN_INCOMPLETE`）。
- 同日多次全量分析时，复盘取**次新一条**分析作「昨日预测」；Web 看板默认读 `data/review_log/` 最近一日落盘，需点「运行日复盘」才会刷新。
