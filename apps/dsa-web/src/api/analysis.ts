import apiClient from './index';
import { toCamelCase } from './utils';
import type {
  AnalysisRequest,
  AnalysisResult,
  AnalyzeResponse,
  AnalyzeAsyncResponse,
  AnalysisReport,
  DailyPicksAccepted,
  DailyPicksLatest,
  StockMemoryAccepted,
  StockMemoryLatest,
  StockMemoryDashboard,
  TrackPoolResponse,
  TrackPoolAddRequest,
  TrackPoolAddResponse,
  TrackPoolAnalysisGaps,
  BatchTaskAcceptedResponse,
  DailyPicksPicksResponse,
  MarketReviewAccepted,
  MarketReviewRequest,
  TaskStatus,
  TaskListResponse,
} from '../types/analysis';

// ============ API Interfaces ============

export const analysisApi = {
  /**
   * Trigger stock analysis.
   * @param data Analysis request payload
   * @returns Sync mode returns AnalysisResult; async mode returns accepted task payloads
   */
  analyze: async (data: AnalysisRequest): Promise<AnalyzeResponse> => {
    const requestData = {
      stock_code: data.stockCode,
      stock_codes: data.stockCodes,
      report_type: data.reportType || 'detailed',
      force_refresh: data.forceRefresh || false,
      async_mode: data.asyncMode || false,
      stock_name: data.stockName,
      original_query: data.originalQuery,
      selection_source: data.selectionSource,
      skills: data.skills,
      ...(data.notify !== undefined && { notify: data.notify }),
    };

    const response = await apiClient.post<Record<string, unknown>>(
      '/api/v1/analysis/analyze',
      requestData
    );

    const result = toCamelCase<AnalyzeResponse>(response.data);

    // Ensure the sync analysis report payload is converted recursively.
    if ('report' in result && result.report) {
      result.report = toCamelCase<AnalysisReport>(result.report);
    }

    return result;
  },

  /**
   * Trigger analysis in async mode.
   * @param data Analysis request payload
   * @returns Accepted task payloads; throws DuplicateTaskError on 409
   */
  analyzeAsync: async (data: AnalysisRequest): Promise<AnalyzeAsyncResponse> => {
    const requestData = {
      stock_code: data.stockCode,
      stock_codes: data.stockCodes,
      report_type: data.reportType || 'detailed',
      force_refresh: data.forceRefresh || false,
      async_mode: true,
      stock_name: data.stockName,
      original_query: data.originalQuery,
      selection_source: data.selectionSource,
      skills: data.skills,
      ...(data.notify !== undefined && { notify: data.notify }),
    };

    const response = await apiClient.post<Record<string, unknown>>(
      '/api/v1/analysis/analyze',
      requestData,
      {
        // Allow 202 accepted responses in addition to standard success codes.
        validateStatus: (status) => status === 200 || status === 202 || status === 409,
      }
    );

    // Handle duplicate submission compatibility.
    if (response.status === 409) {
      const errorData = toCamelCase<{
        error: string;
        message: string;
        stockCode: string;
        existingTaskId: string;
      }>(response.data);
      throw new DuplicateTaskError(errorData.stockCode, errorData.existingTaskId, errorData.message);
    }

    return toCamelCase<AnalyzeAsyncResponse>(response.data);
  },

  /**
   * Trigger market review in background mode.
   */
  triggerMarketReview: async (data: MarketReviewRequest = {}): Promise<MarketReviewAccepted> => {
    const response = await apiClient.post<Record<string, unknown>>(
      '/api/v1/analysis/market-review',
      {
        send_notification: data.sendNotification ?? true,
      },
      {
        validateStatus: (status) => status === 202 || status === 409,
      }
    );

    if (response.status === 409) {
      const detail = response.data?.detail;
      const message = detail && typeof detail === 'object' && 'message' in detail
        ? String((detail as { message?: unknown }).message || '')
        : String(response.data?.message || '');
      throw new Error(message || '大盘复盘正在执行中，请稍后再试');
    }

    return toCamelCase<MarketReviewAccepted>(response.data);
  },

  /**
   * Trigger daily stock picks scan in background mode.
   */
  triggerDailyPicks: async (): Promise<DailyPicksAccepted> => {
    const response = await apiClient.post<Record<string, unknown>>(
      '/api/v1/analysis/daily-picks',
      {},
      {
        validateStatus: (status) => status === 202 || status === 409,
      }
    );

    if (response.status === 409) {
      const detail = response.data?.detail;
      const message = detail && typeof detail === 'object' && 'message' in detail
        ? String((detail as { message?: unknown }).message || '')
        : String(response.data?.message || '');
      throw new Error(message || '每日选股正在执行中，请稍后再试');
    }

    return toCamelCase<DailyPicksAccepted>(response.data);
  },

  /**
   * Load the latest persisted daily picks markdown report.
   */
  getLatestDailyPicks: async (): Promise<DailyPicksLatest> => {
    const response = await apiClient.get<Record<string, unknown>>(
      '/api/v1/analysis/daily-picks/latest'
    );
    return toCamelCase<DailyPicksLatest>(response.data);
  },

  triggerStockMemory: async (): Promise<StockMemoryAccepted> => {
    const response = await apiClient.post<Record<string, unknown>>(
      '/api/v1/analysis/stock-memory',
      {},
      {
        validateStatus: (status) => status === 202 || status === 409,
      }
    );

    if (response.status === 409) {
      const detail = response.data?.detail;
      const message = detail && typeof detail === 'object' && 'message' in detail
        ? String((detail as { message?: unknown }).message || '')
        : String(response.data?.message || '');
      throw new Error(message || '跟踪复盘正在执行中，请稍后再试');
    }

    return toCamelCase<StockMemoryAccepted>(response.data);
  },

  getLatestStockMemory: async (): Promise<StockMemoryLatest> => {
    const response = await apiClient.get<Record<string, unknown>>(
      '/api/v1/analysis/stock-memory/latest'
    );
    return toCamelCase<StockMemoryLatest>(response.data);
  },

  getStockMemoryDashboard: async (live = false): Promise<StockMemoryDashboard> => {
    const response = await apiClient.get<Record<string, unknown>>(
      '/api/v1/analysis/stock-memory/dashboard',
      { params: { live } },
    );
    return toCamelCase<StockMemoryDashboard>(response.data);
  },

  getTrackPoolAnalysisGaps: async (staleDays = 30): Promise<TrackPoolAnalysisGaps> => {
    const response = await apiClient.get<Record<string, unknown>>(
      '/api/v1/analysis/stock-memory/analysis-gaps',
      { params: { stale_days: staleDays } },
    );
    return toCamelCase<TrackPoolAnalysisGaps>(response.data);
  },

  analyzeTrackPoolGaps: async (body: {
    scope?: 'missing' | 'all';
    staleDays?: number;
    reportType?: string;
    notify?: boolean;
    forceRefresh?: boolean;
  } = {}): Promise<BatchTaskAcceptedResponse> => {
    const response = await apiClient.post<Record<string, unknown>>(
      '/api/v1/analysis/stock-memory/analyze-gaps',
      {
        scope: body.scope ?? 'missing',
        stale_days: body.staleDays ?? 30,
        report_type: body.reportType ?? 'detailed',
        notify: body.notify ?? false,
        force_refresh: body.forceRefresh ?? true,
      },
      { validateStatus: (status) => status === 200 || status === 202 },
    );
    return toCamelCase<BatchTaskAcceptedResponse>(response.data);
  },

  getTrackPool: async (): Promise<TrackPoolResponse> => {
    const response = await apiClient.get<Record<string, unknown>>(
      '/api/v1/analysis/stock-memory/track-pool'
    );
    return toCamelCase<TrackPoolResponse>(response.data);
  },

  removeTrackPoolItem: async (code: string): Promise<TrackPoolAddResponse> => {
    const response = await apiClient.delete<Record<string, unknown>>(
      `/api/v1/analysis/stock-memory/track-pool/${encodeURIComponent(code)}`
    );
    return toCamelCase<TrackPoolAddResponse>(response.data);
  },

  addTrackPoolFromPick: async (body: TrackPoolAddRequest): Promise<TrackPoolAddResponse> => {
    const code = body?.code?.trim();
    const entryReason = body?.entryReason?.trim();
    if (!code) {
      throw new Error('缺少股票代码');
    }
    if (!entryReason) {
      throw new Error('请填写入池理由（15–60 字）');
    }
    const payload = {
      code,
      name: (body.name ?? code).trim() || code,
      entry_reason: entryReason,
      source: body.source ?? 'daily_picks_manual',
      target_price: body.targetPrice ?? null,
      stop_loss_price: body.stopLossPrice ?? null,
      expected_period: body.expectedPeriod ?? '短线3-8天',
    };
    const response = await apiClient.post<Record<string, unknown>>(
      '/api/v1/analysis/stock-memory/track-pool/from-pick',
      payload,
    );
    return toCamelCase<TrackPoolAddResponse>(response.data);
  },

  getLatestDailyPicksPicks: async (): Promise<DailyPicksPicksResponse> => {
    const response = await apiClient.get<Record<string, unknown>>(
      '/api/v1/analysis/daily-picks/picks'
    );
    return toCamelCase<DailyPicksPicksResponse>(response.data);
  },

  /**
   * Get async task status.
   * @param taskId Task ID
   */
  getStatus: async (taskId: string): Promise<TaskStatus> => {
    const response = await apiClient.get<Record<string, unknown>>(
      `/api/v1/analysis/status/${taskId}`
    );

    const data = toCamelCase<TaskStatus>(response.data);

    // Ensure nested result payloads are converted recursively.
    if (data.result) {
      data.result = toCamelCase<AnalysisResult>(data.result);
      if (data.result.report) {
        data.result.report = toCamelCase<AnalysisReport>(data.result.report);
      }
    }

    return data;
  },

  /**
   * Get task list.
   * @param params Filter parameters
   */
  getTasks: async (params?: {
    status?: string;
    limit?: number;
  }): Promise<TaskListResponse> => {
    const response = await apiClient.get<Record<string, unknown>>(
      '/api/v1/analysis/tasks',
      { params }
    );

    const data = toCamelCase<TaskListResponse>(response.data);

    return data;
  },

  /**
   * Get the SSE stream URL.
   */
  getTaskStreamUrl: (): string => {
    // Read API base URL from the shared client.
    const baseUrl = apiClient.defaults.baseURL || '';
    return `${baseUrl}/api/v1/analysis/tasks/stream`;
  },

};

// ============ Custom Error Classes ============

/**
 * Duplicate task error.
 */
export class DuplicateTaskError extends Error {
  stockCode: string;
  existingTaskId: string;

  constructor(stockCode: string, existingTaskId: string, message?: string) {
    super(message || `股票 ${stockCode} 正在分析中`);
    this.name = 'DuplicateTaskError';
    this.stockCode = stockCode;
    this.existingTaskId = existingTaskId;
  }
}
