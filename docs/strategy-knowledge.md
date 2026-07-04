# 策略知识库（Phase 2）

收盘后把「昨日短线推荐 → 次日实际表现」沉淀为可检索教训，并注入 Web **短线助手**。

## 存储

| 路径 | 说明 |
| --- | --- |
| `knowledge/strategy_knowledge.json` | 教训列表 + **永久参考** `master_selection_playbook`（游资选票心法） |
| `src/modules/knowledge_manager.py` | 读写与摘要 `build_summary()` / `build_playbook_summary()` |

单条教训字段：`date`（信号/基准日）、`eval_date`（验证交易日）、`stage`、`type`、`win_rate`、`lesson`、`suggestion`、`rule`、`sources`。

**永久参考** `master_selection_playbook`：2026 主流游资选票心法（养家/Asking 规则、一级过滤/禁做、阶段策略）；助手 System Prompt 与每轮 `strategy_knowledge_summary` 均会注入浓缩版。

## 自动生成

1. **`--short-term-review` 结束后**（默认开启 `SHORT_TERM_AUTO_LESSONS=true`）  
   - 用上一交易日信号报告 + 当前 `bar_date` 作为验证日，拉 K 线算收盘/纪律胜率  
   - 调用 LLM 输出结构化 JSON → `add_lesson()`  
2. **手动补全**  

```bash
python3 main.py --generate-lessons
python3 main.py --generate-lessons --short-term-date 2026-05-28
python3 main.py --generate-lessons --generate-lessons-force
```

3. **胜率表**（可选，先跑）  

```bash
python3 scripts/compare_winrate.py
```

## 验证口径（与 winrate 脚本一致）

- **ST**：报告「技术面基准日」= `signal_date`；`eval_date` = 基准日的下一交易日。  
- 验证日未收盘：跳过 LLM，不写入空规则。  
- `allow_intraday=False`，与 ST 胜率表一致。

## 配置

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `SHORT_TERM_AUTO_LESSONS` | true | 复盘后自动写教训 |
| `SHORT_TERM_LESSONS_LLM_ENABLED` | true | false 时仅写程序摘要 |
| `SHORT_TERM_LESSONS_MAX_TOKENS` | 1200 | LLM 输出上限 |
| `SHORT_TERM_LESSONS_TEMPERATURE` | 0.3 | 温度 |

需与复盘相同 LLM 通道（`LITELLM_MODEL` / Agent 配置）。

## Web 助手

`/short-term-agent` 每轮用户消息前附带【策略知识库】摘要；调试：`GET /api/v1/short-term-agent/memory` 查看 `strategy_knowledge_summary`。

## Phase 3.1：策略自适应（已实现）

模块：`src/modules/strategy_adjuster.py`

| 能力 | 说明 |
| --- | --- |
| 动态参数 | 推荐上限、接力池上限、低吸占比目标、总仓/单票上限 |
| 票池过滤 | 近期连亏类型总分扣减；接力超上限从候选池剔除 |
| 可追溯 | 写入 `active_strategy` + `adjustment_history`（同 JSON 文件） |
| 复盘注入 | `short_term_review` 在 LLM 前调整候选；上下文含 `strategy_adjustments` |
| CLI | `python3 main.py --show-strategy` |

关闭自适应：`SHORT_TERM_STRATEGY_ADJUST_ENABLED=false`

Web 助手可问：「当前策略参数是什么？」「为什么只推荐 3 只接力？」——需引用 `adjustments[].reason`。

## Phase 3.2：可解释调整（已实现）

| 能力 | 说明 |
| --- | --- |
| `generate_explanation()` | 结构化说明：rule_id、lesson_date、params 前/后、票池逻辑 |
| `knowledge/adjustment_history.json` | 每次复盘一条完整调整记录（最近 200 条） |
| 报告章节 | `--short-term-review` 输出 `## 策略调整说明`（在 LLM 段之前） |
| Web 助手 | 每轮注入 ≤600 字 `active_strategy_summary` + 知识库摘要 |
| CLI | `--show-strategy`（参数+最新依据）、`show-adjustment-history`（最近 10 条） |

失败降级：自适应异常时仍生成报告，策略章节标注「使用静态 trading_framework」。

```bash
python3 main.py --show-strategy
python3 main.py --show-adjustment-history
```

## Phase 3.3+（未实现）

Dashboard 可视化、收盘一条龙自动化等。
