import type { ReactNode } from "react";

type RobustnessReport = Record<string, Record<string, unknown>>;

interface RobustnessPanelProps {
  report: RobustnessReport;
  tradeLedger: Array<Record<string, unknown>>;
}

type NumberLike = number | null | undefined;

const numberFormatter = new Intl.NumberFormat("en-IN", { maximumFractionDigits: 2 });

function formatNumber(value: NumberLike): string {
  if (value === null || value === undefined || Number.isNaN(value)) {
    return "n/a";
  }
  return numberFormatter.format(value);
}

function formatSigned(value: NumberLike): string {
  if (value === null || value === undefined || Number.isNaN(value)) {
    return "n/a";
  }
  return `${value > 0 ? "+" : ""}${numberFormatter.format(value)}`;
}

function asNumber(value: unknown): number | null {
  return typeof value === "number" ? value : null;
}

function asRecord(value: unknown): Record<string, unknown> | null {
  return value && typeof value === "object" && !Array.isArray(value) ? value as Record<string, unknown> : null;
}

function asArray(value: unknown): Array<Record<string, unknown>> {
  return Array.isArray(value) ? value.filter((item): item is Record<string, unknown> => Boolean(asRecord(item))) : [];
}

function joinParams(value: unknown): string {
  const record = asRecord(value);
  if (!record) {
    return "n/a";
  }
  return Object.entries(record).map(([key, item]) => `${key}=${String(item)}`).join(", ");
}

function statusOf(section: Record<string, unknown> | undefined): string {
  return String(section?.status ?? "missing");
}

function statusBody(section: Record<string, unknown> | undefined): string {
  if (!section) {
    return "Run a backtest with robustness checks enabled.";
  }
  if (statusOf(section) === "ok") {
    return "";
  }
  return String(section.reason ?? "This analysis was skipped for the current run.");
}

function MetricCard({ label, value, tone = "neutral" }: { label: string; value: string; tone?: "neutral" | "profit" | "loss" }) {
  return (
    <div className={`robustness-metric-card ${tone}`}>
      <span>{label}</span>
      <strong>{value}</strong>
    </div>
  );
}

function BarChart({
  title,
  items,
}: {
  title: string;
  items: Array<{ label: string; value: number; accent?: "profit" | "loss" | "neutral" }>;
}) {
  if (items.length === 0) {
    return null;
  }
  const width = 420;
  const height = 160;
  const padding = 18;
  const chartHeight = height - padding * 2;
  const centerY = height / 2;
  const maxMagnitude = Math.max(...items.map((item) => Math.abs(item.value)), 1);
  const barWidth = Math.max((width - padding * 2) / items.length - 10, 14);
  const gap = ((width - padding * 2) - barWidth * items.length) / Math.max(items.length - 1, 1);
  return (
    <div className="robustness-chart-card">
      <div className="robustness-chart-head">
        <h4>{title}</h4>
      </div>
      <svg viewBox={`0 0 ${width} ${height}`} className="robustness-svg-chart" role="img" aria-label={title}>
        <line x1={padding} y1={centerY} x2={width - padding} y2={centerY} className="svg-axis-line" />
        {items.map((item, index) => {
          const normalized = Math.abs(item.value) / maxMagnitude;
          const barHeight = Math.max(normalized * (chartHeight / 2), 3);
          const x = padding + index * (barWidth + gap);
          const y = item.value >= 0 ? centerY - barHeight : centerY;
          const fill = item.accent === "profit" ? "var(--green)" : item.accent === "loss" ? "var(--red)" : "var(--accent)";
          return (
            <g key={`${item.label}-${index}`}>
              <rect x={x} y={y} width={barWidth} height={barHeight} rx={4} fill={fill} opacity="0.85" />
              <text x={x + barWidth / 2} y={height - 8} textAnchor="middle" className="svg-label">
                {item.label}
              </text>
            </g>
          );
        })}
      </svg>
    </div>
  );
}

function HeatmapChart({ title, samples }: { title: string; samples: Array<Record<string, unknown>> }) {
  const parsed = samples.map((sample) => {
    const params = asRecord(sample.params);
    if (!params) {
      return null;
    }
    const entries = Object.entries(params);
    if (entries.length < 2) {
      return null;
    }
    return {
      xLabel: `${entries[1][0]}=${String(entries[1][1])}`,
      yLabel: `${entries[0][0]}=${String(entries[0][1])}`,
      value: asNumber(sample.total_pnl_amount) ?? 0,
    };
  }).filter((item): item is { xLabel: string; yLabel: string; value: number } => item !== null);
  if (parsed.length === 0) {
    return null;
  }
  const xLabels = [...new Set(parsed.map((item) => item.xLabel))];
  const yLabels = [...new Set(parsed.map((item) => item.yLabel))];
  const width = 420;
  const height = 230;
  const leftPad = 76;
  const topPad = 20;
  const bottomPad = 32;
  const cellWidth = (width - leftPad - 12) / Math.max(xLabels.length, 1);
  const cellHeight = (height - topPad - bottomPad) / Math.max(yLabels.length, 1);
  const maxMagnitude = Math.max(...parsed.map((item) => Math.abs(item.value)), 1);
  return (
    <div className="robustness-chart-card">
      <div className="robustness-chart-head">
        <h4>{title}</h4>
      </div>
      <svg viewBox={`0 0 ${width} ${height}`} className="robustness-svg-chart" role="img" aria-label={title}>
        {xLabels.map((label, index) => (
          <text
            key={label}
            x={leftPad + index * cellWidth + cellWidth / 2}
            y={height - 10}
            textAnchor="middle"
            className="svg-label"
          >
            {label.replace("slow=", "S=").replace("fast=", "F=")}
          </text>
        ))}
        {yLabels.map((label, index) => (
          <text
            key={label}
            x={leftPad - 8}
            y={topPad + index * cellHeight + cellHeight / 2 + 4}
            textAnchor="end"
            className="svg-label"
          >
            {label.replace("slow=", "S=").replace("fast=", "F=")}
          </text>
        ))}
        {parsed.map((cell) => {
          const xIndex = xLabels.indexOf(cell.xLabel);
          const yIndex = yLabels.indexOf(cell.yLabel);
          const intensity = Math.abs(cell.value) / maxMagnitude;
          const fill = cell.value >= 0
            ? `rgba(34, 171, 148, ${0.18 + intensity * 0.78})`
            : `rgba(242, 54, 69, ${0.18 + intensity * 0.78})`;
          return (
            <g key={`${cell.xLabel}-${cell.yLabel}`}>
              <rect
                x={leftPad + xIndex * cellWidth}
                y={topPad + yIndex * cellHeight}
                width={cellWidth - 4}
                height={cellHeight - 4}
                rx={6}
                fill={fill}
                stroke="rgba(55, 60, 73, 0.7)"
              />
              <text
                x={leftPad + xIndex * cellWidth + (cellWidth - 4) / 2}
                y={topPad + yIndex * cellHeight + cellHeight / 2}
                textAnchor="middle"
                dominantBaseline="middle"
                className="svg-value-label"
              >
                {Math.round(cell.value)}
              </text>
            </g>
          );
        })}
      </svg>
    </div>
  );
}

function HistogramChart({ title, values }: { title: string; values: number[] }) {
  if (values.length < 2) {
    return null;
  }
  const width = 420;
  const height = 190;
  const padding = 18;
  const bins = Math.min(Math.max(Math.round(Math.sqrt(values.length)), 5), 10);
  const min = Math.min(...values);
  const max = Math.max(...values);
  const span = Math.max(max - min, 1);
  const counts = Array.from({ length: bins }, () => 0);
  values.forEach((value) => {
    const index = Math.min(Math.floor(((value - min) / span) * bins), bins - 1);
    counts[index] += 1;
  });
  const maxCount = Math.max(...counts, 1);
  const barWidth = (width - padding * 2) / bins - 6;
  return (
    <div className="robustness-chart-card">
      <div className="robustness-chart-head">
        <h4>{title}</h4>
      </div>
      <svg viewBox={`0 0 ${width} ${height}`} className="robustness-svg-chart" role="img" aria-label={title}>
        <line x1={padding} y1={height - padding} x2={width - padding} y2={height - padding} className="svg-axis-line" />
        {counts.map((count, index) => {
          const x = padding + index * (barWidth + 6);
          const barHeight = (count / maxCount) * (height - padding * 2);
          const bucketStart = min + (span / bins) * index;
          return (
            <g key={`${bucketStart}-${index}`}>
              <rect x={x} y={height - padding - barHeight} width={barWidth} height={barHeight} rx={4} fill="rgba(41, 98, 255, 0.82)" />
              <text x={x + barWidth / 2} y={height - 6} textAnchor="middle" className="svg-label">
                {bucketStart.toFixed(1)}
              </text>
            </g>
          );
        })}
      </svg>
    </div>
  );
}

function BucketHistogramChart({
  title,
  bins,
}: {
  title: string;
  bins: Array<Record<string, unknown>>;
}) {
  if (bins.length === 0) {
    return null;
  }
  const width = 420;
  const height = 190;
  const padding = 18;
  const counts = bins.map((bin) => asNumber(bin.count) ?? 0);
  const maxCount = Math.max(...counts, 1);
  const barWidth = (width - padding * 2) / bins.length - 4;
  return (
    <div className="robustness-chart-card">
      <div className="robustness-chart-head">
        <h4>{title}</h4>
      </div>
      <svg viewBox={`0 0 ${width} ${height}`} className="robustness-svg-chart" role="img" aria-label={title}>
        <line x1={padding} y1={height - padding} x2={width - padding} y2={height - padding} className="svg-axis-line" />
        {bins.map((bin, index) => {
          const count = counts[index];
          const x = padding + index * (barWidth + 4);
          const barHeight = (count / maxCount) * (height - padding * 2);
          return (
            <g key={`${String(bin.start)}-${String(bin.end)}-${index}`}>
              <rect x={x} y={height - padding - barHeight} width={barWidth} height={barHeight} rx={3} fill="rgba(41, 98, 255, 0.82)" />
              {index % 2 === 0 ? (
                <text x={x + barWidth / 2} y={height - 6} textAnchor="middle" className="svg-label">
                  {Math.round(asNumber(bin.start) ?? 0)}
                </text>
              ) : null}
            </g>
          );
        })}
      </svg>
    </div>
  );
}

function PercentilePathChart({
  title,
  points,
}: {
  title: string;
  points: Array<Record<string, unknown>>;
}) {
  if (points.length < 2) {
    return null;
  }
  const width = 420;
  const height = 190;
  const padding = 20;
  const values = points.flatMap((point) => [asNumber(point.p10), asNumber(point.p50), asNumber(point.p90)]).filter((value): value is number => value !== null);
  const min = Math.min(...values);
  const max = Math.max(...values);
  const span = Math.max(max - min, 1);
  const xFor = (index: number) => padding + (index / Math.max(points.length - 1, 1)) * (width - padding * 2);
  const yFor = (value: number) => height - padding - ((value - min) / span) * (height - padding * 2);
  const bandPath = [
    ...points.map((point, index) => `${index === 0 ? "M" : "L"} ${xFor(index)} ${yFor(asNumber(point.p90) ?? 0)}`),
    ...points.slice().reverse().map((point, reverseIndex) => {
      const index = points.length - 1 - reverseIndex;
      return `L ${xFor(index)} ${yFor(asNumber(point.p10) ?? 0)}`;
    }),
    "Z",
  ].join(" ");
  const medianPath = points.map((point, index) => `${index === 0 ? "M" : "L"} ${xFor(index)} ${yFor(asNumber(point.p50) ?? 0)}`).join(" ");
  return (
    <div className="robustness-chart-card">
      <div className="robustness-chart-head">
        <h4>{title}</h4>
      </div>
      <svg viewBox={`0 0 ${width} ${height}`} className="robustness-svg-chart" role="img" aria-label={title}>
        <line x1={padding} y1={height - padding} x2={width - padding} y2={height - padding} className="svg-axis-line" />
        <path d={bandPath} fill="rgba(41, 98, 255, 0.18)" stroke="none" />
        <path d={medianPath} fill="none" stroke="#f5c542" strokeWidth="2" />
        <text x={padding} y={18} className="svg-label">{Math.round(max)}</text>
        <text x={padding} y={height - 28} className="svg-label">{Math.round(min)}</text>
        <text x={width - padding} y={height - 6} textAnchor="end" className="svg-label">Trade Step</text>
      </svg>
    </div>
  );
}

function PercentileBand({
  title,
  p5,
  p50,
  p95,
  accent = "var(--accent)",
}: {
  title: string;
  p5: NumberLike;
  p50: NumberLike;
  p95: NumberLike;
  accent?: string;
}) {
  const values = [p5, p50, p95].filter((item): item is number => typeof item === "number");
  if (values.length < 3) {
    return null;
  }
  const min = Math.min(...values);
  const max = Math.max(...values);
  const span = Math.max(max - min, 1);
  const p5Pos = ((values[0] - min) / span) * 100;
  const p50Pos = ((values[1] - min) / span) * 100;
  const p95Pos = ((values[2] - min) / span) * 100;
  return (
    <div className="robustness-band-card">
      <div className="robustness-chart-head">
        <h4>{title}</h4>
      </div>
      <div className="percentile-band">
        <div className="percentile-track" />
        <div className="percentile-range" style={{ left: `${p5Pos}%`, width: `${Math.max(p95Pos - p5Pos, 4)}%`, background: accent }} />
        <div className="percentile-marker" style={{ left: `${p5Pos}%` }} />
        <div className="percentile-marker median" style={{ left: `${p50Pos}%` }} />
        <div className="percentile-marker" style={{ left: `${p95Pos}%` }} />
      </div>
      <div className="percentile-labels">
        <span>P5 {formatSigned(values[0])}</span>
        <span>P50 {formatSigned(values[1])}</span>
        <span>P95 {formatSigned(values[2])}</span>
      </div>
    </div>
  );
}

function RobustnessSection({
  title,
  section,
  children,
}: {
  title: string;
  section?: Record<string, unknown>;
  children: ReactNode;
}) {
  const status = statusOf(section);
  const body = statusBody(section);
  return (
    <section className="robustness-section">
      <div className="panel-section-head">
        <h3>{title}</h3>
        <span>{status === "ok" ? "Ready" : status}</span>
      </div>
      {status === "ok" ? children : <div className="empty-copy">{body}</div>}
    </section>
  );
}

function SensitivitySection({ section }: { section?: Record<string, unknown> }) {
  const best = asRecord(section?.best);
  const worst = asRecord(section?.worst);
  const allSamples = asArray(section?.samples);
  const samples = allSamples.slice(0, 8);
  return (
    <RobustnessSection title="Parameter Sensitivity" section={section}>
      <div className="robustness-metric-grid">
        <MetricCard label="Positive Samples" value={`${formatNumber(asNumber(section?.positive_samples))}/${formatNumber(asNumber(section?.sample_count))}`} />
        <MetricCard label="Positive Ratio" value={`${formatNumber(asNumber(section?.positive_ratio) ? asNumber(section?.positive_ratio)! * 100 : 0)}%`} />
        <MetricCard label="Best P&L" value={formatSigned(asNumber(best?.total_pnl_amount))} tone={asNumber(best?.total_pnl_amount) && asNumber(best?.total_pnl_amount)! >= 0 ? "profit" : "loss"} />
        <MetricCard label="Worst P&L" value={formatSigned(asNumber(worst?.total_pnl_amount))} tone="loss" />
      </div>
      <BarChart
        title="Top Sensitivity Samples"
        items={samples.map((sample) => ({
          label: joinParams(sample.params).replaceAll("fast=", "F").replaceAll("slow=", " S").replaceAll(", ", "/"),
          value: asNumber(sample.total_pnl_amount) ?? 0,
          accent: (asNumber(sample.total_pnl_amount) ?? 0) >= 0 ? "profit" : "loss",
        }))}
      />
      <HeatmapChart title="Sensitivity Heatmap" samples={allSamples} />
      <div className="robustness-table-wrap">
        <table className="robustness-table">
          <thead>
            <tr>
              <th>Params</th>
              <th>Total P&amp;L</th>
              <th>PF</th>
              <th>Trades</th>
            </tr>
          </thead>
          <tbody>
            {samples.map((sample, index) => (
              <tr key={`${joinParams(sample.params)}-${index}`}>
                <td>{joinParams(sample.params)}</td>
                <td className={(asNumber(sample.total_pnl_amount) ?? 0) >= 0 ? "profit" : "loss"}>{formatSigned(asNumber(sample.total_pnl_amount))}</td>
                <td>{formatNumber(asNumber(sample.profit_factor))}</td>
                <td>{formatNumber(asNumber(sample.total_trades))}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </RobustnessSection>
  );
}

function WalkForwardSection({ section }: { section?: Record<string, unknown> }) {
  const folds = asArray(section?.folds);
  const aggregate = asRecord(section?.aggregate);
  return (
    <RobustnessSection title="Walk-Forward" section={section}>
      <div className="robustness-metric-grid">
        <MetricCard label="Folds" value={formatNumber(asNumber(aggregate?.fold_count))} />
        <MetricCard label="Positive Folds" value={formatNumber(asNumber(aggregate?.positive_folds))} />
        <MetricCard label="Total Test P&L" value={formatSigned(asNumber(aggregate?.total_test_pnl_amount))} tone={(asNumber(aggregate?.total_test_pnl_amount) ?? 0) >= 0 ? "profit" : "loss"} />
        <MetricCard label="Average Test P&L" value={formatSigned(asNumber(aggregate?.average_test_pnl_amount))} tone={(asNumber(aggregate?.average_test_pnl_amount) ?? 0) >= 0 ? "profit" : "loss"} />
      </div>
      <BarChart
        title="Fold Test Results"
        items={folds.map((fold, index) => ({
          label: `F${index + 1}`,
          value: asNumber(fold.test_total_pnl_amount) ?? 0,
          accent: (asNumber(fold.test_total_pnl_amount) ?? 0) >= 0 ? "profit" : "loss",
        }))}
      />
      <div className="robustness-table-wrap">
        <table className="robustness-table">
          <thead>
            <tr>
              <th>Fold</th>
              <th>Selected Params</th>
              <th>Test P&amp;L</th>
              <th>PF</th>
              <th>Trades</th>
            </tr>
          </thead>
          <tbody>
            {folds.map((fold) => (
              <tr key={String(fold.fold)}>
                <td>{String(fold.fold)}</td>
                <td>{joinParams(fold.selected_params)}</td>
                <td className={(asNumber(fold.test_total_pnl_amount) ?? 0) >= 0 ? "profit" : "loss"}>{formatSigned(asNumber(fold.test_total_pnl_amount))}</td>
                <td>{formatNumber(asNumber(fold.test_profit_factor))}</td>
                <td>{formatNumber(asNumber(fold.test_total_trades))}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </RobustnessSection>
  );
}

function MonteCarloSection({ section }: { section?: Record<string, unknown> }) {
  const ending = asRecord(section?.ending_pnl_percentiles);
  const drawdown = asRecord(section?.max_drawdown_percentiles);
  const endingHistogram = asArray(section?.ending_pnl_histogram);
  const pathPercentiles = asArray(section?.path_percentiles);
  return (
    <RobustnessSection title="Monte Carlo" section={section}>
      <div className="robustness-metric-grid">
        <MetricCard label="Iterations" value={formatNumber(asNumber(section?.iterations))} />
        <MetricCard label="Probability Of Profit" value={`${formatNumber(asNumber(section?.probability_of_profit) ? asNumber(section?.probability_of_profit)! * 100 : 0)}%`} tone="profit" />
        <MetricCard label="Probability Of Loss" value={`${formatNumber(asNumber(section?.probability_of_loss) ? asNumber(section?.probability_of_loss)! * 100 : 0)}%`} tone="loss" />
        <MetricCard label="Capital At Risk 95" value={formatNumber(asNumber(section?.capital_at_risk_95))} />
      </div>
      <div className="robustness-two-column">
        <PercentileBand
          title="Ending P&L Percentiles"
          p5={asNumber(ending?.p5)}
          p50={asNumber(ending?.p50)}
          p95={asNumber(ending?.p95)}
          accent="rgba(34, 171, 148, 0.75)"
        />
        <PercentileBand
          title="Max Drawdown Percentiles"
          p5={asNumber(drawdown?.p5)}
          p50={asNumber(drawdown?.p50)}
          p95={asNumber(drawdown?.p95)}
          accent="rgba(242, 54, 69, 0.75)"
        />
      </div>
      <div className="robustness-two-column">
        <PercentilePathChart title="Simulation Path Percentiles" points={pathPercentiles} />
        <BucketHistogramChart title="Ending P&L Histogram" bins={endingHistogram} />
      </div>
    </RobustnessSection>
  );
}

function DistributionSection({ section, tradeLedger }: { section?: Record<string, unknown>; tradeLedger: Array<Record<string, unknown>> }) {
  const percentiles = asRecord(section?.percentiles);
  const streaks = asRecord(section?.streaks);
  const pnlSummary = asRecord(section?.pnl_summary);
  const tradeReturns = tradeLedger.map((trade) => {
    const pnl = asNumber(trade.net_pnl_amount) ?? 0;
    const size = asNumber(trade.position_size) ?? 1;
    return (pnl / Math.max(size, 1)) * 100;
  });
  return (
    <RobustnessSection title="Return Distribution" section={section}>
      <div className="robustness-metric-grid">
        <MetricCard label="Mean Return %" value={formatSigned(asNumber(section?.mean_return_percent))} tone={(asNumber(section?.mean_return_percent) ?? 0) >= 0 ? "profit" : "loss"} />
        <MetricCard label="Median Return %" value={formatSigned(asNumber(section?.median_return_percent))} tone={(asNumber(section?.median_return_percent) ?? 0) >= 0 ? "profit" : "loss"} />
        <MetricCard label="Skewness" value={formatNumber(asNumber(section?.skewness))} />
        <MetricCard label="Excess Kurtosis" value={formatNumber(asNumber(section?.excess_kurtosis))} />
      </div>
      <PercentileBand
        title="Trade Return Percentiles"
        p5={asNumber(percentiles?.p5)}
        p50={asNumber(section?.median_return_percent)}
        p95={asNumber(percentiles?.p95)}
      />
      <HistogramChart title="Trade Return Histogram" values={tradeReturns} />
      <div className="robustness-metric-grid">
        <MetricCard label="Max Win Streak" value={formatNumber(asNumber(streaks?.max_consecutive_wins))} tone="profit" />
        <MetricCard label="Max Loss Streak" value={formatNumber(asNumber(streaks?.max_consecutive_losses))} tone="loss" />
        <MetricCard label="Largest Winner" value={formatSigned(asNumber(pnlSummary?.largest_winner))} tone="profit" />
        <MetricCard label="Largest Loser" value={formatSigned(asNumber(pnlSummary?.largest_loser))} tone="loss" />
      </div>
    </RobustnessSection>
  );
}

export function RobustnessPanel({ report, tradeLedger }: RobustnessPanelProps) {
  return (
    <div className="robustness-grid">
      <SensitivitySection section={asRecord(report.parameter_sensitivity) ?? undefined} />
      <WalkForwardSection section={asRecord(report.walk_forward) ?? undefined} />
      <MonteCarloSection section={asRecord(report.monte_carlo) ?? undefined} />
      <DistributionSection section={asRecord(report.return_distribution) ?? undefined} tradeLedger={tradeLedger} />
    </div>
  );
}
