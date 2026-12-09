/**
 * Accessibility: every chart has a short text summary and a table alternative.
 */
export default function ChartAlternative({ summary, columns, rows, label = 'Show the data as a table' }) {
  return (
    <div className="chart-alt">
      {summary && <p className="chart-summary">{summary}</p>}
      {columns && rows && rows.length > 0 && (
        <details>
          <summary>{label}</summary>
          <div className="table-wrap table-wrap-short">
            <table className="table">
              <thead>
                <tr>
                  {columns.map((c) => (
                    <th key={c.key} scope="col" className={c.numeric ? 'num' : ''}>
                      {c.label}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {rows.map((r, i) => (
                  <tr key={i}>
                    {columns.map((c) => (
                      <td key={c.key} className={c.numeric ? 'num' : ''}>
                        {c.render ? c.render(r) : r[c.key]}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </details>
      )}
    </div>
  );
}
