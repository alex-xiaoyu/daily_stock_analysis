import type React from 'react';
import { useEffect, useState } from 'react';
import { createPortal } from 'react-dom';
import type { TrackPoolDialogTarget } from '../../types/analysis';

const REASON_MIN = 15;
const REASON_MAX = 60;

type AddToTrackPoolDialogProps = {
  isOpen: boolean;
  pick: TrackPoolDialogTarget | null;
  trackLabel: string;
  defaultReason?: string;
  isSubmitting?: boolean;
  onConfirm: (entryReason: string) => void;
  onCancel: () => void;
};

export const AddToTrackPoolDialog: React.FC<AddToTrackPoolDialogProps> = ({
  isOpen,
  pick,
  trackLabel,
  defaultReason = '',
  isSubmitting = false,
  onConfirm,
  onCancel,
}) => {
  const [reason, setReason] = useState(defaultReason);

  useEffect(() => {
    if (isOpen && pick) {
      setReason(defaultReason);
    }
  }, [isOpen, pick?.code, defaultReason]);

  if (!isOpen || !pick) {
    return null;
  }

  const trimmed = reason.trim();
  const valid = trimmed.length >= REASON_MIN && trimmed.length <= REASON_MAX;

  const dialog = (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-sm"
      onClick={onCancel}
      role="presentation"
    >
      <div
        className="mx-4 w-full max-w-md rounded-xl border border-border/70 bg-elevated p-6 shadow-2xl"
        onClick={(e) => e.stopPropagation()}
        role="dialog"
        aria-labelledby="add-track-pool-title"
      >
        <h3 id="add-track-pool-title" className="mb-1 text-lg font-medium text-foreground">
          加入跟踪池
        </h3>
        <p className="mb-4 text-sm text-secondary-text">
          {pick.name ?? pick.code}（{pick.code}）· {trackLabel}
        </p>
        <label className="mb-1 block text-xs font-medium text-secondary-text" htmlFor="entry-reason">
          入池理由（{REASON_MIN}–{REASON_MAX} 字，必填）
        </label>
        <textarea
          id="entry-reason"
          className="mb-2 min-h-[88px] w-full rounded-lg border border-border/70 bg-base px-3 py-2 text-sm text-foreground focus:border-cyan/50 focus:outline-none"
          value={reason}
          onChange={(e) => setReason(e.target.value)}
          maxLength={REASON_MAX}
          placeholder="例：Momentum强势 + 多头排列 + 主力近3日净流入"
        />
        <p className="mb-4 text-xs text-secondary-text">
          {trimmed.length}/{REASON_MAX} 字
          {trimmed.length > 0 && trimmed.length < REASON_MIN ? ' · 字数不足' : ''}
        </p>
        <div className="flex justify-end gap-3">
          <button
            type="button"
            onClick={onCancel}
            disabled={isSubmitting}
            className="rounded-lg border border-border/70 px-4 py-2 text-sm text-secondary-text hover:bg-hover"
          >
            取消
          </button>
          <button
            type="button"
            disabled={!valid || isSubmitting}
            onClick={() => onConfirm(trimmed)}
            className="rounded-lg bg-cyan/80 px-4 py-2 text-sm font-medium text-foreground hover:bg-cyan disabled:opacity-50"
          >
            {isSubmitting ? '提交中…' : '确认加入'}
          </button>
        </div>
      </div>
    </div>
  );

  return createPortal(dialog, document.body);
};
