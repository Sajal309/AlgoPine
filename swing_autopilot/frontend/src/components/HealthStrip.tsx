import type { ConnectorHealth } from "../types";

interface HealthStripProps {
  health: ConnectorHealth | null;
  onToggleKillSwitch: (enabled: boolean) => Promise<void>;
}

export function HealthStrip({ health, onToggleKillSwitch }: HealthStripProps) {
  if (!health) {
    return <section className="panel">Loading connector health...</section>;
  }

  return (
    <section className="panel health-strip">
      <div className="panel-header">
        <div>
          <p className="eyebrow">Connector health</p>
          <h2>Execution perimeter</h2>
        </div>
        <button
          className={health.kill_switch_enabled ? "danger" : "secondary"}
          onClick={() => onToggleKillSwitch(!health.kill_switch_enabled)}
        >
          {health.kill_switch_enabled ? "Disable kill switch" : "Enable kill switch"}
        </button>
      </div>
      <div className="chip-row">
        <span className={`pill ${health.paper_trading ? "paper" : "live"}`}>
          {health.paper_trading ? "Paper mode" : "Live mode"}
        </span>
        <span className={`pill ${health.kill_switch_enabled ? "danger" : "ok"}`}>
          {health.kill_switch_enabled ? "Kill switch ON" : "Kill switch OFF"}
        </span>
      </div>
      <div className="health-grid">
        {health.connectors.map((connector) => (
          <article key={connector.name} className={`health-card ${connector.healthy ? "healthy" : "unhealthy"}`}>
            <div className="status-dot" />
            <div>
              <h3>{connector.name}</h3>
              <p>{connector.detail}</p>
            </div>
          </article>
        ))}
      </div>
    </section>
  );
}

