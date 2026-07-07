export type Track = "leaders_52wh" | "recent_ipo";
export type CandidateStatus =
  | "detected"
  | "enriched"
  | "review_ready"
  | "approved"
  | "rejected"
  | "watchlisted"
  | "entry_triggered"
  | "open"
  | "trail_alerted"
  | "exited";

export interface Candidate {
  id: number;
  setup_id: string;
  symbol: string;
  company_name: string | null;
  track: Track;
  status: CandidateStatus;
  source_scan: string | null;
  sector: string | null;
  score: number;
  fundamentals_ok: boolean;
  peer_pe_ok: boolean;
  story_ok: boolean;
  manual_approval: boolean;
  watchlist_name: string | null;
  ipo_listing_date: string | null;
  ipo_age_months: number | null;
  is_mainboard_ipo: boolean | null;
  breakout_level: number | null;
  stop_level: number | null;
  relative_strength: number | null;
  sector_strength: number | null;
  high_52w_ratio: number | null;
  notes: string | null;
  approved_at: string | null;
  watchlist_synced_at: string | null;
}

export interface Position {
  id: number;
  candidate_id: number | null;
  setup_id: string;
  symbol: string;
  track: Track;
  status: "open" | "closed";
  quantity: number | null;
  entry_price: number | null;
  stop_price: number | null;
  trail_state: string | null;
  last_action: string;
  opened_at: string;
  updated_at: string;
  closed_at: string | null;
}

export interface ConnectorHealth {
  connectors: Array<{
    name: string;
    healthy: boolean;
    detail: string;
  }>;
  paper_trading: boolean;
  kill_switch_enabled: boolean;
}

export interface WatchlistSyncResponse {
  watchlists: Record<string, string[]>;
  fallback_symbol_alerts: boolean;
  exported_at: string;
}

