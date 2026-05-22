import type React from 'react';
import { useCallback, useEffect, useRef, useState } from 'react';
import Markdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { Plus, Sparkles, Trash2 } from 'lucide-react';
import { analysisApi } from '../api/analysis';
import { getParsedApiError, type ParsedApiError } from '../api/error';
import { ApiErrorAlert, Button, Card, ConfirmDialog, EmptyState, InlineAlert } from '../components/common';
import { AddToTrackPoolDialog } from '../components/trackPool/AddToTrackPoolDialog';
import { buildDefaultEntryReason } from '../utils/trackPoolReason';
import type { DailyPicksPickItem, DailyPicksPicksResponse } from '../types/analysis';

const POLL_INTERVAL_MS = 2500;
const POLL_TIMEOUT_MS = 30 * 60 * 1000;

const MARKDOWN_PROSE_CLASS =
  'home-markdown-prose prose prose-invert prose-sm max-w-none ' +
  'prose-headings:text-foreground prose-headings:font-semibold prose-headings:mt-4 prose-headings:mb-2 ' +
  'prose-h2:text-lg prose-p:leading-relaxed prose-p:mb-3 ' +
  'prose-strong:text-foreground prose-table:border-collapse ' +
  'prose-hr:my-4 whitespace-pre-line break-words overflow-x-auto';

const DailyPicksPage: React.FC = () => {
  const [report, setReport] = useState<string | null>(null);
  const [reportDate, setReportDate] = useState<string | null>(null);
  const [isLoadingLatest, setIsLoadingLatest] = useState(true);
  const [isScanning, setIsScanning] = useState(false);
  const [notice, setNotice] = useState<{ variant: 'info' | 'success' | 'warning'; title: string; message: string } | null>(null);
  const [error, setError] = useState<ParsedApiError | null>(null);
  const [apiUnavailable, setApiUnavailable] = useState(false);
  const [picksData, setPicksData] = useState<DailyPicksPicksResponse | null>(null);
  const [poolCodes, setPoolCodes] = useState<Set<string>>(new Set());
  const [dialogPick, setDialogPick] = useState<DailyPicksPickItem | null>(null);
  const [removePoolCode, setRemovePoolCode] = useState<string | null>(null);
  const [isRemovingPool, setIsRemovingPool] = useState(false);
  const [dialogTrack, setDialogTrack] = useState('');
  const [dialogDefaultReason, setDialogDefaultReason] = useState('');
  const [isAddingPool, setIsAddingPool] = useState(false);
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

  const loadPicksAndPool = useCallback(async () => {
    try {
      const [picks, pool] = await Promise.all([
        analysisApi.getLatestDailyPicksPicks(),
        analysisApi.getTrackPool(),
      ]);
      setPicksData(picks);
      setPoolCodes(new Set(pool.items.map((i) => i.code)));
    } catch {
      setPicksData(null);
    }
  }, []);

  const loadLatest = useCallback(async () => {
    setIsLoadingLatest(true);
    setApiUnavailable(false);
    try {
      const latest = await analysisApi.getLatestDailyPicks();
      const content = latest.content?.trim();
      if (content) {
        setReport(content);
        setReportDate(latest.date ?? null);
      }
      await loadPicksAndPool();
    } catch (err) {
      const parsed = getParsedApiError(err);
      const isMissingApi = parsed.status === 404
        && parsed.message.includes('daily-picks');
      if (isMissingApi) {
        setApiUnavailable(true);
      } else {
        setError(parsed);
      }
    } finally {
      setIsLoadingLatest(false);
    }
  }, [loadPicksAndPool]);

  useEffect(() => {
    void loadLatest();
  }, [loadLatest]);

  const openAddDialog = useCallback((pick: DailyPicksPickItem, trackLabel: string) => {
    setDialogPick(pick);
    setDialogTrack(trackLabel);
    setDialogDefaultReason(buildDefaultEntryReason(pick, trackLabel));
  }, []);

  const handleConfirmAddPool = useCallback(
    async (entryReason: string) => {
      if (!dialogPick) {
        return;
      }
      setIsAddingPool(true);
      try {
        const source = dialogTrack.includes('强势') ? 'daily_picks_momentum_manual' : 'daily_picks_winrate_manual';
        const res = await analysisApi.addTrackPoolFromPick({
          code: dialogPick.code,
          name: dialogPick.name ?? dialogPick.code,
          entryReason,
          source,
        });
        setDialogPick(null);
        await loadPicksAndPool();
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
    [dialogPick, dialogTrack, loadPicksAndPool],
  );

  const handleConfirmRemovePool = useCallback(async () => {
    if (!removePoolCode) {
      return;
    }
    setIsRemovingPool(true);
    try {
      const res = await analysisApi.removeTrackPoolItem(removePoolCode);
      setRemovePoolCode(null);
      await loadPicksAndPool();
      setNotice({
        variant: 'success',
        title: '已移出跟踪池',
        message: res.message,
      });
    } catch (err) {
      setError(getParsedApiError(err));
    } finally {
      setIsRemovingPool(false);
    }
  }, [removePoolCode, loadPicksAndPool]);

  const renderPickRow = (pick: DailyPicksPickItem, trackLabel: string) => {
    const inPool = poolCodes.has(pick.code);
    return (
      <tr key={`${trackLabel}-${pick.code}`} className="border-t border-subtle/60">
        <td className="py-2 pr-3 font-mono text-xs">{pick.code}</td>
        <td className="py-2 pr-3 text-sm">{pick.name ?? '—'}</td>
        <td className="py-2 pr-3 text-xs text-secondary-text">{pick.signalScore ?? pick.compositeScore ?? '—'}</td>
        <td className="py-2 text-right">
          {inPool ? (
            <Button
              type="button"
              variant="ghost"
              size="sm"
              className="text-secondary-text hover:text-danger"
              onClick={() => setRemovePoolCode(pick.code)}
            >
              <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
              移出池
            </Button>
          ) : (
            <Button
              type="button"
              variant="secondary"
              size="sm"
              onClick={() => openAddDialog(pick, trackLabel)}
            >
              <Plus className="h-3.5 w-3.5" aria-hidden="true" />
              加入跟踪池
            </Button>
          )}
        </td>
      </tr>
    );
  };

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
          setIsScanning(false);
          setNotice({
            variant: 'warning',
            title: '扫描超时',
            message: '任务仍在后台执行，请稍后刷新页面查看 reports/daily_picks_*.md',
          });
          return;
        }

        try {
          const status = await analysisApi.getStatus(taskId);
          if (status.status === 'completed') {
            stopPolling();
            setIsScanning(false);
            const text = status.dailyPicksReport?.trim();
            if (text) {
              setReport(text);
              setReportDate(new Date().toISOString().slice(0, 10));
            } else {
              await loadLatest();
            }
            await loadPicksAndPool();
            setNotice({
              variant: 'success',
              title: '扫描完成',
              message: '报告已生成；可选候选已列出，可带理由加入跟踪池',
            });
            setError(null);
            return;
          }

          if (status.status === 'failed') {
            stopPolling();
            setIsScanning(false);
            setError(getParsedApiError(new Error(status.error || '每日选股任务失败')));
            setNotice(null);
          }
        } catch (err) {
          stopPolling();
          setIsScanning(false);
          setError(getParsedApiError(err));
          setNotice(null);
        }
      };

      await tick();
      pollTimerRef.current = setInterval(() => {
        void tick();
      }, POLL_INTERVAL_MS);
    },
    [loadLatest, loadPicksAndPool, stopPolling],
  );

  const handleStartScan = useCallback(async () => {
    setIsScanning(true);
    setNotice(null);
    setError(null);
    stopPolling();

    try {
      const accepted = await analysisApi.triggerDailyPicks();
      setNotice({
        variant: 'info',
        title: '扫描已提交',
        message: accepted.message || '正在全市场量化筛选，请稍候…',
      });
      if (accepted.taskId) {
        await pollTaskStatus(accepted.taskId);
      } else {
        setIsScanning(false);
      }
    } catch (err) {
      setIsScanning(false);
      setError(getParsedApiError(err));
      setNotice(null);
    }
  }, [pollTaskStatus, stopPolling]);

  return (
    <div className="flex h-full min-h-0 flex-col overflow-hidden">
      <header className="shrink-0 border-b border-subtle px-4 py-4 md:px-6">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="min-w-0">
            <h1 className="flex items-center gap-2 text-lg font-semibold text-foreground">
              <Sparkles className="h-5 w-5 text-[hsl(var(--primary))]" aria-hidden="true" />
              每日选股
            </h1>
            <p className="mt-1 text-sm text-secondary-text">
              基于全市场流动性 + 大盘/板块/技术面，筛选下一交易日介入候选（与持仓无关）。
              扫描后可手动带理由入池；自动入池默认仅 Momentum Top 1–2。
            </p>
          </div>
          <Button
            type="button"
            variant="primary"
            size="md"
            isLoading={isScanning}
            loadingText="扫描中"
            onClick={() => void handleStartScan()}
            className="shrink-0"
          >
            <Sparkles className="h-4 w-4" aria-hidden="true" />
            开始扫描
          </Button>
        </div>
      </header>

      <div className="flex-1 min-h-0 overflow-y-auto px-4 py-4 md:px-6">
        {apiUnavailable ? (
          <div className="mb-3">
            <InlineAlert
              variant="warning"
              title="后端 API 未就绪"
              message="当前 Web 服务仍是旧进程，未加载「每日选股」接口。请在项目目录重启：python main.py --webui-only，然后刷新本页。"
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

        {isLoadingLatest && !report ? (
          <Card className="flex h-48 items-center justify-center text-sm text-secondary-text">
            加载历史报告…
          </Card>
        ) : null}

        {!isLoadingLatest && !report && !isScanning ? (
          <EmptyState
            title="暂无选股报告"
            description="点击「开始扫描」运行量化筛选；首次扫描可能需要数分钟（取决于候选池大小与数据源）。"
          />
        ) : null}

        {picksData && (picksData.winrate.length > 0 || picksData.momentum.length > 0) ? (
          <Card className="mb-4 p-4">
            <p className="mb-3 text-sm font-medium text-foreground">
              {picksData.date ? `${picksData.date} ` : ''}
              候选列表 · 加入跟踪池需填写 15–60 字理由
            </p>
            {picksData.winrate.length > 0 ? (
              <div className="mb-4 overflow-x-auto">
                <p className="mb-2 text-xs font-medium text-secondary-text">保守推荐</p>
                <table className="w-full text-left text-sm">
                  <thead>
                    <tr className="text-xs text-secondary-text">
                      <th className="pb-1 pr-3">代码</th>
                      <th className="pb-1 pr-3">名称</th>
                      <th className="pb-1 pr-3">技术分</th>
                      <th className="pb-1 text-right">操作</th>
                    </tr>
                  </thead>
                  <tbody>{picksData.winrate.map((p) => renderPickRow(p, '保守'))}</tbody>
                </table>
              </div>
            ) : null}
            {picksData.momentum.length > 0 ? (
              <div className="overflow-x-auto">
                <p className="mb-2 text-xs font-medium text-secondary-text">强势观察</p>
                <table className="w-full text-left text-sm">
                  <thead>
                    <tr className="text-xs text-secondary-text">
                      <th className="pb-1 pr-3">代码</th>
                      <th className="pb-1 pr-3">名称</th>
                      <th className="pb-1 pr-3">技术分</th>
                      <th className="pb-1 text-right">操作</th>
                    </tr>
                  </thead>
                  <tbody>{picksData.momentum.map((p) => renderPickRow(p, '强势'))}</tbody>
                </table>
              </div>
            ) : null}
          </Card>
        ) : null}

        {report ? (
          <Card className="p-4 md:p-5">
            <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
              <p className="text-sm font-medium text-foreground">
                {reportDate ? `${reportDate} ` : ''}
                明日潜力介入候选
              </p>
              {isScanning ? (
                <span className="text-xs text-secondary-text">更新中…</span>
              ) : null}
            </div>
            <div
              data-testid="daily-picks-report"
              className={MARKDOWN_PROSE_CLASS}
            >
              <Markdown remarkPlugins={[remarkGfm]}>{report}</Markdown>
            </div>
          </Card>
        ) : null}
      </div>

      <ConfirmDialog
        isOpen={removePoolCode !== null}
        title="移出跟踪池"
        message={removePoolCode ? `确认将 ${removePoolCode} 从跟踪池移除？` : ''}
        confirmText={isRemovingPool ? '移除中…' : '确认移除'}
        cancelText="取消"
        isDanger
        onConfirm={() => void handleConfirmRemovePool()}
        onCancel={() => setRemovePoolCode(null)}
      />

      <AddToTrackPoolDialog
        key={dialogPick ? `${dialogPick.code}-${dialogTrack}` : 'closed'}
        isOpen={dialogPick != null}
        pick={dialogPick}
        trackLabel={dialogTrack}
        defaultReason={dialogDefaultReason}
        isSubmitting={isAddingPool}
        onConfirm={(reason) => void handleConfirmAddPool(reason)}
        onCancel={() => setDialogPick(null)}
      />
    </div>
  );
};

export default DailyPicksPage;
