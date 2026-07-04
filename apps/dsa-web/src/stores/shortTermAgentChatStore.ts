import { create } from 'zustand';
import {
  ensureShortTermSessionId,
  shortTermAgentApi,
  type ShortTermChatRequest,
  type ShortTermChatSessionItem,
} from '../api/shortTermAgent';
import { getParsedApiError, isParsedApiError, type ParsedApiError } from '../api/error';
import { generateUUID } from '../utils/uuid';
import type { ShortTermMemorySnapshot } from '../types/shortTermAgent';
import { buildWelcomeMarkdownFromSnapshot } from '../utils/shortTermWelcome';

const STORAGE_KEY = 'dsa_st_agent_session_id';

export interface ProgressStep {
  type: string;
  step?: number;
  tool?: string;
  display_name?: string;
  success?: boolean;
  duration?: number;
  message?: string;
  content?: string;
}

export interface Message {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  thinkingSteps?: ProgressStep[];
}

type StreamFailureEvent = {
  type: string;
  success?: boolean;
  content?: string;
  error?: unknown;
  message?: unknown;
  session_id?: string;
};

const newSessionId = () => ensureShortTermSessionId(generateUUID());

const getInitialSessionId = (): string => {
  if (typeof localStorage === 'undefined') {
    return newSessionId();
  }
  const saved = localStorage.getItem(STORAGE_KEY);
  return saved ? ensureShortTermSessionId(saved) : newSessionId();
};

interface State {
  messages: Message[];
  loading: boolean;
  loadingStartedAt: number | null;
  lastProgressAt: number | null;
  progressSteps: ProgressStep[];
  sessionId: string;
  sessions: ShortTermChatSessionItem[];
  sessionsLoading: boolean;
  chatError: ParsedApiError | null;
  hasInitialLoad: boolean;
  abortController: AbortController | null;
  memorySnapshot: ShortTermMemorySnapshot | null;
  welcomeMarkdown: string;
  memoryLoading: boolean;
}

interface Actions {
  loadSessions: () => Promise<void>;
  loadMemory: () => Promise<void>;
  loadInitialSession: () => Promise<void>;
  switchSession: (targetSessionId: string) => Promise<void>;
  startNewChat: () => void;
  cancelStream: () => void;
  startStream: (payload: ShortTermChatRequest) => Promise<void>;
}

export const useShortTermAgentChatStore = create<State & Actions>((set, get) => ({
  messages: [],
  loading: false,
  loadingStartedAt: null,
  lastProgressAt: null,
  progressSteps: [],
  sessionId: getInitialSessionId(),
  sessions: [],
  sessionsLoading: false,
  chatError: null,
  hasInitialLoad: false,
  abortController: null,
  memorySnapshot: null,
  welcomeMarkdown: '',
  memoryLoading: false,

  loadMemory: async () => {
    set({ memoryLoading: true });
    try {
      const { snapshot, welcome_markdown } = await shortTermAgentApi.getMemory(true);
      const welcome =
        welcome_markdown?.trim()
        || buildWelcomeMarkdownFromSnapshot(snapshot);
      set({ memorySnapshot: snapshot, welcomeMarkdown: welcome });
    } catch {
      // 快照失败不阻断对话
      set({ memorySnapshot: null, welcomeMarkdown: '' });
    } finally {
      set({ memoryLoading: false });
    }
  },

  loadSessions: async () => {
    set({ sessionsLoading: true });
    try {
      const sessions = await shortTermAgentApi.getSessions();
      set({ sessions });
    } catch {
      // ignore
    } finally {
      set({ sessionsLoading: false });
    }
  },

  loadInitialSession: async () => {
    if (get().hasInitialLoad) return;
    set({ hasInitialLoad: true, sessionsLoading: true });
    void get().loadMemory();
    try {
      const sessions = await shortTermAgentApi.getSessions();
      set({ sessions });
      const savedId = localStorage.getItem(STORAGE_KEY);
      if (savedId) {
        const sid = ensureShortTermSessionId(savedId);
        if (sessions.some((s) => s.session_id === sid)) {
          const msgs = await shortTermAgentApi.getSessionMessages(sid);
          if (msgs.length > 0) {
            set({
              sessionId: sid,
              messages: msgs.map((m) => ({
                id: m.id,
                role: m.role,
                content: m.content,
              })),
            });
          }
        } else {
          const id = newSessionId();
          set({ sessionId: id });
          localStorage.setItem(STORAGE_KEY, id);
        }
      } else {
        localStorage.setItem(STORAGE_KEY, get().sessionId);
      }
    } catch {
      // ignore
    } finally {
      set({ sessionsLoading: false });
    }
  },

  switchSession: async (targetSessionId: string) => {
    const sid = ensureShortTermSessionId(targetSessionId);
    get().abortController?.abort();
    set({ abortController: null, messages: [], sessionId: sid });
    localStorage.setItem(STORAGE_KEY, sid);
    try {
      const msgs = await shortTermAgentApi.getSessionMessages(sid);
      set({
        messages: msgs.map((m) => ({
          id: m.id,
          role: m.role,
          content: m.content,
        })),
      });
    } catch {
      // ignore
    }
  },

  startNewChat: () => {
    get().abortController?.abort();
    const id = newSessionId();
    set({
      sessionId: id,
      messages: [],
      loading: false,
      loadingStartedAt: null,
      lastProgressAt: null,
      progressSteps: [],
      chatError: null,
      abortController: null,
    });
    localStorage.setItem(STORAGE_KEY, id);
    void get().loadMemory();
  },

  cancelStream: () => {
    get().abortController?.abort();
    set({
      loading: false,
      loadingStartedAt: null,
      lastProgressAt: null,
      progressSteps: [],
      abortController: null,
    });
  },

  startStream: async (payload) => {
    if (get().loading) return;
    get().abortController?.abort();
    const ac = new AbortController();
    set({ abortController: ac });

    const streamSessionId = ensureShortTermSessionId(
      payload.session_id || get().sessionId,
    );

    const priorUserCount = get().messages.filter((m) => m.role === 'user').length;
    const isFirstTurn = priorUserCount === 0;
    const welcomePrefix = isFirstTurn ? get().welcomeMarkdown : '';

    const userMessage: Message = {
      id: Date.now().toString(),
      role: 'user',
      content: payload.message,
    };

    set((s) => ({
      messages: [...s.messages, userMessage],
      loading: true,
      loadingStartedAt: Date.now(),
      lastProgressAt: Date.now(),
      progressSteps: [],
      chatError: null,
      sessions: s.sessions.some((x) => x.session_id === streamSessionId)
        ? s.sessions
        : [
            {
              session_id: streamSessionId,
              title: payload.message.slice(0, 60),
              message_count: 1,
              created_at: new Date().toISOString(),
              last_active: new Date().toISOString(),
            },
            ...s.sessions,
          ],
    }));

    try {
      const response = await shortTermAgentApi.chatStream(
        { ...payload, session_id: streamSessionId },
        { signal: ac.signal },
      );
      const reader = response.body!.getReader();
      const decoder = new TextDecoder();
      let buf = '';
      let finalContent: string | null = null;
      let resolvedSessionId = streamSessionId;
      const steps: ProgressStep[] = [];

      const processLine = (line: string) => {
        if (!line.startsWith('data: ')) return;
        const event = JSON.parse(line.slice(6)) as ProgressStep & StreamFailureEvent;
        if (event.type === 'done') {
          if (event.success === false) {
            const failBody = (event.content ?? '').trim();
            if (failBody) {
              finalContent = failBody;
              if (event.session_id) {
                resolvedSessionId = ensureShortTermSessionId(event.session_id);
              }
              return;
            }
            throw event.error || event.message || '模型调用失败';
          }
          finalContent = event.content ?? '';
          if (event.session_id) {
            resolvedSessionId = ensureShortTermSessionId(event.session_id);
          }
          return;
        }
        if (event.type === 'error') {
          throw event.message || '对话出错';
        }
        steps.push(event);
        set((s) => ({
          progressSteps: [...s.progressSteps, event],
          lastProgressAt: Date.now(),
        }));
      };

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buf += decoder.decode(value, { stream: true });
        const lines = buf.split('\n');
        buf = lines.pop() ?? '';
        for (const line of lines) {
          if (line.trim()) processLine(line.trim());
        }
      }
      if (buf.trim().startsWith('data: ')) {
        processLine(buf.trim());
      }

      if (!ac.signal.aborted) {
        localStorage.setItem(STORAGE_KEY, resolvedSessionId);
        let assistantBody = (finalContent || '（无内容）').trim();
        if (isFirstTurn && welcomePrefix) {
          const alreadyHasSnapshot = assistantBody.includes('当前策略快照');
          if (!alreadyHasSnapshot) {
            assistantBody = `${welcomePrefix.trim()}\n\n---\n\n${assistantBody}`;
          }
        }
        set((s) => ({
          sessionId: resolvedSessionId,
          messages: [
            ...s.messages,
            {
              id: (Date.now() + 1).toString(),
              role: 'assistant',
              content: assistantBody,
              thinkingSteps: [...steps],
            },
          ],
        }));
        if (isFirstTurn) {
          void get().loadMemory();
        }
      }
    } catch (error: unknown) {
      if (!(error instanceof Error && error.name === 'AbortError')) {
        set({
          chatError: isParsedApiError(error)
            ? error
            : getParsedApiError(error),
        });
      }
    } finally {
      if (get().abortController === ac) {
        set({
          loading: false,
          loadingStartedAt: null,
          lastProgressAt: null,
          progressSteps: [],
          abortController: null,
        });
      }
      await get().loadSessions();
    }
  },
}));
