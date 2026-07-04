import type React from 'react';
import { useCallback, useEffect, useRef, useState } from 'react';
import Markdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { BookMarked, Plus, Trash2 } from 'lucide-react';
import { analysisApi } from '../api/analysis';
import { getParsedApiError, type ParsedApiError } from '../api/error';
import { ApiErrorAlert, Button, Card, ConfirmDialog, EmptyState, InlineAlert } from '../components/common';
import { StockAutocomplete } from '../components/StockAutocomplete';
import { AddToTrackPoolDialog } from '../components/trackPool/AddToTrackPoolDialog';
import { StockMemoryReviewDashboard } from '../components/stockMemory/StockMemoryReviewDashboard';
import type { StockMemoryDashboard, TrackPoolDialogTarget, TrackPoolItem } from '../types/analysis';
import { buildManualTrackPoolReason } from '../utils/trackPoolReason';

const POLL_INTERVAL_MS = 2500;
const POLL_TIMEOUT_MS = 20 * 60 * 1000;

const MARKDOWN_PROSE_CLASS =
  'home-markdown-prose prose prose-invert prose-sm max-w-none ' +
  'prose-headings:text-foreground prose-headings:font-semibold prose-headings:mt-4 prose-headings:mb-2 ' +
  'prose-h2:text-lg prose-p:leading-relaxed prose-p:mb-3 ' +
  'prose-strong:text-foreground prose-table:border-collapse ' +
  'prose-hr:my-4 whitespace-pre-line break-words overflow-x-auto';

const StockMemoryPage: React.FC = () => {
  const [report, setReport] = useState<string | null>(null);
  const [reportDate, setReportDate] = useState<string | null>(null);
  const [dashboard, setDashboard] = useState<StockMemoryDashboard | null>(null);
  const [pool, setPool] = useState<TrackPoolItem[]>([]);
  const [isLoadingLatest, setIsLoadingLatest] = useState(true);
  const [isLoadingDashboard, setIsLoadingDashboard] = useState(true);
  const [isRunning, setIsRunning] = useState(false);
  const [notice, setNotice] = useState<{ variant: 'info' | 'success' | 'warning'; title: string; message: string } | null>(null);
  const [error, setError] = useState<ParsedApiError | null>(null);
  const [apiUnavailable, setApiUnavailable] = useState(false);
  const [addQuery, setAddQuery] = useState('');
  const [dialogTarget, setDialogTarget] = useState<TrackPoolDialogTarget | null>(null);
  const [dialogDefaultReason, setDialogDefaultReason] = useState('');
  const [isAddingPool, setIsAddingPool] = useState(false);
  const [removeCode, setRemoveCode] = useState<string | null>(null);
  const [isRemoving, setIsRemoving] = useState(false);
  const pollTimerRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const pollStartedAtRef = useRef<number | null>(null);

  const stopPolling = useCallback(() => {
    if (pollTimerRef.current) {
      clearInterval(pollTimerRef.current);
      pollTimerRef.current = null;
    }
    pollStartedAtRef.current = null;
  }, []);

  useEffect(() => () => stopPolling(), [stopPolling]);

  const loadPageData = useCallback(async () => {
    setIsLoadingLatest(true);
    setIsLoadingDashboard(true);
    setApiUnavailable(false);
    try {
      const [latest, trackPool, dash] = await Promise.all([
        analysisApi.getLatestStockMemory(),
        analysisApi.getTrackPool(),
        analysisApi.getStockMemoryDashboard(false),
      ]);
      setPool(trackPool.items ?? []);
      setDashboard(dash);
      const content = latest.content?.trim();
      if (content) {
        setReport(content);
        setReportDate(latest.date ?? null);
      }
    } catch (err) {
      const parsed = getParsedApiError(err);
      const isMissingApi = parsed.status === 404
        && (parsed.message.includes('stock-memory') || parsed.message.includes('Not Found'));
      if (isMissingApi) {
        setApiUnavailable(true);
      } else {
        setError(parsed);
      }
    } finally {
      setIsLoadingLatest(false);
      setIsLoadingDashboard(false);
    }
  }, []);

  useEffect(() => {
    void loadPageData();
  }, [loadPageData]);

  const pollTaskStatus = useCallback(
    async (taskId: string) => {
      stopPolling();
      pollStartedAtRef.current = Date.now();

      const tick = async () => {
        if (
          pollStartedAtRef.current != null
          && Date.now() - pollStartedAtRef.current > POLL_TIMEOUT_MS
        ) {
          stopPolling();
          setIsRunning(false);
          setNotice({
            variant: 'warning',
            title: '复盘超时',
            message: '任务仍在后台执行，请稍后刷新页面查看 reports/stock_memory_*.md',
          });
          return;
        }

        try {
          const status = await analysisApi.getStatus(taskId);
          if (status.status === 'completed') {
            stopPolling();
            setIsRunning(false);
            const text = status.stockMemoryReport?.trim();
            if (text) {
              setReport(text);
              setReportDate(new Date().toISOString().slice(0, 10));
            }
            await loadPageData();
            setNotice({
              variant: 'success',
              title: '复盘完成',
              message: '报告已生成并保存到 reports 目录',
            });
            setError(null);
            return;
          }

          if (status.status === 'failed') {
            stopPolling();
            setIsRunning(false);
            setError(getParsedApiError(new Error(status.error || '跟踪复盘任务失败')));
            setNotice(null);
          }
        } catch (err) {
          stopPolling();
          setIsRunning(false);
          setError(getParsedApiError(err));
          setNotice(null);
        }
      };

      await tick();
      pollTimerRef.current = setInterval(() => {
        void tick();
      }, POLL_INTERVAL_MS);
    },
    [loadPageData, stopPolling],
  );

  const handleRunReview = useCallback(async () => {
    setIsRunning(true);
    setNotice(null);
    setError(null);
    stopPolling();

    try {
      const accepted = await analysisApi.triggerStockMemory();
      setNotice({
        variant: 'info',
        title: '复盘已提交',
        message: accepted.message || '正在逐只对比昨日预测与今日走势…',
      });
      if (accepted.taskId) {
        await pollTaskStatus(accepted.taskId);
      } else {
        setIsRunning(false);
      }
    } catch (err) {
      setIsRunning(false);
      setError(getParsedApiError(err));
      setNotice(null);
    }
  }, [pollTaskStatus, stopPolling]);

  const handleOpenAddDialog = useCallback(
    (code: string, name?: string) => {
      const normalized = code.trim();
      if (!normalized) {
        return;
      }
      const displayName = (name || normalized).trim() || normalized;
      setDialogTarget({ code: normalized, name: displayName });
      setDialogDefaultReason(buildManualTrackPoolReason(normalized, displayName));
    },
    [],
  );

  const handleConfirmAdd = useCallback(
    async (entryReason: string) => {
      if (!dialogTarget) {
        return;
      }
      setIsAddingPool(true);
      try {
        const res = await analysisApi.addTrackPoolFromPick({
          code: dialogTarget.code,
          name: dialogTarget.name ?? dialogTarget.code,
          entryReason,
          source: 'manual_pick',
        });
        setDialogTarget(null);
        setAddQuery('');
        await loadPageData();
        setNotice({
          variant: res.added ? 'success' : 'warning',
          title: res.added ? '已加入跟踪池' : '已在池中',
          message: res.message,
        });
      } catch (err) {
        setError(getParsedApiError(err));
      } finally {
        setIsAddingPool(false);
      }
    },
    [dialogTarget, loadPageData],
  );

  const handleConfirmRemove = useCallback(async () => {
    if (!removeCode) {
      return;
    }
    setIsRemoving(true);
    try {
      const res = await analysisApi.removeTrackPoolItem(removeCode);
      setRemoveCode(null);
      await loadPageData();
      setNotice({
        variant: 'success',
        title: '已移除',
        message: res.message,
      });
    } catch (err) {
      setError(getParsedApiError(err));
    } finally {
      setIsRemoving(false);
    }
  }, [removeCode, loadPageData]);

  return (
    <div className="flex h-full min-h-0 flex-col overflow-hidden">
      <header className="shrink-0 border-b border-subtle px-4 py-4 md:px-6">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="min-w-0">
            <h1 className="flex items-center gap-2 text-lg font-semibold text-foreground">
              <BookMarked className="h-5 w-5 text-[hsl(var(--primary))]" aria-hidden="true" />
              跟踪复盘
            </h1>
            <p className="mt-1 text-sm text-secondary-text">
              跟踪池内标的：昨日操作建议 vs 今日涨跌；可从首页个股分析或每日选股手动入池
            </p>
          </div>
          <Button
            type="button"
            variant="primary"
            size="md"
            isLoading={isRunning}
            loadingText="复盘中"
            onClick={() => void handleRunReview()}
            className="shrink-0"
            disabled={pool.length === 0 && !isRunning}
          >
            <BookMarked className="h-4 w-4" aria-hidden="true" />
            运行日复盘
          </Button>
        </div>
      </header>

      <div className="flex-1 min-h-0 overflow-y-auto px-4 py-4 md:px-6">
        {apiUnavailable ? (
          <div className="mb-3">
            <InlineAlert
              variant="warning"
              title="后端 API 未就绪"
              message="请重启 Web 服务以加载跟踪复盘接口：python main.py --webui-only，然后刷新本页。"
              className="rounded-xl px-3 py-2 text-xs shadow-none"
            />
          </div>
        ) : null}

        {notice ? (
          <div className="mb-3">
            <InlineAlert
              variant={notice.variant}
              title={notice.title}
              message={notice.message}
              className="rounded-xl px-3 py-2 text-xs shadow-none"
            />
          </div>
        ) : null}

        {error ? (
          <div className="mb-3">
            <ApiErrorAlert error={error} onDismiss={() => setError(null)} />
          </div>
        ) : null}

        <StockMemoryReviewDashboard
          dashboard={dashboard}
          isLoading={isLoadingDashboard}
        />

        <Card className="mb-4 p-4">
          <div className="flex flex-wrap items-end justify-between gap-3">
            <p className="text-sm font-medium text-foreground">
              跟踪池（{pool.length} 只）
            </p>
            <div className="flex min-w-0 flex-1 flex-wrap items-center justify-end gap-2 sm:max-w-md">
              <div className="min-w-[12rem] flex-1">
                <StockAutocomplete
                  value={addQuery}
                  onChange={setAddQuery}
                  onSubmit={(code, name) => handleOpenAddDialog(code, name)}
                  placeholder="添加股票代码或名称"
                  disabled={isAddingPool}
                />
              </div>
              <Button
                type="button"
                variant="secondary"
                size="sm"
                disabled={!addQuery.trim()}
                onClick={() => {
                  const code = addQuery.trim();
                  if (code) {
                    handleOpenAddDialog(code);
                  }
                }}
              >
                <Plus className="h-3.5 w-3.5" aria-hidden="true" />
                添加入池
              </Button>
            </div>
          </div>
          {pool.length === 0 ? (
            <p className="mt-2 text-xs text-secondary-text">
              池为空。可在上方搜索添加入池，或在首页个股分析报告、每日选股候选中「加入跟踪池」。
            </p>
          ) : (
            <ul className="mt-3 space-y-2">
              {pool.map((item) => (
                <li
                  key={item.code}
                  className="flex items-start justify-between gap-2 rounded-lg border border-subtle bg-muted/30 px-2.5 py-2"
                >
                  <div className="min-w-0 flex-1 text-xs text-foreground">
                    <span className="font-mono">{item.code}</span>
                    {item.name ? ` ${item.name}` : ''}
                    {item.status ? (
                      <span className="ml-1 text-secondary-text">({item.status})</span>
                    ) : null}
                    {item.entryReason ? (
                      <p className="mt-0.5 text-[11px] leading-snug text-secondary-text line-clamp-2">
                        {item.entryReason}
                      </p>
                    ) : (
                      <p className="mt-0.5 text-[11px] text-amber-400/90">待补充入池理由</p>
                    )}
                  </div>
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    className="shrink-0 text-secondary-text hover:text-danger"
                    aria-label={`从跟踪池移除 ${item.code}`}
                    onClick={() => setRemoveCode(item.code)}
                  >
                    <Trash2 className="h-4 w-4" aria-hidden="true" />
                  </Button>
                </li>
              ))}
            </ul>
          )}
        </Card>

        {isLoadingLatest && !report ? (
          <Card className="flex h-48 items-center justify-center text-sm text-secondary-text">
            加载历史报告…
          </Card>
        ) : null}

        {!isLoadingLatest && !report && !isRunning ? (
          <EmptyState
            title="暂无复盘报告"
            description={
              pool.length > 0
                ? '点击「运行日复盘」生成跟踪池日报。'
                : '请先向跟踪池添加标的，再运行复盘。'
            }
          />
        ) : null}

        {report ? (
          <Card className="p-4 md:p-5">
            <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
              <p className="text-sm font-medium text-foreground">
                {reportDate ? `${reportDate} ` : ''}
                完整报告（Markdown）
              </p>
              {isRunning ? (
                <span className="text-xs text-secondary-text">更新中…</span>
              ) : null}
            </div>
            <div
              data-testid="stock-memory-report"
              className={MARKDOWN_PROSE_CLASS}
            >
              <Markdown remarkPlugins={[remarkGfm]}>{report}</Markdown>
            </div>
          </Card>
        ) : null}
      </div>

      <AddToTrackPoolDialog
        isOpen={dialogTarget !== null}
        pick={dialogTarget}
        trackLabel="手动添加"
        defaultReason={dialogDefaultReason}
        isSubmitting={isAddingPool}
        onConfirm={(reason) => void handleConfirmAdd(reason)}
        onCancel={() => setDialogTarget(null)}
      />

      <ConfirmDialog
        isOpen={removeCode !== null}
        title="移出跟踪池"
        message={removeCode ? `确认将 ${removeCode} 从跟踪池移除？移除后不再参与日复盘。` : ''}
        confirmText={isRemoving ? '移除中…' : '确认移除'}
        cancelText="取消"
        isDanger
        onConfirm={() => void handleConfirmRemove()}
        onCancel={() => setRemoveCode(null)}
      />
    </div>
  );
};

export default StockMemoryPage;
