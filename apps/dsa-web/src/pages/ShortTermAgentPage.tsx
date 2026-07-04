import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Bot, Loader2, Menu, PanelRight, Plus, RefreshCw, Send } from 'lucide-react';
import { cn } from '../utils/cn';
import {
  ApiErrorAlert,
  Button,
  ConfirmDialog,
  ScrollArea,
} from '../components/common';
import { ChatLoadingIndicator } from '../components/shortTermAgent/ChatLoadingIndicator';
import { ChatMarkdown } from '../components/shortTermAgent/ChatMarkdown';
import { ShortTermHistoryPanel } from '../components/shortTermAgent/ShortTermHistoryPanel';
import { ShortTermToolsPanel } from '../components/shortTermAgent/ShortTermToolsPanel';
import { useShortTermAgentChatStore } from '../stores/shortTermAgentChatStore';
import { shortTermAgentApi } from '../api/shortTermAgent';
import { SHORT_TERM_QUICK_COMMANDS } from '../utils/shortTermWelcome';

const ShortTermAgentPage: React.FC = () => {
  const [input, setInput] = useState('');
  const [historyOpen, setHistoryOpen] = useState(false);
  const [toolsOpen, setToolsOpen] = useState(false);
  const [deleteConfirmId, setDeleteConfirmId] = useState<string | null>(null);
  const endRef = useRef<HTMLDivElement>(null);

  const {
    messages,
    loading,
    loadingStartedAt,
    lastProgressAt,
    progressSteps,
    sessionId,
    sessions,
    sessionsLoading,
    chatError,
    memorySnapshot,
    welcomeMarkdown,
    memoryLoading,
    loadSessions,
    loadMemory,
    loadInitialSession,
    switchSession,
    startNewChat,
    startStream,
    cancelStream,
  } = useShortTermAgentChatStore();

  useEffect(() => {
    document.title = '短线助手 - DSA';
    void loadInitialSession();
  }, [loadInitialSession]);

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages, progressSteps, loading]);

  const handleSend = useCallback(
    async (text?: string) => {
      const msg = (text ?? input).trim();
      if (!msg || loading) return;
      setInput('');
      await startStream({ message: msg, session_id: sessionId });
    },
    [input, loading, sessionId, startStream],
  );

  const showWelcomeInEmpty =
    messages.length === 0 && !loading && welcomeMarkdown.trim().length > 0;

  const pendingUserMessage = [...messages]
    .reverse()
    .find((m) => m.role === 'user')?.content;

  return (
    <div className="flex h-[calc(100vh-5rem)] w-full min-w-0 overflow-hidden lg:h-[calc(100vh-2rem)]">
      <ShortTermHistoryPanel
        sessions={sessions}
        sessionId={sessionId}
        sessionsLoading={sessionsLoading}
        onSwitchSession={switchSession}
        onNewChat={startNewChat}
        mobileOpen={historyOpen}
        onMobileOpenChange={setHistoryOpen}
      />

      <ConfirmDialog
        isOpen={Boolean(deleteConfirmId)}
        title="删除对话"
        message="删除后不可恢复，确认吗？"
        confirmText="删除"
        cancelText="取消"
        isDanger
        onConfirm={() => {
          if (deleteConfirmId) {
            void shortTermAgentApi.deleteSession(deleteConfirmId).then(() => {
              void loadSessions();
              if (deleteConfirmId === sessionId) startNewChat();
            });
          }
          setDeleteConfirmId(null);
        }}
        onCancel={() => setDeleteConfirmId(null)}
      />

      <div className="flex min-h-0 min-w-0 flex-1 flex-col rounded-xl border border-white/8 bg-card/40 lg:rounded-none">
        <header className="flex flex-shrink-0 items-center gap-2 border-b border-white/8 px-3 py-2.5">
          <button
            type="button"
            className="rounded-lg p-1.5 lg:hidden"
            onClick={() => setHistoryOpen(true)}
            aria-label="对话历史"
          >
            <Menu className="h-5 w-5" />
          </button>
          <Bot className="h-5 w-5 shrink-0 text-cyan" />
          <div className="min-w-0 flex-1">
            <h1 className="text-base font-bold text-foreground">短线助手</h1>
            <p className="truncate text-[10px] text-secondary-text">
              {loading
                ? '分析进行中，请勿重复发送…'
                : '专注对话 · 左右侧栏可展开「历史」与「工具」'}
            </p>
          </div>
          <Button
            variant="secondary"
            size="sm"
            onClick={() => {
              startNewChat();
              setHistoryOpen(false);
            }}
            title="开始新的对话"
            className="shrink-0"
          >
            <Plus className="h-4 w-4" />
            <span className="hidden sm:inline">新对话</span>
          </Button>
          <Button
            variant="ghost"
            size="sm"
            onClick={() => void loadMemory()}
            disabled={memoryLoading}
            title="刷新策略快照"
            className="hidden sm:inline-flex"
          >
            <RefreshCw
              className={cn('h-4 w-4', memoryLoading && 'animate-spin')}
            />
          </Button>
          <Button
            variant="ghost"
            size="sm"
            className="lg:hidden"
            onClick={() => setToolsOpen(true)}
            title="策略与快捷工具"
          >
            <PanelRight className="h-4 w-4" />
          </Button>
        </header>

        {chatError && (
          <div className="flex-shrink-0 px-3 pt-2">
            <ApiErrorAlert error={chatError} />
          </div>
        )}

        <ScrollArea className="min-h-0 flex-1 px-3 py-3 sm:px-5">
          <div className="mx-auto max-w-4xl space-y-5 xl:max-w-5xl">
            {showWelcomeInEmpty && (
              <div className="rounded-xl border border-cyan/20 bg-card/80 px-4 py-4 text-sm sm:px-5">
                <ChatMarkdown content={welcomeMarkdown} />
                <p className="mt-4 text-xs leading-relaxed text-secondary-text">
                  首条回复会附带策略快照。快捷提问请点右侧「工具」。
                </p>
              </div>
            )}

            {messages.map((m) => (
              <div
                key={m.id}
                className={cn(
                  'rounded-xl px-4 py-4 text-sm sm:px-5',
                  m.role === 'user'
                    ? 'ml-4 max-w-[92%] bg-primary/15 text-foreground sm:ml-8'
                    : 'mr-1 border border-white/8 bg-card/85 shadow-sm sm:mr-2',
                )}
              >
                {m.role === 'assistant' ? (
                  <ChatMarkdown content={m.content} />
                ) : (
                  <p className="whitespace-pre-wrap leading-relaxed">{m.content}</p>
                )}
              </div>
            ))}

            {loading && loadingStartedAt != null && lastProgressAt != null && (
              <ChatLoadingIndicator
                progressSteps={progressSteps}
                startedAt={loadingStartedAt}
                lastProgressAt={lastProgressAt}
                pendingMessage={pendingUserMessage}
                onCancel={cancelStream}
              />
            )}
            <div ref={endRef} />
          </div>
        </ScrollArea>

        <div className="flex flex-shrink-0 gap-2 border-t border-white/8 p-3">
          <textarea
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && !e.shiftKey) {
                e.preventDefault();
                void handleSend();
              }
            }}
            rows={2}
            placeholder={
              loading
                ? '分析进行中，请稍候…'
                : '问短线：推荐、策略、教训、风控…'
            }
            className={cn(
              'min-h-[48px] flex-1 resize-none rounded-xl border px-3 py-2 text-sm text-foreground outline-none',
              loading
                ? 'cursor-not-allowed border-white/6 bg-card/40 text-secondary-text'
                : 'border-white/10 bg-card/60 focus:border-cyan/50',
            )}
            disabled={loading}
          />
          <Button
            variant="primary"
            className="self-end min-w-[44px]"
            disabled={loading || !input.trim()}
            onClick={() => void handleSend()}
            title={loading ? '分析进行中' : '发送'}
          >
            {loading ? (
              <Loader2 className="h-4 w-4 animate-spin" />
            ) : (
              <Send className="h-4 w-4" />
            )}
          </Button>
        </div>
      </div>

      <ShortTermToolsPanel
        snapshot={memorySnapshot}
        memoryLoading={memoryLoading}
        commands={SHORT_TERM_QUICK_COMMANDS}
        onQuickSend={(msg) => void handleSend(msg)}
        quickDisabled={loading}
        onRefreshMemory={() => void loadMemory()}
        mobileOpen={toolsOpen}
        onMobileOpenChange={setToolsOpen}
      />
    </div>
  );
};

export default ShortTermAgentPage;
