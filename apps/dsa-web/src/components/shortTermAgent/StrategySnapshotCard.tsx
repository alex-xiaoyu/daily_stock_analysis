import React, { useCallback, useState } from 'react';
import { Activity, ChevronDown, ChevronUp, Gauge, Shield } from 'lucide-react';
import type { ShortTermMemorySnapshot } from '../../types/shortTermAgent';
import { cn } from '../../utils/cn';

const STORAGE_KEY = 'dsa_st_agent_snapshot_open';

interface StrategySnapshotCardProps {
  snapshot: ShortTermMemorySnapshot | null;
  loading?: boolean;
  className?: string;
}

function fmtPct(v: number | undefined): string {
  if (v == null || Number.isNaN(v)) return '—';
  return `${Math.round(v * 100)}%`;
}

function readInitialOpen(): boolean {
  if (typeof localStorage === 'undefined') return false;
  return localStorage.getItem(STORAGE_KEY) === '1';
}

export const StrategySnapshotCard: React.FC<StrategySnapshotCardProps> = ({
  snapshot,
  loading,
  className,
}) => {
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

  const em = snapshot?.market_emotion;
  const active = snapshot?.active_strategy;
  const params = active?.params;

  const phase = em?.phase ?? active?.phase_label ?? '—';
  const updatedAt = snapshot?.as_of ?? active?.as_of ?? '—';
  const barDate =
    snapshot?.market_bar_date ?? snapshot?.effective_trading_date ?? '—';
  const staleHint = snapshot?.market_cache_stale
    ? ' · 涨跌统计可能滞后'
    : '';
  const collapsedHint = params
    ? `${phase} · 推荐≤${params.max_recommendations ?? '—'} · 接力≤${params.max_relay_in_pool ?? '—'} · 总仓≤${params.max_total_position_pct ?? '—'}%`
    : phase;

  return (
    <div
      className={cn(
        'rounded-xl border border-cyan/20 bg-gradient-to-br from-cyan/5 to-card/80',
        className,
      )}
    >
      <button
        type="button"
        onClick={toggle}
        aria-expanded={open}
        className="flex w-full items-center justify-between gap-2 px-3 py-2.5 text-left sm:px-4"
      >
        <span className="flex min-w-0 items-center gap-2 text-sm font-semibold text-cyan">
          <Gauge className="h-4 w-4 shrink-0" />
          <span className="truncate">当前策略快照</span>
          {loading && (
            <span className="shrink-0 text-xs font-normal text-secondary-text">
              刷新中…
            </span>
          )}
        </span>
        <span className="flex shrink-0 items-center gap-1 text-xs text-secondary-text">
          {open ? '收起' : '展开'}
          {open ? (
            <ChevronUp className="h-4 w-4 text-cyan" aria-hidden />
          ) : (
            <ChevronDown className="h-4 w-4 text-cyan" aria-hidden />
          )}
        </span>
      </button>

      {!open && (
        <p className="border-t border-cyan/10 px-3 pb-2.5 text-xs text-secondary-text sm:px-4">
          {collapsedHint}
        </p>
      )}

      <div
        className={cn(
          'grid transition-[grid-template-rows] duration-200 ease-out',
          open ? 'grid-rows-[1fr]' : 'grid-rows-[0fr]',
        )}
      >
        <div className="overflow-hidden">
          <div className="border-t border-cyan/10 px-3 pb-3 pt-2 sm:px-4 sm:pb-4">
            <div className="grid gap-3 sm:grid-cols-3">
              <div className="rounded-lg border border-white/8 bg-card/50 px-3 py-2">
                <div className="flex items-center gap-1.5 text-[10px] uppercase tracking-wide text-secondary-text">
                  <Activity className="h-3 w-3" />
                  情绪阶段
                </div>
                <p className="mt-1 text-sm font-medium text-foreground">{phase}</p>
                {em?.participation_mode && (
                  <p className="text-[10px] text-secondary-text">
                    模式 {em.participation_mode}
                  </p>
                )}
              </div>

              <div className="rounded-lg border border-white/8 bg-card/50 px-3 py-2">
                <div className="text-[10px] uppercase tracking-wide text-secondary-text">
                  动态参数
                </div>
                <ul className="mt-1 space-y-0.5 text-xs text-foreground">
                  <li>
                    推荐 ≤ <strong>{params?.max_recommendations ?? '—'}</strong> 只
                  </li>
                  <li>
                    接力 ≤ <strong>{params?.max_relay_in_pool ?? '—'}</strong> 只
                  </li>
                  <li>
                    低吸目标{' '}
                    <strong>{fmtPct(params?.prefer_low_absorb_ratio)}</strong>
                  </li>
                  <li>
                    总仓 ≤ <strong>{params?.max_total_position_pct ?? '—'}%</strong>
                  </li>
                </ul>
              </div>

              <div className="rounded-lg border border-white/8 bg-card/50 px-3 py-2">
                <div className="flex items-center gap-1.5 text-[10px] uppercase tracking-wide text-secondary-text">
                  <Shield className="h-3 w-3" />
                  最新调整
                </div>
                <p className="mt-1 text-[10px] text-secondary-text">{updatedAt}</p>
                <p className="mt-1 line-clamp-3 text-xs text-foreground">
                  {active?.adjustments?.[active.adjustments.length - 1]?.reason
                    ?? active?.explanation?.adjustment_items?.[
                      (active.explanation.adjustment_items?.length ?? 1) - 1
                    ]?.reason
                    ?? '运行 --short-term-review 后更新'}
                </p>
              </div>
              <div className="rounded-lg border border-white/8 bg-card/50 px-3 py-2 sm:col-span-3">
                <div className="text-[10px] uppercase tracking-wide text-secondary-text">
                  数据时效
                </div>
                <p className="mt-1 text-xs text-foreground">
                  数据截至 <strong>{updatedAt}</strong>
                  {barDate !== '—' && (
                    <>
                      {' '}
                      · 行情基准日 <strong>{barDate}</strong>
                    </>
                  )}
                  {staleHint && (
                    <span className="text-warning">{staleHint}</span>
                  )}
                </p>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
};
