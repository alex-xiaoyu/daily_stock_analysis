import { describe, expect, it } from 'vitest';
import {
  buildHistoryEntryReason,
  buildManualTrackPoolReason,
  isTrackPoolEligibleHistoryItem,
  uniqueTrackPoolHistoryItems,
} from '../trackPoolReason';
import type { HistoryItem } from '../../types/analysis';

const base: HistoryItem = {
  id: 1,
  queryId: 'q1',
  stockCode: '600519',
  stockName: '贵州茅台',
  sentimentScore: 70,
  operationAdvice: '持有观察',
  createdAt: '2026-05-22',
};

describe('trackPoolReason batch helpers', () => {
  it('builds manual track pool default reason', () => {
    const reason = buildManualTrackPoolReason('600519', '贵州茅台');
    expect(reason.length).toBeGreaterThanOrEqual(15);
    expect(reason.length).toBeLessThanOrEqual(60);
    expect(reason).toContain('600519');
  });

  it('builds padded history entry reason', () => {
    const reason = buildHistoryEntryReason(base);
    expect(reason.length).toBeGreaterThanOrEqual(15);
    expect(reason.length).toBeLessThanOrEqual(60);
    expect(reason).toContain('贵州茅台');
  });

  it('dedupes by stock code and skips market review', () => {
    const items: HistoryItem[] = [
      base,
      { ...base, id: 2, stockCode: '600519', stockName: '贵州茅台' },
      {
        ...base,
        id: 3,
        stockCode: '300750',
        stockName: '宁德时代',
        reportType: 'market_review',
      },
      { ...base, id: 4, stockCode: '300750', stockName: '宁德时代' },
    ];
    const unique = uniqueTrackPoolHistoryItems(items);
    expect(unique).toHaveLength(2);
    expect(unique.map((i) => i.stockCode)).toEqual(['600519', '300750']);
    expect(isTrackPoolEligibleHistoryItem(items[2])).toBe(false);
  });
});
