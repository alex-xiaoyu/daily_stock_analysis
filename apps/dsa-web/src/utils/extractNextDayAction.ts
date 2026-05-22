/**
 * Read position_advice.next_day_action from API summary or persisted raw_result.
 * Mirrors backend src/utils/data_processing.extract_next_day_action.
 */
export function extractNextDayActionFromRawResult(rawResult: unknown): string | undefined {
  if (!rawResult || typeof rawResult !== 'object') {
    return undefined;
  }

  const candidates: Record<string, unknown>[] = [rawResult as Record<string, unknown>];
  const dashboard = (rawResult as Record<string, unknown>).dashboard;
  if (dashboard && typeof dashboard === 'object') {
    candidates.push(dashboard as Record<string, unknown>);
  }

  for (const payload of candidates) {
    const core = payload.core_conclusion ?? payload.coreConclusion;
    if (!core || typeof core !== 'object') {
      continue;
    }
    const posAdvice =
      (core as Record<string, unknown>).position_advice
      ?? (core as Record<string, unknown>).positionAdvice;
    if (!posAdvice || typeof posAdvice !== 'object') {
      continue;
    }
    const action =
      (posAdvice as Record<string, unknown>).next_day_action
      ?? (posAdvice as Record<string, unknown>).nextDayAction;
    if (typeof action === 'string') {
      const text = action.trim();
      if (text) {
        return text;
      }
    }
  }

  return undefined;
}

export function resolveNextDayAction(
  summaryAction?: string,
  rawResult?: unknown,
): string | undefined {
  const fromSummary = summaryAction?.trim();
  if (fromSummary) {
    return fromSummary;
  }
  return extractNextDayActionFromRawResult(rawResult);
}
