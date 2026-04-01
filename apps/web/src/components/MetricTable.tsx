type MetricGroup = Record<string, Record<string, number | string | null>>;

interface MetricTableProps {
  metrics: MetricGroup;
}

export function MetricTable({ metrics }: MetricTableProps) {
  return (
    <div className="metric-groups">
      {Object.entries(metrics).map(([section, rows]) => (
        <section key={section} className="metric-panel">
          <h4>{section.replaceAll("_", " ")}</h4>
          <table className="metric-table">
            <tbody>
              {Object.entries(rows).map(([label, value]) => (
                <tr key={label}>
                  <th>{label.replaceAll("_", " ")}</th>
                  <td>{value === null ? "n/a" : String(value)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      ))}
    </div>
  );
}
