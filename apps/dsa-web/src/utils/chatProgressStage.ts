import type { ProgressStep } from '../stores/shortTermAgentChatStore';

export function getChatProgressStage(steps: ProgressStep[]): string {
  if (steps.length === 0) return '正在连接模型…';
  const last = steps[steps.length - 1];
  if (last.type === 'thinking') {
    return last.message || `AI 正在思考（第 ${last.step ?? '?'} 步）…`;
  }
  if (last.type === 'tool_start') {
    return `正在调用：${last.display_name || last.tool || '工具'}…`;
  }
  if (last.type === 'tool_done') {
    const name = last.display_name || last.tool || '工具';
    return `${name} 已完成，继续分析…`;
  }
  if (last.type === 'generating') {
    return last.message || '正在生成分析报告…';
  }
  if (last.type === 'heartbeat') {
    return last.message || '仍在运行，等待模型或工具响应…';
  }
  if (last.type === 'research_phase') {
    return last.message || '研究阶段…';
  }
  return last.message || '处理中…';
}

export function formatElapsedSeconds(startedAt: number, now = Date.now()): string {
  const sec = Math.max(0, Math.floor((now - startedAt) / 1000));
  if (sec < 60) return `${sec} 秒`;
  const min = Math.floor(sec / 60);
  const rem = sec % 60;
  return rem > 0 ? `${min} 分 ${rem} 秒` : `${min} 分钟`;
}

export function isLongRunningChatTask(message?: string): boolean {
  if (!message) return false;
  const text = message.trim();
  return (
    text.includes('极致复盘')
    || text.includes('次日推荐')
    || text.includes('八节')
    || text.length > 120
  );
}

export function describeProgressStep(step: ProgressStep): {
  text: string;
  statusClass: string;
  iconClass: string;
} {
  if (step.type === 'thinking') {
    return {
      text: step.message || `第 ${step.step ?? '?'} 步：思考`,
      statusClass: 'chat-progress-item-thinking',
      iconClass: 'chat-progress-dot-thinking',
    };
  }
  if (step.type === 'tool_start') {
    return {
      text: `${step.display_name || step.tool || '工具'}…`,
      statusClass: 'chat-progress-item-tool',
      iconClass: 'chat-progress-dot-tool',
    };
  }
  if (step.type === 'tool_done') {
    const name = step.display_name || step.tool || '工具';
    const dur = step.duration != null ? ` (${step.duration}s)` : '';
    return {
      text: `${name}${dur}`,
      statusClass: step.success ? 'chat-progress-item-success' : 'chat-progress-item-danger',
      iconClass: step.success ? 'chat-progress-dot-success' : 'chat-progress-dot-danger',
    };
  }
  if (step.type === 'generating') {
    return {
      text: step.message || '生成分析报告',
      statusClass: 'chat-progress-item-generating',
      iconClass: 'chat-progress-dot-generating',
    };
  }
  if (step.type === 'heartbeat') {
    return {
      text: step.message || '仍在运行…',
      statusClass: 'chat-progress-item-generating',
      iconClass: 'chat-progress-dot-generating',
    };
  }
  return {
    text: step.message || step.type,
    statusClass: 'chat-progress-item-muted',
    iconClass: 'chat-progress-dot-muted',
  };
}
