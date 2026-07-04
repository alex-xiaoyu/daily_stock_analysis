# 短线 Agent 日复盘

面向「情绪周期 + 打板/超短」风格的四层复盘，与 `stock_memory`（跟踪池档案、昨日预测对错）互补。

## 能力概览

| Layer | 内容 | 实现 |
| --- | --- | --- |
| 1 | 涨跌家数、涨跌停、情绪阶段、明日预期 | `short_term_emotion` + 市场统计/涨停池 |
| 2 | 板块涨跌、连板天梯、炸板率 | `get_sector_rankings` + 涨停池汇总 |
| 3 | 跟踪池 + 涨停池共振评分（满分 100） | `short_term_scoring` |
| 4 | 昨日预测 vs 今日（review_log）+ 高分股 LLM 四要素归因 | `review_log` + `short_term_agent` |

## 数据优先（默认）

**先落盘、再分析。** 顺序固定：

1. 大盘 → `data/short_term_market/{基准日}.json` + `{基准日}.spot.csv.gz`（全量预拉：涨跌统计、涨停池/热榜/板块、全市场现货）
2. 个股 → `data/short_term_stock_data/{基准日}/{代码}.json`（跟踪池含东财 HTML 全页；**所有候选**含行情+zjlx+筹码落盘）
3. 评分 → `data/short_term_scores/{基准日}.json`（资金/筹码优先读个股缓存，避免评分阶段连环打外网）
4. LLM 次日推荐（跟踪池 `skill_data` 齐才跑）

`SHORT_TERM_DATA_FIRST=true`（默认）。`--short-term-review` 缺缓存会先自动补数；仍缺则跳过 LLM，避免无数据硬推。

## 运行方式

```bash
# 收盘后先全量预拉大盘（推荐，后续复盘秒读本地）
python main.py --short-term-fetch-market --short-term-date 2026-05-27

# 仅短线复盘（推荐收盘后）
python main.py --short-term-review --no-notify

# 跟踪池复盘后自动跟跑（需开启环境变量）
STOCK_MEMORY_ENABLED=true
SHORT_TERM_AGENT_ENABLED=true
python main.py --stock-memory --no-notify
```

产物：

- `reports/short_term_review_YYYYMMDD.md`（**YYYYMMDD = 报告生成日**，通常为运行当天）
- `data/short_term_review/{基准日}.json`（复盘结果 + LLM 解读；`--short-term-date` 只改行情基准日，不改报告文件名）
- `data/short_term_market/YYYY-MM-DD.json`（**大盘包**：涨跌统计、涨停池/热榜/板块全量条数，`bundle=full`）
- `data/short_term_market/YYYY-MM-DD.spot.csv.gz`（**全市场现货**，与每日选股同源）
- `data/short_term_scores/YYYY-MM-DD.json`（共振评分，跟踪池不变时可复用）
- `data/short_term_stock_data/YYYY-MM-DD/`（个股行情/资金流/HTML 正文，**分析前置**）

同一交易日重复跑时，默认**先读本地大盘/评分缓存**，不再重复打东财/AkShare。仅重跑 LLM 时也会快很多。

强制重新拉数：

```bash
# 1) 只补数据（跟踪池含 HTML 全页，供次日推荐）
python main.py --short-term-fetch-data --short-term-date 2026-05-25 --short-term-refresh --no-notify

# 2) 再出报告/推荐（读 data/short_term_stock_data/ 缓存，可不再 --refresh）
python main.py --short-term-review --short-term-date 2026-05-25 --no-notify
```

## 配置（`.env`）

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `SHORT_TERM_AGENT_ENABLED` | `false` | `--stock-memory` 结束后是否自动跑短线复盘 |
| `SHORT_TERM_USE_LLM` | `true` | 是否调用 LLM 做市场解读与高分股归因 |
| `SHORT_TERM_ENRICH_CHIP` | `true` | 预拉与评分是否含筹码（获利盘、90%集中度） |
| `SHORT_TERM_USE_AKSHARE_FUND_FLOW` | `true` | skill/zjlx 失败时用 AKShare `stock_individual_fund_flow` 补主力净比 |
| `AKSHARE_BRIDGE_ENABLED` | `true` | 是否启用 `data_provider/akshare_repo_bridge`（未装 pip 时可用 `third_party/akshare`） |
| `SHORT_TERM_CHIP_PREFETCH_DELAY_S` | `0.35` | 预拉筹码时逐只间隔（秒），减轻 Tushare 限频 |
| `SHORT_TERM_ENRICH_NEWS` | `true` | 评分是否拉新闻催化 |
| `SHORT_TERM_LIMIT_POOL_N` | `30` | 涨停池条数 |
| `SHORT_TERM_HOT_STOCKS_N` | `20` | 热榜最少纳入条数（优先同花顺，失败回退东方财富/雪球；默认前 20） |
| `SHORT_TERM_TOP_ALERTS` | `10` | 报告评分表展示条数；主升推荐上限 |
| `SHORT_TERM_MAX_RECO_ICE_DIVERGENCE` | `5` | 冰点/退潮推荐表最多只数 |
| `SHORT_TERM_MAX_RECO_CLIMAX` | `7` | 高潮推荐表最多只数 |
| `SHORT_TERM_MAX_RECO_FULL` | `10` | 发酵/主升推荐表最多只数 |
| `SHORT_TERM_AGENT_MAX_STEPS` | `6` | Agent 最大步数 |
| `SHORT_TERM_AGENT_TIMEOUT_S` | `120` | Agent 超时（秒） |
| `SHORT_TERM_CACHE_MARKET` | `true` | 按日缓存大盘快照 |
| `SHORT_TERM_CACHE_SCORES` | `true` | 按日缓存共振评分（候选池变化会失效） |
| `SHORT_TERM_STRONG_ATTACK` | `72` | 强攻档位阈值（更保守，减少低分票激进措辞） |
| `SHORT_TERM_LIGHT_TEST` | `52` | 轻仓试错阈值（保留趋势/低吸/轮动票） |
| `SHORT_TERM_OBSERVE` | `50` | 观察防守下限 |
| `SHORT_TERM_MAX_BOMB_DEDUCTION` | `5` | 炸板率>50% 时最大扣分 |
| `SHORT_TERM_CAPITAL_MISSING_DEFAULT_SCORE` | `18` | 资金维缺失时的中性分（满分 35） |
| `SHORT_TERM_LLM_TEMPERATURE` | `0.4` | 短线 LLM 温度；建议 0.3~0.5 |
| `POST_BAR_NEWS_ANALYSIS_ENABLED` | `true` | 休市快讯 enrich 后注入次日推荐 |
| `POST_BAR_NEWS_FETCH_LIMIT` | `0` | 休市快讯拉取上限（legacy raw 模式） |
| `THS_NEWS_ENRICH_ENABLED` | `true` | 入库/读取时规则 enrich（板块/多空/链路/个股） |
| `THS_NEWS_LOOKBACK_HOURS` | `48` | 次日推荐消息面回看小时数 |
| `THS_NEWS_LLM_ENRICH_ENABLED` | `true` | 规则不确定时用 LLM 补 enrich |

## OpenRouter 模型 fallback（短线助手 / Agent）

限流或失败时，`LLMToolAdapter` 按 `LITELLM_MODEL` → `LITELLM_FALLBACK_MODELS` 顺序自动换模型（与主分析、问股、短线 Web 助手共用）。

推荐免费链（2026-05 OpenRouter `:free` 档；**gpt-oss 优先** 利于结构化输出，DeepSeek/Qwen 作备用）：

| 优先级 | OpenRouter 模型 | 对应理想档 |
| --- | --- | --- |
| 1 | `openai/gpt-oss-120b:free` | GPT-4o 档（主模型，指令遵循） |
| 2 | `openai/gpt-oss-20b:free` | GPT 小档兜底 |
| 3 | `deepseek/deepseek-v4-flash:free` | DeepSeek-R1 / V3 |
| 4 | `qwen/qwen3-next-80b-a3b-instruct:free` | Qwen2.5-Max（中文 A 股） |
| 5 | `meta-llama/llama-3.3-70b-instruct:free` | Claude 档（结构化长篇） |
| 6 | `moonshotai/kimi-k2.6:free` | 长上下文深度复盘 |

Claude / Grok / GPT-4o **付费版**在 OpenRouter 当前无稳定免费档；上表为可用 `:free` 映射。完整示例见 `.env.example` 中 OpenRouter 注释块。

**次日推荐（默认）**：有 `assistant_market` 归档时 → **完整智能体**只写「三、次日实战推荐」（可调个股工具）→ 本地 merge 八节；大盘正文以 `reports/assistant_market_*.md` 为准。休市/周末会读同花顺全量快讯（非仅 25 条），按归档板块分组并标利好/利空后再注入 Prompt。产出须 **6 票各一套理由/买点/止损**、同方向两票同板块；质检未通过自动 retry、不写 `assistant_practice_*.md`。候选 JSON 含 `sector_pairs`（同板块成对）；Prompt 含 Friday 资金 vs 周末 enrich 对撞提示。

**次日推荐分步**（`SHORT_TERM_PRACTICE_STAGED_ENABLED=true` 才启用）：plan JSON → 买点 JSON → 模板 merge；限流备胎，非默认主路。

| `FUNDS_WEIGHT` | `40` | 资金权重（支持 `SHORT_TERM_FUNDS_WEIGHT` 别名） |
| `EMOTION_WEIGHT` | `18` | 情绪/位置权重（支持 `SHORT_TERM_EMOTION_WEIGHT` 别名） |
| `CHIP_WEIGHT` | `15` | 筹码权重（支持 `SHORT_TERM_CHIP_WEIGHT` 别名） |
| `TECHNICAL_WEIGHT` | `20` | 技术权重（支持 `SHORT_TERM_TECHNICAL_WEIGHT` 别名） |
| `CATALYST_WEIGHT` | `7` | 催化权重（支持 `SHORT_TERM_CATALYST_WEIGHT` 别名） |

## A股短线选票核心策略系统（v2）

真源：`src/services/short_term_trading_framework.py`（v2.0）· Skill：`.claude/skills/short-term-trading/SKILL.md`

- **总则**：正期望；选票三步（情绪→主线→买点风控）；高潮单票≤10%、总仓≤20%。
- **情绪**：涨停<50 冰点/低吸；80~150 发酵/接力（最多10只）；>100且4板+且高炸板 高潮（最多7只）；退潮/冰点最多5只。
- **过滤**：主线+2~4板+量比1.5+资金+技术；剔除多次炸板/一字/无共振。
- **打法**：表格「打法」列=接力或低吸；高潮以低吸接力/混合为主。
- **输出**：先情绪总结再给票；第四节 `review_log_summary` 昨日验证。

LLM 字段：`trading_framework`、`primary_play_style`、`review_log_summary`、`max_recommendations`。

## 评分权重

- 主力资金 40%
- 情绪/位置 18%（涨停池、连板、主线板块）
- 筹码 15%（`SHORT_TERM_ENRICH_CHIP=true` 时拉 `get_chip_distribution`）（默认不计入真实筹码，给中性分）
- 技术面 20%
- 催化/新闻 7%

候选池默认由三部分组成：用户跟踪池、热榜前 20（优先同花顺，失败回退东方财富/雪球）、涨停池补充；LLM 上下文和 Markdown 附录都会显示热榜明细。

在进入 LLM 之前，程序会先把候选按 `趋势票 / 接力票 / 低吸票 / 补涨票` 分桶；若可选桶数不少于 2，推荐表必须至少混合两种票型，避免全部落在连板接力上。
其中 `趋势票` 必须有客观市场确认（如涨幅、量比、热度、主线共振至少两项），不能因为个股出现在用户跟踪池里就直接写成趋势票。

≥`SHORT_TERM_STRONG_ATTACK`（默认 72）为强攻；≥`SHORT_TERM_LIGHT_TEST`（默认 52）为轻仓试错；分歧日 LLM 须明确轻仓或观望。

## 与 stock_memory 的配合

1. 先跑 `--stock-memory` 生成 `data/review_log/YYYY-MM-DD.json`。
2. 再跑 `--short-term-review`，Layer 4 会引用 review_log 中的机器判定与摘要。
3. 仅开短线、未开跟踪池时，Layer 4 会提示先跑 stock_memory。

## 闭环建议

- 每日选股：`--daily-picks` + 次日 `--daily-picks-validate`
- 跟踪池预测对错：`--stock-memory`
- 情绪与抓板优先级：`--short-term-review`
