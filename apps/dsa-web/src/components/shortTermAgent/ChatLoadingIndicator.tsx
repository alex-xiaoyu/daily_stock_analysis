import React, { useEffect, useMemo, useState } from 'react';
import { Bot, Loader2 } from 'lucide-react';
import { cn } from '../../utils/cn';
import type { ProgressStep } from '../../stores/shortTermAgentChatStore';
import {
  describeProgressStep,
  formatElapsedSeconds,
  getChatProgressStage,
  isLongRunningChatTask,
} from '../../utils/chatProgressStage';

interface ChatLoadingIndicatorProps {
  progressSteps: ProgressStep[];
  startedAt: number;
  lastProgressAt: number;
  pendingMessage?: string;
  onCancel?: () => void;
}

const VISIBLE_STEP_LIMIT = 8;

export const ChatLoadingIndicator: React.FC<ChatLoadingIndicatorProps> = ({
  progressSteps,
  startedAt,
  lastProgressAt,
  pendingMessage,
  onCancel,
}) => {
  const [now, setNow] = useState(() => Date.now());

  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, []);

  const stage = getChatProgressStage(progressSteps);
  const elapsed = formatElapsedSeconds(startedAt, now);
  const longTask = isLongRunningChatTask(pendingMessage);
  const toolDoneCount = progressSteps.filter((s) => s.type === 'tool_done').length;
  const lastStep = progressSteps[progressSteps.length - 1]?.step;

  const visibleSteps = useMemo(
    () => progressSteps.slice(-VISIBLE_STEP_LIMIT),
    [progressSteps],
  );

  const showSlowHint = longTask && now - startedAt >= 8000;
  const showVerySlowHint = longTask && now - startedAt >= 45000;
  const staleSeconds = Math.floor((now - lastProgressAt) / 1000);
  const waitingModel = staleSeconds >= 25;

  return (
    <div className="flex gap-3 sm:gap-4" role="status" aria-live="polite" aria-busy="true">
      <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full border border-cyan/25 bg-cyan/10 text-cyan">
        <Bot className="h-4 w-4" />
      </div>

      <div className="min-w-0 flex-1 max-w-[min(100%,48rem)] overflow-hidden rounded-2xl rounded-tl-sm border border-cyan/25 bg-card/85 px-4 py-4 shadow-sm sm:px-5">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
          <div className="flex items-center gap-2.5">
            <Loader2 className="h-4 w-4 shrink-0 animate-spin text-cyan" />
            <span className="text-sm font-semibold text-foreground">正在分析</span>
          </div>
          <span className="text-xs tabular-nums text-secondary-text">
            已用时 {elapsed}
          </span>
          {onCancel && (
            <button
              type="button"
              onClick={onCancel}
              className="text-xs text-secondary-text underline-offset-2 hover:text-foreground hover:underline"
            >
              取消
            </button>
          )}
          {lastStep != null && (
            <span className="text-xs text-secondary-text">
              · 步骤 {lastStep}
            </span>
          )}
          {toolDoneCount > 0 && (
            <span className="text-xs text-secondary-text">
              · 已完成 {toolDoneCount} 次数据拉取
            </span>
          )}
        </div>

        <p className="mt-2 text-sm leading-relaxed text-foreground">{stage}</p>

        {longTask && (
          <p className="mt-2 text-xs leading-relaxed text-cyan/90">
            深度任务会依次拉取盘面、板块、新闻并多轮推理，通常需要 2~6 分钟，请耐心等待。
          </p>
        )}

        {waitingModel && (
          <p className="mt-2 rounded-lg border border-cyan/20 bg-cyan/5 px-3 py-2 text-xs leading-relaxed text-cyan/95">
            已 {staleSeconds} 秒无新进度，通常是在等待免费模型响应或限流重试，并非卡死。
          </p>
        )}

        {showSlowHint && !waitingModel && (
          <p className="mt-2 rounded-lg border border-amber-500/20 bg-amber-500/8 px-3 py-2 text-xs leading-relaxed text-amber-200/90">
            仍在运行中，未卡死。{toolDoneCount === 0 ? '若长时间无工具调用，可能在等待模型响应。' : '后台正在继续计算。'}
          </p>
        )}

        {showVerySlowHint && (
          <p className="mt-2 text-[11px] leading-relaxed text-secondary-text">
            超过 45 秒属正常情况；请勿刷新或重复发送，完成后会自动显示全文。
          </p>
        )}

        {visibleSteps.length > 0 && (
          <div className="mt-3 space-y-1.5 border-t border-white/6 pt-3">
            <p className="text-[10px] font-medium uppercase tracking-wider text-muted-text">
              执行进度
            </p>
            {visibleSteps.map((step, idx) => {
              const { text, statusClass, iconClass } = describeProgressStep(step);
              const isLast = idx === visibleSteps.length - 1;
              return (
                <div
                  key={`${step.type}-${step.tool ?? ''}-${step.step ?? idx}-${idx}`}
                  className={cn(
                    'chat-progress-item',
                    statusClass,
                    isLast && step.type !== 'tool_done' && 'ring-1 ring-cyan/20',
                  )}
                >
                  <span
                    className={cn(
                      'chat-progress-dot',
                      iconClass,
                      isLast && step.type !== 'tool_done' && 'animate-pulse',
                    )}
                  />
                  <span className="leading-relaxed">{text}</span>
                </div>
              );
            })}
          </div>
        )}

        {visibleSteps.length === 0 && (
          <div className="mt-3 flex items-center gap-2 text-xs text-secondary-text">
            <span className="inline-flex gap-1">
              <span className="h-1.5 w-1.5 animate-bounce rounded-full bg-cyan/70 [animation-delay:0ms]" />
              <span className="h-1.5 w-1.5 animate-bounce rounded-full bg-cyan/70 [animation-delay:150ms]" />
              <span className="h-1.5 w-1.5 animate-bounce rounded-full bg-cyan/70 [animation-delay:300ms]" />
            </span>
            <span>连接服务端并准备工具…</span>
          </div>
        )}
      </div>
    </div>
  );
};
