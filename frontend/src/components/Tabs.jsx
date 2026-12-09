/** Simple segmented tabs that filter a list (buttons with aria-pressed). */
export default function Tabs({ options, value, onChange, label }) {
  return (
    <div className="tabs" role="group" aria-label={label}>
      {options.map((o) => (
        <button key={String(o.value)} type="button" className={`tab ${value === o.value ? 'is-active' : ''}`} aria-pressed={value === o.value} onClick={() => onChange(o.value)}>
          {o.label}
          {o.count !== undefined && o.count !== null && <span className="tab-count">{o.count}</span>}
        </button>
      ))}
    </div>
  );
}
