import React, { useCallback, useState } from 'react';
import { ChevronDown, ChevronUp } from 'lucide-react';
import { cn } from '../../utils/cn';

const STORAGE_KEY = 'dsa_st_agent_capabilities_open';

const ROWS = [
  ['读取本地复盘', 'short_term_review_*.md、胜率表、情绪 JSON'],
  ['策略自适应', 'strategy_adjuster 动态参数 + 知识库教训'],
  ['多轮记忆', '会话内上下文 + SQLite 历史'],
  ['工具补数', '行情、K 线、新闻（按需调用）'],
  ['输出规范', 'Markdown 表格、rule_id 引用、风控引用块'],
] as const;

function readInitialOpen(): boolean {
  if (typeof localStorage === 'undefined') return false;
  return localStorage.getItem(STORAGE_KEY) === '1';
}

export const CapabilitiesSection: React.FC = () => {
  const [open, setOpen] = useState(readInitialOpen);

  const toggle = useCallback(() => {
    setOpen((prev) => {
      const next = !prev;
      try {
        localStorage.setItem(STORAGE_KEY, next ? '1' : '0');
      } catch {
        // ignore
      }
      return next;
    });
  }, []);

  return (
    <section className="rounded-xl border border-white/8 bg-card/50">
      <button
        type="button"
        onClick={toggle}
        aria-expanded={open}
        className="flex w-full items-center justify-between gap-2 px-3 py-2.5 text-left sm:px-4"
      >
        <h2 className="text-sm font-semibold text-foreground">
          我的能力与工作流程
        </h2>
        <span className="flex items-center gap-1 text-xs text-secondary-text">
          {open ? '收起' : '展开'}
          {open ? (
            <ChevronUp className="h-4 w-4 text-cyan" aria-hidden />
          ) : (
            <ChevronDown className="h-4 w-4 text-cyan" aria-hidden />
          )}
        </span>
      </button>

      <div
        className={cn(
          'grid transition-[grid-template-rows] duration-200 ease-out',
          open ? 'grid-rows-[1fr]' : 'grid-rows-[0fr]',
        )}
      >
        <div className="overflow-hidden">
          <div className="border-t border-white/8 px-3 pb-3 pt-2 sm:px-4 sm:pb-4">
            <div className="overflow-x-auto">
              <table className="w-full min-w-[280px] text-left text-xs">
                <thead>
                  <tr className="border-b border-white/10 text-secondary-text">
                    <th className="py-2 pr-3 font-medium">能力</th>
                    <th className="py-2 font-medium">说明</th>
                  </tr>
                </thead>
                <tbody>
                  {ROWS.map(([cap, desc]) => (
                    <tr
                      key={cap}
                      className="border-b border-white/5 last:border-0"
                    >
                      <td className="py-2 pr-3 font-medium text-cyan/90">
                        {cap}
                      </td>
                      <td className="py-2 text-secondary-text">{desc}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      </div>
    </section>
  );
};
