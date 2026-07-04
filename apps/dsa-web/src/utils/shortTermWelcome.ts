import type { ShortTermMemorySnapshot } from '../types/shortTermAgent';

/** 前端 fallback：从 snapshot 拼欢迎 Markdown（与后端 build_welcome_snapshot_markdown 对齐） */
export function buildWelcomeMarkdownFromSnapshot(
  snapshot: ShortTermMemorySnapshot,
): string {
  const em = snapshot.market_emotion ?? {};
  const active = snapshot.active_strategy ?? {};
  const params = active.params ?? {};

  const phase =
    em.phase ?? active.phase_label ?? active.phase ?? '—';
  const maxTotal = params.max_total_position_pct ?? '—';
  const maxSingle = params.max_single_position_pct ?? '—';
  const maxRelay = params.max_relay_in_pool ?? '—';
  const lowRatio = params.prefer_low_absorb_ratio;
  const lowS =
    lowRatio != null ? `${Math.round(Number(lowRatio) * 100)}%` : '—';

  const adjustments =
    active.explanation?.adjustment_items ?? active.adjustments ?? [];
  let adjLine = '暂无额外动态规则，使用阶段默认参数。';
  if (adjustments.length > 0) {
    const last = adjustments[adjustments.length - 1];
    const rid = last.rule_id ?? '—';
    const reason = (last.reason ?? '').slice(0, 100);
    const ld = last.lesson_date ?? '';
    adjLine = `[${rid}] ${reason}${ld ? `（信号日 ${ld}）` : ''}`;
  }

  const risk: string[] = [];
  if (em.tomorrow_hint) risk.push(em.tomorrow_hint);
  const mode = em.participation_mode ?? active.participation_mode ?? '';
  if (mode === 'empty_or_minimal') {
    risk.push('退潮/冰点：以低吸为主，可少量前排分歧接力/趋势/潜伏；总仓≤5~8%，单票≤3%。');
  } else if (mode === 'light_only') {
    risk.push('高潮期：禁中后排接力追高，炸板率高时优先低吸。');
  }
  risk.push('纪律：止损 -1.5%，止盈 +8%~+10%。');

  const asOf = active.as_of ?? snapshot.as_of ?? '—';

  return [
    '### 📊 当前策略快照',
    '',
    `- **情绪阶段**：${phase}${mode ? `（模式 \`${mode}\`）` : ''}`,
    `- **今日仓位建议**：总仓 ≤ **${maxTotal}%**，单票 ≤ **${maxSingle}%**`,
    `- **接力票上限**：**${maxRelay}** 只 | **低吸占比目标**：**${lowS}**`,
    `- **最新策略调整依据**：${adjLine}`,
    '- **核心风险提示**',
    '',
    `> ${risk.join('\n> ')}`,
    '',
    `*数据截至 ${asOf}；行情基准日 **${snapshot.market_bar_date ?? snapshot.effective_trading_date ?? '—'}**（独立实战，不绑 CLI demo）*`,
  ].join('\n');
}

export const SHORT_TERM_QUICK_COMMANDS = [
  {
    id: 'ultimate-review',
    label: '极致复盘',
    message:
      '请做今日极致复盘（仅大盘八节，不要荐股）：自动拉盘面数据、搜当日复盘文章、查主线板块新闻；重点写资金轮动与跷跷板、新闻因果、外部观点对照；完整八节大纲；禁止输出「三、次日实战推荐」及任何个股代码；要比 CLI 报告更深，禁止只复读 md。',
  },
  {
    id: 'next-day-reco',
    label: '次日推荐',
    message:
      '基于当日 assistant_market 极致复盘（若已生成）仅写「三、次日实战推荐」：≥3 方向，每方向 2 票、≥2 种打法；有归档时禁止重写八节；须用工具核对涨停池名称；买点含时间窗+价格+量比+形态/仓位/止损止盈。',
  },
] as const;
