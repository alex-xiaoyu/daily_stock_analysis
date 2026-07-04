import { describe, expect, it } from 'vitest';
import {
  formatElapsedSeconds,
  getChatProgressStage,
  isLongRunningChatTask,
} from '../chatProgressStage';

describe('chatProgressStage', () => {
  it('returns connecting stage when no steps', () => {
    expect(getChatProgressStage([])).toContain('连接');
  });

  it('describes tool start stage', () => {
    expect(
      getChatProgressStage([
        { type: 'tool_start', tool: 'get_hot_sectors', display_name: '热门板块' },
      ]),
    ).toContain('热门板块');
  });

  it('formats elapsed seconds', () => {
    expect(formatElapsedSeconds(0, 45000)).toBe('45 秒');
    expect(formatElapsedSeconds(0, 125000)).toBe('2 分 5 秒');
  });

  it('detects long running tasks', () => {
    expect(isLongRunningChatTask('请做今日极致复盘')).toBe(true);
    expect(isLongRunningChatTask('简单问一下')).toBe(false);
  });
});
