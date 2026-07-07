import { useMemo, useState } from "react";

import type { Candidate } from "../types";

interface CandidateTableProps {
  candidates: Candidate[];
  onApprove: (candidateId: number, notes: string) => Promise<void>;
}

export function CandidateTable({ candidates, onApprove }: CandidateTableProps) {
  const [noteById, setNoteById] = useState<Record<number, string>>({});

  const grouped = useMemo(() => {
    return {
      leaders_52wh: candidates.filter((candidate) => candidate.track === "leaders_52wh"),
      recent_ipo: candidates.filter((candidate) => candidate.track === "recent_ipo"),
    };
  }, [candidates]);

  return (
    <section className="panel">
      <div className="panel-header">
        <div>
          <p className="eyebrow">Review queue</p>
          <h2>Candidate approvals</h2>
        </div>
      </div>
      {(["leaders_52wh", "recent_ipo"] as const).map((track) => (
        <div className="track-block" key={track}>
          <div className="track-heading">
            <h3>{track === "leaders_52wh" ? "52-week leaders" : "Recent IPOs"}</h3>
            <span>{grouped[track].length} setups</span>
          </div>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Symbol</th>
                  <th>Status</th>
                  <th>Score</th>
                  <th>Sector</th>
                  <th>Breakout</th>
                  <th>Approval gate</th>
                  <th>Action</th>
                </tr>
              </thead>
              <tbody>
                {grouped[track].map((candidate) => {
                  const gateOk =
                    candidate.fundamentals_ok &&
                    candidate.peer_pe_ok &&
                    candidate.story_ok &&
                    candidate.manual_approval;
                  return (
                    <tr key={candidate.id}>
                      <td>
                        <strong>{candidate.symbol}</strong>
                        <div className="muted">{candidate.source_scan ?? candidate.setup_id}</div>
                      </td>
                      <td>
                        <span className={`status-tag status-${candidate.status}`}>{candidate.status}</span>
                      </td>
                      <td>{candidate.score.toFixed(2)}</td>
                      <td>{candidate.sector ?? "Unknown"}</td>
                      <td>{candidate.breakout_level ?? "n/a"}</td>
                      <td>{gateOk ? "Ready" : "Needs review"}</td>
                      <td className="action-cell">
                        <input
                          type="text"
                          value={noteById[candidate.id] ?? ""}
                          placeholder="Notes"
                          onChange={(event) => setNoteById((current) => ({ ...current, [candidate.id]: event.target.value }))}
                        />
                        <button onClick={() => onApprove(candidate.id, noteById[candidate.id] ?? "")}>Approve</button>
                      </td>
                    </tr>
                  );
                })}
                {grouped[track].length === 0 ? (
                  <tr>
                    <td colSpan={7} className="empty-state">
                      No candidates yet.
                    </td>
                  </tr>
                ) : null}
              </tbody>
            </table>
          </div>
        </div>
      ))}
    </section>
  );
}

