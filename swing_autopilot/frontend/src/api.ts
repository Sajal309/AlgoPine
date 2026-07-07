import type { Candidate, ConnectorHealth, Position, WatchlistSyncResponse } from "./types";

const API_BASE = import.meta.env.VITE_API_BASE ?? "http://127.0.0.1:8010";

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_BASE}${path}`, {
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers ?? {}),
    },
    ...init,
  });
  if (!response.ok) {
    const detail = await response.text();
    throw new Error(detail || `Request failed: ${response.status}`);
  }
  return response.json() as Promise<T>;
}

export const api = {
  listCandidates: () => request<Candidate[]>("/api/candidates"),
  approveCandidate: (candidateId: number, notes: string) =>
    request<Candidate>(`/api/candidates/${candidateId}/approve`, {
      method: "POST",
      body: JSON.stringify({
        fundamentals_ok: true,
        peer_pe_ok: true,
        story_ok: true,
        manual_approval: true,
        notes,
      }),
    }),
  listPositions: () => request<Position[]>("/api/positions"),
  health: () => request<ConnectorHealth>("/api/connectors/health"),
  syncWatchlists: () => request<WatchlistSyncResponse>("/api/watchlists/sync", { method: "POST" }),
  setKillSwitch: (enabled: boolean) =>
    request<{ enabled: boolean }>("/api/kill-switch", {
      method: "POST",
      body: JSON.stringify({ enabled }),
    }),
};

