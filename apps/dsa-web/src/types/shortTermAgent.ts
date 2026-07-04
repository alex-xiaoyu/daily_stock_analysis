export interface ShortTermMarketEmotion {
  bar_date?: string;
  phase?: string;
  participation_mode?: string;
  limit_up?: number;
  limit_down?: number;
  up_ratio?: number;
  tomorrow_hint?: string;
}

export interface ShortTermActiveStrategy {
  as_of?: string;
  bar_date?: string;
  phase?: string;
  phase_label?: string;
  participation_mode?: string;
  params?: {
    max_recommendations?: number;
    max_relay_in_pool?: number;
    prefer_low_absorb_ratio?: number;
    max_total_position_pct?: number;
    max_single_position_pct?: number;
    score_penalties?: Record<string, number>;
  };
  adjustments?: Array<{
    rule_id?: string;
    reason?: string;
    lesson_date?: string;
    lesson_id?: string;
  }>;
  explanation?: {
    emotion_phase?: string;
    adjustment_items?: Array<{
      rule_id?: string;
      reason?: string;
      lesson_date?: string;
    }>;
  };
}

export interface ShortTermMemorySnapshot {
  as_of?: string;
  snapshot_refreshed_at?: string;
  force_refresh?: boolean;
  effective_trading_date?: string;
  market_bar_date?: string;
  requested_market_bar_date?: string;
  market_cache_stale?: boolean;
  assistant_mode?: string;
  summary_line?: string;
  latest_review?: {
    report_file?: string;
    bar_date?: string;
    generated?: string;
  };
  market_emotion?: ShortTermMarketEmotion;
  active_strategy?: ShortTermActiveStrategy | null;
  active_strategy_summary?: string;
  strategy_knowledge_summary?: string;
}

export interface ShortTermMemoryResponse {
  snapshot: ShortTermMemorySnapshot;
  welcome_markdown: string;
}

export interface QuickCommandItem {
  id: string;
  label: string;
  message: string;
}
