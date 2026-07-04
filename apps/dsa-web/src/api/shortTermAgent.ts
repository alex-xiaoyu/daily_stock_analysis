import apiClient from './index';
import type { ShortTermMemoryResponse } from '../types/shortTermAgent';
import { API_BASE_URL } from '../utils/constants';
import { createApiError, parseApiError } from './error';

const ST_PREFIX = 'st-agent:';

export function ensureShortTermSessionId(id: string): string {
  return id.startsWith(ST_PREFIX) ? id : `${ST_PREFIX}${id}`;
}

export interface ShortTermChatStreamOptions {
  signal?: AbortSignal;
}

export interface ShortTermChatRequest {
  message: string;
  session_id?: string;
}

export interface ShortTermChatResponse {
  success: boolean;
  content: string;
  session_id: string;
  error?: string;
}

export interface ShortTermChatSessionItem {
  session_id: string;
  title: string;
  message_count: number;
  created_at: string | null;
  last_active: string | null;
}

export interface ShortTermChatSessionMessage {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  created_at: string | null;
}

export const shortTermAgentApi = {
  async getMemory(refresh = true): Promise<ShortTermMemoryResponse> {
    const response = await apiClient.get<ShortTermMemoryResponse>(
      '/api/v1/short-term-agent/memory',
      { params: { refresh } },
    );
    return response.data;
  },

  async chat(payload: ShortTermChatRequest): Promise<ShortTermChatResponse> {
    const response = await apiClient.post<ShortTermChatResponse>(
      '/api/v1/short-term-agent/chat',
      payload,
      { timeout: 180000 },
    );
    return response.data;
  },

  async getSessions(limit = 50): Promise<ShortTermChatSessionItem[]> {
    const response = await apiClient.get<{ sessions: ShortTermChatSessionItem[] }>(
      '/api/v1/short-term-agent/chat/sessions',
      { params: { limit } },
    );
    return response.data.sessions;
  },

  async getSessionMessages(sessionId: string): Promise<ShortTermChatSessionMessage[]> {
    const sid = ensureShortTermSessionId(sessionId);
    const response = await apiClient.get<{ messages: ShortTermChatSessionMessage[] }>(
      `/api/v1/short-term-agent/chat/sessions/${encodeURIComponent(sid)}`,
    );
    return response.data.messages;
  },

  async deleteSession(sessionId: string): Promise<void> {
    const sid = ensureShortTermSessionId(sessionId);
    await apiClient.delete(
      `/api/v1/short-term-agent/chat/sessions/${encodeURIComponent(sid)}`,
    );
  },

  async chatStream(
    payload: ShortTermChatRequest,
    options?: ShortTermChatStreamOptions,
  ): Promise<Response> {
    const base = API_BASE_URL || '';
    const url = `${base}/api/v1/short-term-agent/chat/stream`;
    const response = await fetch(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
      credentials: 'include',
      signal: options?.signal,
    });
    if (!response.ok) {
      const contentType = response.headers.get('content-type') || '';
      let responseData: unknown = null;
      if (contentType.includes('application/json')) {
        responseData = await response.json().catch(() => null);
      } else {
        responseData = await response.text().catch(() => null);
      }
      const parsed = parseApiError({
        response: { status: response.status, statusText: response.statusText, data: responseData },
      });
      throw createApiError(parsed, {
        response: { status: response.status, statusText: response.statusText, data: responseData },
      });
    }
    return response;
  },
};
