import { describe, expect, it } from 'vitest';
import { extractNextDayActionFromRawResult, resolveNextDayAction } from '../extractNextDayAction';

describe('extractNextDayAction', () => {
  it('reads nested dashboard payload', () => {
    const raw = {
      dashboard: {
        core_conclusion: {
          position_advice: {
            next_day_action: '明天主操作：减仓30%',
          },
        },
      },
    };
    expect(extractNextDayActionFromRawResult(raw)).toBe('明天主操作：减仓30%');
  });

  it('prefers summary when present', () => {
    expect(resolveNextDayAction('来自摘要', { dashboard: {} })).toBe('来自摘要');
  });

  it('reads camelCase keys after toCamelCase deep transform', () => {
    const raw = {
      dashboard: {
        coreConclusion: {
          positionAdvice: {
            nextDayAction: '明天主操作：持有不动',
          },
        },
      },
    };
    expect(extractNextDayActionFromRawResult(raw)).toBe('明天主操作：持有不动');
  });
});
