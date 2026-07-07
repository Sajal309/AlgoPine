import { useEffect, useState, startTransition } from "react";

import { api } from "./api";
import { CandidateTable } from "./components/CandidateTable";
import { HealthStrip } from "./components/HealthStrip";
import { PositionTable } from "./components/PositionTable";
import type { Candidate, ConnectorHealth, Position, WatchlistSyncResponse } from "./types";

export default function App() {
  const [candidates, setCandidates] = useState<Candidate[]>([]);
  const [positions, setPositions] = useState<Position[]>([]);
  const [health, setHealth] = useState<ConnectorHealth | null>(null);
  const [watchlists, setWatchlists] = useState<WatchlistSyncResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function refresh() {
    try {
      setError(null);
      const [candidateData, positionData, healthData] = await Promise.all([
        api.listCandidates(),
        api.listPositions(),
        api.health(),
      ]);
      startTransition(() => {
        setCandidates(candidateData);
        setPositions(positionData);
        setHealth(healthData);
      });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unknown error");
    }
  }

  useEffect(() => {
    void refresh();
  }, []);

  async function handleApprove(candidateId: number, notes: string) {
    setBusy(true);
    try {
      await api.approveCandidate(candidateId, notes);
      await refresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Approval failed");
    } finally {
      setBusy(false);
    }
  }

  async function handleSync() {
    setBusy(true);
    try {
      const response = await api.syncWatchlists();
      setWatchlists(response);
      await refresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Watchlist sync failed");
    } finally {
      setBusy(false);
    }
  }

  async function handleToggleKillSwitch(enabled: boolean) {
    setBusy(true);
    try {
      await api.setKillSwitch(enabled);
      await refresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Kill switch update failed");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="shell">
      <header className="hero">
        <div>
          <p className="eyebrow">Swing Autopilot</p>
          <h1>Platform-first swing orchestration for approved watchlists</h1>
          <p className="hero-copy">
            ChartInk discovers, Screener and Chittorgarh enrich, TradingView signals, and Dhan executes only after approval.
          </p>
        </div>
        <div className="hero-actions">
          <button className="secondary" onClick={() => void refresh()} disabled={busy}>
            Refresh
          </button>
          <button onClick={() => void handleSync()} disabled={busy}>
            Sync TradingView watchlists
          </button>
        </div>
      </header>

      {error ? <div className="alert error">{error}</div> : null}
      {watchlists ? (
        <div className="alert">
          Exported at {watchlists.exported_at}. Leaders: {watchlists.watchlists.SWING_LEADERS_LIVE?.length ?? 0}, IPOs:{" "}
          {watchlists.watchlists.SWING_IPO_LIVE?.length ?? 0}.
        </div>
      ) : null}

      <HealthStrip health={health} onToggleKillSwitch={handleToggleKillSwitch} />

      <main className="grid">
        <CandidateTable candidates={candidates} onApprove={handleApprove} />
        <PositionTable positions={positions} />
      </main>
    </div>
  );
}

