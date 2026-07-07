import type { Position } from "../types";

interface PositionTableProps {
  positions: Position[];
}

export function PositionTable({ positions }: PositionTableProps) {
  return (
    <section className="panel">
      <div className="panel-header">
        <div>
          <p className="eyebrow">Live book</p>
          <h2>Tracked positions</h2>
        </div>
      </div>
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Symbol</th>
              <th>Track</th>
              <th>Status</th>
              <th>Entry</th>
              <th>Stop</th>
              <th>Trail</th>
              <th>Last action</th>
            </tr>
          </thead>
          <tbody>
            {positions.map((position) => (
              <tr key={position.id}>
                <td>{position.symbol}</td>
                <td>{position.track}</td>
                <td>{position.status}</td>
                <td>{position.entry_price ?? "n/a"}</td>
                <td>{position.stop_price ?? "n/a"}</td>
                <td>{position.trail_state ?? "n/a"}</td>
                <td>{position.last_action}</td>
              </tr>
            ))}
            {positions.length === 0 ? (
              <tr>
                <td colSpan={7} className="empty-state">
                  No positions tracked yet.
                </td>
              </tr>
            ) : null}
          </tbody>
        </table>
      </div>
    </section>
  );
}

