import React from 'react';
import { cn } from '../../utils/cn';
import type { QuickCommandItem } from '../../types/shortTermAgent';

interface QuickCommandCardsProps {
  commands: readonly QuickCommandItem[];
  onSelect: (message: string) => void;
  disabled?: boolean;
  className?: string;
}

export const QuickCommandCards: React.FC<QuickCommandCardsProps> = ({
  commands,
  onSelect,
  disabled,
  className,
}) => (
  <div className={cn('flex flex-wrap gap-2', className)}>
    {commands.map((cmd) => (
      <button
        key={cmd.id}
        type="button"
        disabled={disabled}
        onClick={() => onSelect(cmd.message)}
        className={cn(
          'rounded-lg border border-white/10 bg-card/70 px-3 py-2 text-left text-xs text-secondary-text',
          'transition-colors hover:border-cyan/40 hover:bg-cyan/5 hover:text-foreground',
          'disabled:pointer-events-none disabled:opacity-50',
          'min-w-[calc(50%-0.25rem)] flex-1 sm:min-w-0 sm:flex-none sm:max-w-[calc(33.33%-0.35rem)]',
        )}
      >
        <span className="font-medium text-foreground/90">{cmd.label}</span>
      </button>
    ))}
  </div>
);
