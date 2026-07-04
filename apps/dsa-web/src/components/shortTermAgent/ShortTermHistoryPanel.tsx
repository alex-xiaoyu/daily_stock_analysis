import React, { useCallback, useState } from 'react';
import { PanelLeft, Plus, X } from 'lucide-react';
import { cn } from '../../utils/cn';
import { Button, ScrollArea } from '../common';
import type { ShortTermChatSessionItem } from '../../api/shortTermAgent';

const STORAGE_KEY = 'dsa_st_agent_history_panel_open';

function readInitialOpen(): boolean {
  if (typeof localStorage === 'undefined') return false;
  return localStorage.getItem(STORAGE_KEY) === '1';
}

interface ShortTermHistoryPanelProps {
  sessions: ShortTermChatSessionItem[];
  sessionId: string;
  sessionsLoading: boolean;
  onSwitchSession: (id: string) => void;
  onNewChat: () => void;
  mobileOpen: boolean;
  onMobileOpenChange: (open: boolean) => void;
}

const SessionList: React.FC<{
  sessions: ShortTermChatSessionItem[];
  sessionId: string;
  sessionsLoading: boolean;
  onSwitchSession: (id: string) => void;
  onItemClick?: () => void;
}> = ({ sessions, sessionId, sessionsLoading, onSwitchSession, onItemClick }) => (
  <ScrollArea className="flex-1 px-2 py-2">
    {sessionsLoading ? (
      <p className="px-2 py-4 text-xs text-secondary-text">加载中…</p>
    ) : sessions.length === 0 ? (
      <p className="px-2 py-4 text-xs text-secondary-text">暂无历史</p>
    ) : (
      <div className="space-y-1">
        {sessions.map((s) => (
          <button
            key={s.session_id}
            type="button"
            onClick={() => {
              void onSwitchSession(s.session_id);
              onItemClick?.();
            }}
            className={cn(
              'w-full rounded-lg px-3 py-2.5 text-left transition-colors',
              s.session_id === sessionId
                ? 'bg-primary/15 text-primary ring-1 ring-primary/25'
                : 'text-secondary-text hover:bg-hover hover:text-foreground',
            )}
          >
            <div className="line-clamp-2 text-sm font-medium leading-snug">
              {s.title || '新对话'}
            </div>
            <div className="mt-1.5 text-xs leading-none opacity-70">
              {s.message_count} 条消息
            </div>
          </button>
        ))}
      </div>
    )}
  </ScrollArea>
);

export const ShortTermHistoryPanel: React.FC<ShortTermHistoryPanelProps> = ({
  sessions,
  sessionId,
  sessionsLoading,
  onSwitchSession,
  onNewChat,
  mobileOpen,
  onMobileOpenChange,
}) => {
  const [desktopOpen, setDesktopOpen] = useState(readInitialOpen);

  const setDesktopOpenPersist = useCallback((next: boolean) => {
    setDesktopOpen(next);
    try {
      localStorage.setItem(STORAGE_KEY, next ? '1' : '0');
    } catch {
      // ignore
    }
  }, []);

  const handleNewChat = useCallback(
    (closeMobile?: boolean) => {
      onNewChat();
      if (closeMobile) onMobileOpenChange(false);
    },
    [onNewChat, onMobileOpenChange],
  );

  return (
    <>
      <div className="hidden min-h-0 shrink-0 lg:flex">
        {!desktopOpen && (
          <button
            type="button"
            onClick={() => setDesktopOpenPersist(true)}
            className="flex w-9 flex-col items-center justify-center gap-1 rounded-r-xl border border-l-0 border-white/8 bg-card/60 py-4 text-[10px] text-secondary-text hover:border-cyan/30 hover:text-cyan"
            title="展开对话历史"
          >
            <PanelLeft className="h-4 w-4" />
            <span>历史</span>
          </button>
        )}
        <div
          className={cn(
            'flex h-full flex-col overflow-hidden rounded-l-xl border border-r-0 border-white/8 bg-card/82 transition-[width] duration-200',
            desktopOpen ? 'w-56 xl:w-64' : 'w-0 border-0',
          )}
        >
          {desktopOpen && (
            <>
              <div className="flex items-center justify-between border-b border-white/8 px-3 py-2">
                <span className="text-xs font-semibold text-foreground">
                  对话历史
                </span>
                <div className="flex items-center gap-0.5">
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={() => handleNewChat()}
                    title="新对话"
                  >
                    <Plus className="h-4 w-4" />
                  </Button>
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={() => setDesktopOpenPersist(false)}
                    aria-label="收起对话历史"
                  >
                    <X className="h-4 w-4" />
                  </Button>
                </div>
              </div>
              <SessionList
                sessions={sessions}
                sessionId={sessionId}
                sessionsLoading={sessionsLoading}
                onSwitchSession={onSwitchSession}
              />
            </>
          )}
        </div>
      </div>

      {mobileOpen && (
        <div
          className="fixed inset-0 z-40 lg:hidden"
          onClick={() => onMobileOpenChange(false)}
        >
          <div className="page-drawer-overlay absolute inset-0" />
          <div
            className="absolute bottom-0 left-0 top-0 flex w-72 flex-col overflow-hidden border-r border-white/10 bg-card/95"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between border-b border-white/8 px-3 py-3">
              <span className="text-sm font-semibold">对话历史</span>
              <div className="flex gap-0.5">
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => handleNewChat(true)}
                >
                  <Plus className="h-4 w-4" />
                </Button>
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => onMobileOpenChange(false)}
                  aria-label="关闭"
                >
                  <X className="h-4 w-4" />
                </Button>
              </div>
            </div>
            <SessionList
              sessions={sessions}
              sessionId={sessionId}
              sessionsLoading={sessionsLoading}
              onSwitchSession={onSwitchSession}
              onItemClick={() => onMobileOpenChange(false)}
            />
          </div>
        </div>
      )}
    </>
  );
};
