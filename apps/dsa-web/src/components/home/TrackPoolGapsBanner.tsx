import type React from 'react';
import { useCallback, useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { analysisApi } from '../../api/analysis';
import { getParsedApiError, type ParsedApiError } from '../../api/error';
import { Button, InlineAlert } from '../common';
import type { TrackPoolAnalysisGaps } from '../../types/analysis';

interface TrackPoolGapsBannerProps {
  onTasksSubmitted?: () => void;
}

export const TrackPoolGapsBanner: React.FC<TrackPoolGapsBannerProps> = ({
  onTasksSubmitted,
}) => {
  const navigate = useNavigate();
  const [gaps, setGaps] = useState<TrackPoolAnalysisGaps | null>(null);
  const [error, setError] = useState<ParsedApiError | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [isSubmitting, setIsSubmitting] = useState(false);

  const loadGaps = useCallback(async () => {
    setIsLoading(true);
    setError(null);
    try {
      const data = await analysisApi.getTrackPoolAnalysisGaps(30);
      setGaps(data);
    } catch (err) {
      setGaps(null);
      setError(getParsedApiError(err));
    } finally {
      setIsLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadGaps();
  }, [loadGaps]);

  const handleAnalyzeGaps = async () => {
    if (!gaps?.missingCount) {
      return;
    }
    setIsSubmitting(true);
    setError(null);
    try {
      await analysisApi.analyzeTrackPoolGaps({
        scope: 'missing',
        staleDays: gaps.staleDays,
        notify: false,
        forceRefresh: true,
      });
      onTasksSubmitted?.();
      await loadGaps();
    } catch (err) {
      setError(getParsedApiError(err));
    } finally {
      setIsSubmitting(false);
    }
  };

  if (isLoading || !gaps?.missingCount) {
    return error && !isLoading ? (
      <InlineAlert
        variant="warning"
        title="跟踪池缺口检查失败"
        message={error.message}
        className="mb-3 rounded-xl px-3 py-2 text-xs"
      />
    ) : null;
  }

  const names = gaps.missing
    .slice(0, 6)
    .map((m) => `${m.name || m.code}`)
    .join('、');
  const more = gaps.missingCount > 6 ? ` 等 ${gaps.missingCount} 只` : '';

  return (
    <div className="mb-3 space-y-2" data-testid="track-pool-gaps-banner">
      <InlineAlert
        variant="warning"
        title={`跟踪池 ${gaps.missingCount} 只尚未做首页分析`}
        message={
          `首页左侧历史只显示「跑过全量分析」的股票；`
          + `以下标的仅有跟踪复盘/入池记录，没有首页报告：${names}${more}。`
          + ` 请先分析，次日跟踪复盘才能对比「昨日预测 vs 今日涨跌」。`
        }
        className="rounded-xl px-3 py-2 text-xs shadow-none"
        action={(
          <div className="flex flex-wrap gap-2">
            <Button
              type="button"
              variant="primary"
              size="sm"
              isLoading={isSubmitting}
              loadingText="提交中"
              onClick={() => void handleAnalyzeGaps()}
            >
              一键分析未覆盖
            </Button>
            <Button
              type="button"
              variant="secondary"
              size="sm"
              onClick={() => navigate('/stock-memory')}
            >
              跟踪复盘页
            </Button>
          </div>
        )}
      />
      {error ? (
        <InlineAlert
          variant="danger"
          title={error.title}
          message={error.message}
          className="rounded-xl px-3 py-2 text-xs"
        />
      ) : null}
    </div>
  );
};
