import type React from 'react';
import { AlertTriangle, CheckCircle2, HelpCircle, MinusCircle, XCircle } from 'lucide-react';
import { Badge, Card } from '../common';
import type { StockMemoryDashboard, StockMemoryDashboardItem } from '../../types/analysis';

const VERDICT_VARIANT: Record<string, 'success' | 'warning' | 'danger' | 'info' | 'default'> = {
  correct: 'success',
  partial: 'warning',
  wrong: 'danger',
  false_negative: 'danger',
  false_positive: 'danger',
  baseline: 'info',
  unknown: 'warning',
  pending: 'default',
};

const SUMMARY_LABELS: Record<string, string> = {
  correct: '正确',
  partial: '部分正确',
  wrong: '错误',
  false_negative: '踏空',
  false_positive: '看错',
  baseline: '首日不评判',
  unknown: '数据不足',
  pending: '待复盘',
};

function verdictIcon(verdict: string | null | undefined) {
  switch (verdict) {
    case 'correct':
      return <CheckCircle2 className="h-4 w-4 text-success" aria-hidden="true" />;
    case 'wrong':
    case 'false_negative':
    case 'false_positive':
      return <XCircle className="h-4 w-4 text-danger" aria-hidden="true" />;
    case 'partial':
    case 'unknown':
      return <AlertTriangle className="h-4 w-4 text-warning" aria-hidden="true" />;
    case 'baseline':
      return <MinusCircle className="h-4 w-4 text-cyan" aria-hidden="true" />;
    default:
      return <HelpCircle className="h-4 w-4 text-secondary-text" aria-hidden="true" />;
  }
}

function factField(
  facts: Record<string, unknown>,
  snake: string,
  camel: string,
): unknown {
  if (facts[camel] !== undefined && facts[camel] !== null) {
    return facts[camel];
  }
  return facts[snake];
}

function formatPct(value: unknown): string {
  if (value === null || value === undefined || Number.isNaN(Number(value))) {
    return '—';
  }
  const n = Number(value);
  return `${n >= 0 ? '+' : ''}${n.toFixed(2)}%`;
}

function StockCard({ item, bandPct }: { item: StockMemoryDashboardItem; bandPct: number }) {
  const facts = item.facts ?? {};
  const verdict =
    typeof factField(facts, 'system_verdict', 'systemVerdict') === 'string'
      ? (factField(facts, 'system_verdict', 'systemVerdict') as string)
      : null;
  const verdictLabelRaw = factField(facts, 'system_verdict_label', 'systemVerdictLabel');
  const verdictLabel =
    (typeof verdictLabelRaw === 'string' && verdictLabelRaw) ||
    SUMMARY_LABELS[verdict ?? 'pending'] ||
    '待复盘';
  const missing = Array.isArray(factField(facts, 'missing_data', 'missingData'))
    ? (factField(facts, 'missing_data', 'missingData') as {
        key?: string;
        label?: string;
        detail?: string;
      }[])
    : [];
  const basis = Array.isArray(factField(facts, 'judgment_basis', 'judgmentBasis'))
    ? (factField(facts, 'judgment_basis', 'judgmentBasis') as string[])
    : [];
  const errorDiagnosis = Array.isArray(
    factField(facts, 'error_diagnosis', 'errorDiagnosis'),
  )
    ? (factField(facts, 'error_diagnosis', 'errorDiagnosis') as {
        title?: string;
        detail?: string;
      }[])
    : [];
  const evalObj =
    facts.evaluation && typeof facts.evaluation === 'object'
      ? (facts.evaluation as Record<string, unknown>)
      : null;
  const directionExpected =
    evalObj?.directionExpected
    ?? factField(facts, 'system_direction_expected', 'systemDirectionExpected');
  const directionLabels: Record<string, string> = { up: '看多', down: '看空', flat: '观望' };

  return (
    <Card
      className="p-4"
      data-testid={`stock-memory-card-${item.code}`}
    >
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <p className="text-sm font-medium text-foreground">
            <span className="font-mono">{item.code}</span>
            {item.name ? ` ${item.name}` : ''}
            {item.pool?.status ? (
              <span className="ml-1 text-xs text-secondary-text">({item.pool.status})</span>
            ) : null}
          </p>
          {item.pool?.entryReason ? (
            <p className="mt-1 text-[11px] leading-snug text-secondary-text line-clamp-2">
              入池：{item.pool.entryReason}
            </p>
          ) : null}
        </div>
        <div className="flex shrink-0 items-center gap-2">
          {verdictIcon(verdict)}
          <Badge variant={VERDICT_VARIANT[verdict ?? 'pending'] ?? 'default'} glow>
            {verdictLabel}
          </Badge>
        </div>
      </div>

      <div className="mt-3 grid gap-2 sm:grid-cols-3">
        <div className="rounded-lg border border-subtle bg-muted/20 px-2.5 py-2">
          <p className="text-[10px] uppercase tracking-wide text-secondary-text">今日涨跌</p>
          <p className="mt-0.5 font-mono text-sm text-foreground">
            {formatPct(factField(facts, 'today_pct', 'todayPct'))}
          </p>
        </div>
        <div className="rounded-lg border border-subtle bg-muted/20 px-2.5 py-2">
          <p className="text-[10px] uppercase tracking-wide text-secondary-text">预期方向</p>
          <p className="mt-0.5 text-sm text-foreground">
            {directionExpected
              ? directionLabels[String(directionExpected)] ?? String(directionExpected)
              : '—'}
          </p>
        </div>
        <div className="rounded-lg border border-subtle bg-muted/20 px-2.5 py-2">
          <p className="text-[10px] uppercase tracking-wide text-secondary-text">波动带</p>
          <p className="mt-0.5 font-mono text-sm text-foreground">±{bandPct}%</p>
        </div>
      </div>

      {(factField(facts, 'yesterday_next_day_action', 'yesterdayNextDayAction')
        || factField(facts, 'yesterday_operation_advice', 'yesterdayOperationAdvice')
        || factField(facts, 'yesterday_trend_prediction', 'yesterdayTrendPrediction')) ? (
        <div className="mt-3 rounded-lg border border-subtle/80 bg-elevated/40 px-2.5 py-2">
          <p className="text-[10px] font-medium text-secondary-text">昨日预测摘要</p>
          <p className="mt-1 text-xs leading-relaxed text-foreground">
            {[
              factField(facts, 'yesterday_next_day_action', 'yesterdayNextDayAction'),
              factField(facts, 'yesterday_operation_advice', 'yesterdayOperationAdvice'),
              factField(facts, 'yesterday_trend_prediction', 'yesterdayTrendPrediction'),
            ]
              .filter((v) => typeof v === 'string' && v.trim())
              .join(' · ')}
          </p>
        </div>
      ) : null}

      {errorDiagnosis.length > 0 ? (
        <div className="mt-3 rounded-lg border border-danger/30 bg-danger/5 px-2.5 py-2">
          <p className="text-xs font-medium text-danger">错因诊断（为什么预测有问题）</p>
          <ol className="mt-1.5 list-decimal space-y-1.5 pl-4 text-xs leading-relaxed text-foreground">
            {errorDiagnosis.map((row, idx) => (
              <li key={`${item.code}-diag-${idx}`}>
                <span className="font-medium">{row.title ?? '错因'}</span>
                {row.detail ? (
                  <span className="text-secondary-text"> — {row.detail}</span>
                ) : null}
              </li>
            ))}
          </ol>
        </div>
      ) : verdict && verdict !== 'correct' && verdict !== 'baseline' ? (
        <p className="mt-3 text-xs text-warning">
          尚无错因条目：请重新运行日复盘，或查看下方 Markdown 全文。
        </p>
      ) : null}

      {basis.length > 0 ? (
        <div className="mt-3">
          <p className="text-xs font-medium text-foreground">判断依据</p>
          <ol className="mt-1.5 list-decimal space-y-1 pl-4 text-xs leading-relaxed text-secondary-text">
            {basis.map((line, idx) => (
              <li key={`${item.code}-basis-${idx}`}>{line}</li>
            ))}
          </ol>
        </div>
      ) : null}

      {missing.length > 0 ? (
        <div className="mt-3">
          <p className="text-xs font-medium text-amber-400/95">缺失数据</p>
          <ul className="mt-1.5 flex flex-wrap gap-1.5">
            {missing.map((m) => (
              <li
                key={`${item.code}-${m.key ?? m.label}`}
                title={m.detail}
                className="rounded-md border border-amber-500/25 bg-amber-500/10 px-2 py-1 text-[11px] text-amber-200/90"
              >
                <span className="font-medium">{m.label ?? m.key}</span>
                {m.detail ? (
                  <span className="ml-1 text-amber-200/70">— {m.detail}</span>
                ) : null}
              </li>
            ))}
          </ul>
        </div>
      ) : (
        <p className="mt-3 text-[11px] text-secondary-text">无额外缺失项</p>
      )}

      {item.reportExcerpt ? (
        <details className="mt-3 text-xs text-secondary-text">
          <summary className="cursor-pointer text-foreground/80 hover:text-foreground">
            LLM 报告摘要
          </summary>
          <p className="mt-1 whitespace-pre-wrap leading-relaxed">{item.reportExcerpt}</p>
        </details>
      ) : null}
    </Card>
  );
}

interface StockMemoryReviewDashboardProps {
  dashboard: StockMemoryDashboard | null;
  isLoading?: boolean;
}

export const StockMemoryReviewDashboard: React.FC<StockMemoryReviewDashboardProps> = ({
  dashboard,
  isLoading,
}) => {
  if (isLoading && !dashboard) {
    return (
      <Card className="mb-4 flex h-32 items-center justify-center text-sm text-secondary-text">
        加载可视化复盘…
      </Card>
    );
  }

  if (!dashboard) {
    return null;
  }

  const summaryEntries = Object.entries(dashboard.summary ?? {}).filter(
    ([, count]) => typeof count === 'number' && count > 0,
  );

  return (
    <section className="mb-4 space-y-4" data-testid="stock-memory-dashboard">
      <Card className="p-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <p className="text-sm font-medium text-foreground">复盘可视化</p>
            <p className="mt-0.5 text-xs text-secondary-text">
              {dashboard.reviewDate
                ? `日志日期 ${dashboard.reviewDate}`
                : '尚无 review_log'}
              {dashboard.targetTradeDate
                ? ` · 面向 ${dashboard.targetTradeDate}`
                : ''}
              {dashboard.hasReviewLog ? '' : ' · 运行日复盘后将展示完整判定'}
            </p>
          </div>
          <Badge variant="info">机器判定 · LLM 不得改判</Badge>
        </div>

        {summaryEntries.length > 0 ? (
          <div className="mt-3 flex flex-wrap gap-2">
            {summaryEntries.map(([key, count]) => (
              <Badge key={key} variant={VERDICT_VARIANT[key] ?? 'default'}>
                {SUMMARY_LABELS[key] ?? key} {count}
              </Badge>
            ))}
          </div>
        ) : null}
      </Card>

      <Card className="p-4">
        <p className="text-xs font-medium text-foreground">全局判定规则</p>
        <ul className="mt-2 list-disc space-y-1 pl-4 text-xs leading-relaxed text-secondary-text">
          {(dashboard.judgmentRules ?? []).map((rule, idx) => (
            <li key={`rule-${idx}`}>{rule}</li>
          ))}
        </ul>
      </Card>

      {dashboard.items.length === 0 ? (
        <Card className="p-4 text-sm text-secondary-text">
          跟踪池为空，添加标的后可在此查看逐股判定。
        </Card>
      ) : (
        <div className="grid gap-3 lg:grid-cols-2">
          {dashboard.items.map((item) => (
            <StockCard key={item.code} item={item} bandPct={dashboard.bandPct} />
          ))}
        </div>
      )}
    </section>
  );
};
