import type { DailyPicksPickItem, HistoryItem, ReportSummary } from '../types/analysis';

const REASON_MIN = 15;
const REASON_MAX = 60;

function padReason(text: string): string {
  let out = text.trim();
  if (out.length < REASON_MIN) {
    out = `${out}；待补目标价与止损`;
  }
  return out.slice(0, REASON_MAX);
}

export function buildDefaultEntryReason(
  pick: DailyPicksPickItem,
  trackLabel: string,
): string {
  const score = pick.signalScore ?? pick.compositeScore;
  const parts = [`${trackLabel}观察`];
  if (score != null) {
    parts.push(`技术分${score}`);
  }
  if (pick.inflow5d != null) {
    parts.push(`近5日主力${pick.inflow5d}`);
  }
  return padReason(parts.join(' + '));
}

/** 首页个股分析报告入池时的默认理由草稿 */
export function buildAnalysisEntryReason(
  stockCode: string,
  stockName: string,
  summary: Pick<ReportSummary, 'sentimentScore' | 'operationAdvice' | 'trendPrediction'>,
): string {
  const parts = [`个股分析 ${stockName || stockCode}`];
  if (summary.sentimentScore != null) {
    parts.push(`情绪分${summary.sentimentScore}`);
  }
  const advice = (summary.operationAdvice || '').trim().replace(/\s+/g, ' ').slice(0, 24);
  if (advice) {
    parts.push(advice);
  } else {
    const trend = (summary.trendPrediction || '').trim().slice(0, 16);
    if (trend) {
      parts.push(trend);
    }
  }
  return padReason(parts.join('；'));
}

/** 跟踪复盘页手动搜索入池时的默认理由草稿 */
export function buildManualTrackPoolReason(stockCode: string, stockName?: string): string {
  const label = (stockName || stockCode).trim() || stockCode;
  return padReason(`手动跟踪 ${label}（${stockCode}），待结合盘面再定介入`);
}

/** 历史列表批量入池时的默认理由（按列表摘要字段） */
export function buildHistoryEntryReason(item: HistoryItem): string {
  return buildAnalysisEntryReason(
    item.stockCode,
    item.stockName || item.stockCode,
    {
      sentimentScore: item.sentimentScore ?? 0,
      operationAdvice: item.operationAdvice ?? '',
      trendPrediction: '',
    },
  );
}

export function isTrackPoolEligibleHistoryItem(item: HistoryItem): boolean {
  return Boolean(item.stockCode) && item.reportType !== 'market_review';
}

/** 可见历史中按股票代码去重（保留列表中首次出现的条目，通常为最新） */
export function uniqueTrackPoolHistoryItems(items: HistoryItem[]): HistoryItem[] {
  const seen = new Set<string>();
  const out: HistoryItem[] = [];
  for (const item of items) {
    if (!isTrackPoolEligibleHistoryItem(item)) {
      continue;
    }
    if (seen.has(item.stockCode)) {
      continue;
    }
    seen.add(item.stockCode);
    out.push(item);
  }
  return out;
}
