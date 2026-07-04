# 短线 Web 助手（对话 Agent）

与「问股」`/chat` 独立：专注 A 股短线情绪/复盘/胜率，默认读取本仓库已落盘的报告与缓存。

## 入口

- Web 侧栏：**短线助手** → `/short-term-agent`
- API 前缀：`/api/v1/short-term-agent`

## Web 界面（Phase 3.2 体验）

打开页面布局：

- **中间**：纯对话区（消息列表 + 输入框），尽量占满屏幕高度
- **左侧「历史」**（桌面默认收起，点窄条「历史」展开；手机用顶栏菜单）
- **右侧「工具」面板**（桌面默认收起，点窄条「工具」展开）

首条对话仍会在助手回复中附带策略快照 Markdown；空对话时中间区也会显示简要欢迎快照。

快捷提问（仅 2 项）：**极致复盘**（仅大盘八节+资金因果，**不写荐股**，归档 `assistant_market_*.md`）、**次日推荐**（3 方向×2 票 AP 质检，归档 `assistant_practice_*.md`）。

**极致复盘**在对话开始前会自动预拉当日大盘全量缓存（`data/short_term_market/{有效交易日}.json`），无需先手动跑 `main.py --short-term-fetch-market`。归档文件名与「行情基准日」均按**当前有效交易日**，不会用旧缓存日覆盖更早的 `assistant_market_*.md`。

当 `market_facts` 已就绪时，默认走**无工具单次生成**（`SHORT_TERM_MARKET_TEXT_ONLY_ENABLED=true`）：盘面/板块/资金/新闻驱动来自预拉包，外部复盘在 LLM 前单独检索并注入「外部复盘检索」块，避免 Agent 第 1 步并行 5 个工具把 360s 预算耗光。若预拉失败或 facts 不完整，则回退 Agent 工具链（工具批超时见 `SHORT_TERM_MARKET_TOOL_BATCH_TIMEOUT_S`）。

刷新快照：页面右上角刷新按钮，或重新「新对话」。

## 模型

使用与问股相同的 LLM 通道（`settings` 中配置的 Agent / LiteLLM 通道，含免费 OpenRouter 模型）。需 `is_agent_available()` 为真（已配置可用模型）。

## 记忆

| 类型 | 说明 |
| --- | --- |
| 多轮对话 | SQLite `conversation_messages`，`session_id` 以 `st-agent:` 开头 |
| 本地快照 | 每会话**首轮**注入：`market_facts`、大盘情绪、策略知识库、胜率表摘要；**不注入** CLI md 推荐段（独立实战） |
| 策略知识库 | **每轮**注入教训摘要（≤800 字）+ 动态策略摘要（≤600 字），来源见 [strategy-knowledge.md](./strategy-knowledge.md) |
| 后续轮 | `summary_line` + 知识库摘要 + 用户问题 |

复盘结束或手动 `--generate-lessons` 会追加教训；可问「最近教训有哪些」「高潮期应该怎么调整」。

## API

```http
POST /api/v1/short-term-agent/chat/stream
{"message": "今天退潮怎么控仓？", "session_id": "st-agent:可选"}

GET  /api/v1/short-term-agent/chat/sessions
GET  /api/v1/short-term-agent/chat/sessions/{id}
DELETE /api/v1/short-term-agent/chat/sessions/{id}
GET  /api/v1/short-term-agent/memory   # snapshot + welcome_markdown（首条欢迎段）
```

## 与现有流水线

| 角色 | 说明 |
| --- | --- |
| **Web 小助手** | 主力实战：先自写大盘分析 → 对照数据 → 独立出次日推荐；**自动归档** |
| **CLI `--short-term-review`** | 历史/demo + 胜率对照组（ST 列），不是推荐真源 |
| **胜率回测** | `python scripts/backtest_assistant_market.py`（大盘预测）/ `backtest_assistant_practice.py`（逐票胜率）；产物 `data/short_term_assistant/backtest_*.json` + `reports/backtest_*.md`；未收盘为 pending |
| **对照组** | `python scripts/compare_winrate.py`（DP/ST/AP 粗对比，非小助手主回测） |

### 归档路径（次日推荐 / 大盘分析成功后自动写入）

| 类型 | Markdown | JSON |
| --- | --- | --- |
| **大盘分析** | `reports/assistant_market_{YYYYMMDD}.md` | `data/short_term_assistant/market_{YYYY-MM-DD}.json` |
| **实战推荐** | `reports/assistant_practice_{YYYYMMDD}.md` | `data/short_term_assistant/{YYYY-MM-DD}.json` |

- 大盘 MD 自动把 `**一、…**` 规范为 `##` 标题，便于阅读与 diff
- 实战 MD 含大盘段 + 「三、次日实战推荐」+ 提取代码附录

同一**有效交易日**再次生成会覆盖**该日**归档（保留最新一版）；不同交易日各写各的 `assistant_market_{YYYYMMDD}.md`，互不覆盖。

有 `assistant_market` 归档时点「次日推荐」：**对话区只显示「三、次日实战推荐」**（八节在 `reports/assistant_market_*.md`）；过检后程序自动 merge 八节写入 `assistant_practice_*.md`。

**信号日语义**：次日推荐一律用 **T 日（最近已收盘交易日）收盘数据** 写 **T+1 早盘** 操作计划；注入 `signal_day_limit_pool`（涨跌幅/连板）。禁止对 T 日已涨停/连板票编造「大跌低吸」。须先完成 **当日** `assistant_market_{T}` 极致复盘，再点次日推荐。

### 产出后验（质检 + 自动重试）

次日/实战类问题在模型返回后会自动校验：

| 检查项 | 说明 |
| --- | --- |
| 结构 | ≥3 个方向、6 条推荐票、含「资金轮动与跷跷板」 |
| 去重 | 6 只代码全局不得重复；禁止「同上」「双倍仓位」 |
| 名称 | 与当日 `limit_up_pool` / `board_ladder` 对照，拦截张冠李戴 |
| 买点 | ≥3 条「买点条件」同时含时间窗 + 量比 |

未通过时：**自动追加一轮修正**（默认开启，`SHORT_TERM_ASSISTANT_VALIDATE_RETRY=true`）；仍不合格则在正文末尾标注 **产出质检** 清单。JSON 归档字段 `validation` 记录 errors/warnings。

### 工作流（产品目的）

1. 小助手用 **自己的大盘分析** 作基准（非 CLI md）
2. 用 `market_facts` / 工具数据核对
3. 产出 **三、次日实战推荐**（3~4 方向 × 每方向 2 票）
4. 落盘 → 下一交易日收盘后跑 `compare_winrate.py` 看 **AP** 胜率 → 写入策略教训 / 问题复盘

不会自动改 CLI 报告文件。
