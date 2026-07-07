type MetricGroup = Record<string, Record<string, number | string | null>>;

interface MetricTableProps {
  metrics: MetricGroup;
}

const numberFormatter = new Intl.NumberFormat("en-IN", { maximumFractionDigits: 2 });

function formatMetricValue(value: number | string | null): string {
  if (value === null) {
    return "n/a";
  }
  return typeof value === "number" ? numberFormatter.format(value) : String(value);
}

export function MetricTable({ metrics }: MetricTableProps) {
  return (
    <div className="metric-groups">
      {Object.entries(metrics).map(([section, rows]) => (
        <section key={section} className="metric-section-card">
          <h4>{section.replaceAll("_", " ")}</h4>
          <table className="metric-table">
            <tbody>
              {Object.entries(rows).map(([label, value]) => (
                <tr key={label}>
                  <th>{label.replaceAll("_", " ")}</th>
                  <td>{formatMetricValue(value)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      ))}
    </div>
  );
}
