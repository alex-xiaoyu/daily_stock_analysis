# A股短线选票核心策略系统

供 `--short-term-review`、短线 Agent、人工复盘。代码真源：`src/services/short_term_trading_framework.py`（v2.0）。

## 系统总则

| 项 | 规则 |
| --- | --- |
| 目标 | 正期望（小亏大赚），非单票 100% 胜率 |
| 仓位（高潮） | 单票≤10%，总仓≤20%，极轻仓为主 |
| 选票三步 | ①情绪周期 ②主线+龙头 ③买点+风控 |
| 数据 | AKShare（主力）+ Tushare（筹码）+ 本地缓存 + 龙虎榜辅助 |

## 情绪周期（每日必做，先报阶段再给票）

| 阶段 | 信号（程序用 limit_up / broken_rate / max_boards） | 打法 |
| --- | --- | --- |
| 冰点/回暖 | 涨停<50，炸板偏高 | 低吸为主，轻仓首板/弱转强 |
| 发酵/主升 | 涨停80~150，连板3~5，炸板适中 | 接力/追涨停，前排龙头 |
| 高潮 | 涨停>100，最高4板+，炸板>50% | 极轻仓1~3只；前排低位接力或炸板后低吸 |
| 退潮 | 高炸板+断层、高标杀跌 | 空仓或极轻 |

`phase` 字段：`ice_chaos` | `startup` | `climax` | `divergence` | `neutral`

## 必选过滤器（全部通过才进票池）

1. **主线**：元件、电力、玻纤、集成电路、数字媒体等涨幅前排、有持续性
2. **连板/强度**：2~4连板前排或首板放量强势
3. **资金**：量比≥1.5（09:40~10:30），主力净流入，龙虎榜游资（有则写）
4. **技术**：多头排列/回踩支撑，换手适中，筹码集中（缺→高换手替代）
5. **剔除**：多次炸板、缩量一字、无板块共振、负面新闻

## 加分项

低位接力、补涨空间、竞价/早盘异动（高开2%~9%+量能）

## 两种打法

### 追涨停/接力（发酵~高潮早期）

- 买点：09:40~10:30，价格≥X + 量比≥1.2（强势≥1.5）
- 止损：-1.5%；止盈：+8%~+10% 或次日高点
- 风险：只做低位/前排，封单强才上

### 低吸（高潮/退潮/冰点，当前阶段加强）

- 买点：炸板回调、首阴反包、低开企稳、尾盘潜伏
- 须主线+反包潜力
- **高潮混合打法**：以低吸接力为主，禁纯追一字/高位板

## Agent 每日输出模板

1. **大盘情绪**（阶段 + 数据 + 明日预期 + 总仓位）— 必须先写  
2. **票池表**：优先级|代码|名称|总分|类型|**打法**|买点|仓位|止损|止盈|禁做|理由  
3. **执行纪律**  
4. **风险提示 + 昨日验证**（`review_log_summary`）

## 胜率预期

- 接力：约 45~55%
- 低吸：可更高
- 靠盈亏比 + 情绪纪律；高潮期**减少交易频率**

## 闭环迭代

- 每周：AKShare + backtesting 验证票池（脚本待接）
- 筹码缺失：自动降权，龙虎榜/换手替代
- 参考开源：myhhub/stock、ling-0729/KHunter

## 命令

```bash
python main.py --short-term-fetch-market --short-term-date YYYY-MM-DD --no-notify
python main.py --short-term-fetch-data --short-term-date YYYY-MM-DD --no-notify
python main.py --short-term-review --short-term-date YYYY-MM-DD --no-notify
```

## JSON 字段

- `trading_framework`：规则全集（v2）
- `emotion.participation_mode` / `primary_play_style`
- `recommendation_constraints.max_recommendations`（冰点/退潮=5，高潮=7，主升=10）
- `review_log_summary`
