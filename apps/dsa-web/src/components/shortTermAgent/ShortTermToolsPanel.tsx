import React, { useCallback, useState } from 'react';
import { PanelRight, X } from 'lucide-react';
import { cn } from '../../utils/cn';
import { Button } from '../common';
import { CapabilitiesSection } from './CapabilitiesSection';
import { QuickCommandCards } from './QuickCommandCards';
import { StrategySnapshotCard } from './StrategySnapshotCard';
import type { ShortTermMemorySnapshot } from '../../types/shortTermAgent';
import type { QuickCommandItem } from '../../types/shortTermAgent';

const STORAGE_KEY = 'dsa_st_agent_tools_panel_open';

function readInitialOpen(): boolean {
  if (typeof localStorage === 'undefined') return false;
  return localStorage.getItem(STORAGE_KEY) === '1';
}

interface ShortTermToolsPanelProps {
  snapshot: ShortTermMemorySnapshot | null;
  memoryLoading: boolean;
  commands: readonly QuickCommandItem[];
  onQuickSend: (message: string) => void;
  quickDisabled?: boolean;
  onRefreshMemory: () => void;
  /** 移动端抽屉 */
  mobileOpen: boolean;
  onMobileOpenChange: (open: boolean) => void;
}

const PanelContent: React.FC<{
  snapshot: ShortTermMemorySnapshot | null;
  memoryLoading: boolean;
  commands: readonly QuickCommandItem[];
  onQuickSend: (message: string) => void;
  quickDisabled?: boolean;
}> = ({ snapshot, memoryLoading, commands, onQuickSend, quickDisabled }) => (
  <div className="space-y-3 p-3">
    <StrategySnapshotCard snapshot={snapshot} loading={memoryLoading} />
    <div>
      <p className="mb-2 text-xs font-medium text-secondary-text">快捷提问</p>
      <QuickCommandCards
        commands={commands}
        onSelect={onQuickSend}
        disabled={quickDisabled}
      />
    </div>
    <CapabilitiesSection />
  </div>
);

export const ShortTermToolsPanel: React.FC<ShortTermToolsPanelProps> = ({
  snapshot,
  memoryLoading,
  commands,
  onQuickSend,
  quickDisabled,
  onRefreshMemory,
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

  const handleQuick = useCallback(
    (msg: string) => {
      onQuickSend(msg);
      onMobileOpenChange(false);
    },
    [onQuickSend, onMobileOpenChange],
  );

  return (
    <>
      {/* 桌面：右侧工具栏 */}
      <div className="hidden min-h-0 shrink-0 lg:flex">
        {!desktopOpen && (
          <button
            type="button"
            onClick={() => setDesktopOpenPersist(true)}
            className="flex w-9 flex-col items-center justify-center gap-1 rounded-l-xl border border-r-0 border-white/8 bg-card/60 py-4 text-[10px] text-secondary-text hover:border-cyan/30 hover:text-cyan"
            title="展开工具面板"
          >
            <PanelRight className="h-4 w-4" />
            <span className="text-[10px]">工具</span>
          </button>
        )}
        <div
          className={cn(
            'flex h-full flex-col overflow-hidden rounded-r-xl border border-white/8 bg-card/82 transition-[width] duration-200',
            desktopOpen ? 'w-72 xl:w-80' : 'w-0 border-0',
          )}
        >
          {desktopOpen && (
            <>
              <div className="flex items-center justify-between border-b border-white/8 px-3 py-2">
                <span className="text-xs font-semibold text-foreground">
                  策略与快捷工具
                </span>
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => setDesktopOpenPersist(false)}
                  aria-label="收起工具面板"
                >
                  <X className="h-4 w-4" />
                </Button>
              </div>
              <div className="min-h-0 flex-1 overflow-y-auto">
                <PanelContent
                  snapshot={snapshot}
                  memoryLoading={memoryLoading}
                  commands={commands}
                  onQuickSend={handleQuick}
                  quickDisabled={quickDisabled}
                />
              </div>
            </>
          )}
        </div>
      </div>

      {/* 移动端：抽屉 */}
      {mobileOpen && (
        <div
          className="fixed inset-0 z-50 lg:hidden"
          onClick={() => onMobileOpenChange(false)}
        >
          <div className="page-drawer-overlay absolute inset-0" />
          <div
            className="absolute bottom-0 right-0 top-0 flex w-[min(100%,20rem)] flex-col overflow-hidden border-l border-white/10 bg-card/95 shadow-xl"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between border-b border-white/8 px-3 py-3">
              <span className="text-sm font-semibold">策略与快捷工具</span>
              <div className="flex gap-1">
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={onRefreshMemory}
                  disabled={memoryLoading}
                >
                  刷新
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
            <div className="flex-1 overflow-y-auto">
              <PanelContent
                snapshot={snapshot}
                memoryLoading={memoryLoading}
                commands={commands}
                onQuickSend={handleQuick}
                quickDisabled={quickDisabled}
              />
            </div>
          </div>
        </div>
      )}
    </>
  );
};
