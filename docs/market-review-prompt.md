# 核心分析框架（大盘 / 板块 / 个股 / 助手）

## 真源

- `src/core/core_analysis_prompt.py` — 思考链、板块个股深度、输出格式（含抖音口播）
- `src/core/market_review_prompt_cn.py` — A 股大盘复盘九段式报告
- `src/services/short_term_chat_agent.py` — Web 短线助手注入同一框架

## 极致版（短线助手）

- 触发：用户说「极致/深度大盘」或快捷指令「极致大盘分析」
- Prompt：`ULTIMATE_MARKET_ANALYSIS_TEMPLATE_ZH` + `MARKET_ASSISTANT_OUTPUT_OUTLINE_ZH`（十一节含抖音版）
- 数据： `market_facts.digest`（指数多周期涨跌、成交额环比、连板梯队、情绪 sub_phase）

## 强制执行：三层分析模板（大盘）

每次分析大盘须先完成内部思考链（不直接输出过程），对外输出须完整覆盖：

| 层 | 内容 |
|----|------|
| **第一层：客观数据** | 五大指数（点位/涨跌/量比/昨·5·20日）、全市场量价资金、情绪量化 |
| **第二层：核心逻辑与因果** | 最大矛盾、资金行为、板块逆市/承压原因、技术面信号 |
| **第三层：演化预测与实战** | 明日情景与概率、具体打法与仓位、风险与应对 |

输出要求：数据准确（指数≠个股）、因果链（因为→所以）、实战可执行；每章 **数据→逻辑→策略**，附 `【依据】`。

## 大盘复盘九段式（`--market-review`）

九段标题不变；章节与三层映射见 `core_analysis_prompt.MARKET_REVIEW_LAYER_TO_SECTIONS_ZH`。数据增强见 `market_review_enrichment.py`。

## 数据依赖

- 指数：多数据源 `get_main_indices`（含北证50代码 `899050`，源无则表内显示未获取）
- 情绪/炸板/连板：优先 `data/short_term_market/*.json`（可先跑 `--short-term-fetch-market`）
