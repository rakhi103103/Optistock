import { useEffect, useRef } from 'react';
import Icon from './Icon.jsx';
import { LoadingState, ErrorState } from './States.jsx';
import * as api from '../api/endpoints.js';
import { useApi } from '../hooks/useApi.js';
import { useAppData } from '../context/AppDataContext.jsx';
import { FEATURE_LABELS } from '../utils/constants.js';
import { formatDateWithWeekday, formatNumber } from '../utils/format.js';

/**
 * Side panel with explanation_text and a horizontal bar chart of top_factors.
 * `target` = { store_nbr, family, date } or null when closed.
 */
export default function ExplainDrawer({ target, onClose }) {
  const open = !!target;
  const { storeLabel } = useAppData();
  const panelRef = useRef(null);
  const returnFocus = useRef(null);

  const result = useApi(() => api.getExplain({ store_nbr: target.store_nbr, family: target.family, date: target.date }), [target?.store_nbr, target?.family, target?.date], {
    enabled: open,
  });

  // Focus handling: move focus into the panel, trap Tab, close on Escape, restore focus on close.
  useEffect(() => {
    if (!open) return undefined;
    returnFocus.current = document.activeElement;
    panelRef.current?.focus();
    const onKey = (e) => {
      if (e.key === 'Escape') onClose();
      if (e.key === 'Tab' && panelRef.current) {
        const nodes = panelRef.current.querySelectorAll('button, [href], summary, [tabindex]:not([tabindex="-1"])');
        if (!nodes.length) return;
        const first = nodes[0];
        const last = nodes[nodes.length - 1];
        if (e.shiftKey && document.activeElement === first) {
          e.preventDefault();
          last.focus();
        } else if (!e.shiftKey && document.activeElement === last) {
          e.preventDefault();
          first.focus();
        }
      }
    };
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('keydown', onKey);
      if (returnFocus.current && returnFocus.current.focus) returnFocus.current.focus();
    };
  }, [open, onClose]);

  if (!open) return null;
  const data = result.data;
  const factors = Array.isArray(data?.top_factors) ? data.top_factors : [];
  const max = Math.max(0.0001, ...factors.map((f) => Math.abs(Number(f.importance) || 0)));

  return (
    <div className="drawer-backdrop" onClick={onClose}>
      <aside
        className="drawer"
        role="dialog"
        aria-modal="true"
        aria-labelledby="explain-title"
        tabIndex={-1}
        ref={panelRef}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="drawer-head">
          <div>
            <h2 id="explain-title">Why this forecast?</h2>
            <p className="muted small">
              {storeLabel(target.store_nbr)} · {target.family} · {formatDateWithWeekday(target.date)}
            </p>
          </div>
          <button type="button" className="icon-btn" onClick={onClose} aria-label="Close explanation">
            <Icon name="x" size={18} />
          </button>
        </div>

        <div className="drawer-body">
          {result.loading && <LoadingState slow={result.slow} label="Loading the explanation..." />}
          {!result.loading && result.error && <ErrorState error={result.error} onRetry={result.reload} />}
          {!result.loading && data && (
            <>
              <p>{data.explanation_text || 'No explanation text is available for this forecast.'}</p>
              <h3 className="section-title">What influenced it most</h3>
              {factors.length === 0 ? (
                <p className="muted">No factor details are available.</p>
              ) : (
                <ul className="factor-list">
                  {factors.map((f, i) => {
                    const label = f.label || FEATURE_LABELS[f.feature] || f.feature || 'Unknown factor';
                    const width = (Math.abs(Number(f.importance) || 0) / max) * 100;
                    const up = f.direction === 'up';
                    return (
                      <li key={`${f.feature}-${i}`} className="factor">
                        <div className="factor-top">
                          <span>{label}</span>
                          <span className={`factor-dir ${up ? 'dir-up' : 'dir-down'}`}>
                            <Icon name={up ? 'up' : 'down'} size={12} />
                            {up ? 'raises' : 'lowers'}
                          </span>
                        </div>
                        <div className="factor-track" aria-hidden="true">
                          <div className={`factor-bar ${up ? 'bar-up' : 'bar-down'}`} style={{ width: `${width}%` }} />
                        </div>
                        <span className="sr-only">Importance {formatNumber(f.importance, 2)}</span>
                      </li>
                    );
                  })}
                </ul>
              )}
              {Array.isArray(data.global_importance) && data.global_importance.length > 0 && (
                <>
                  <h3 className="section-title">Most important inputs across all forecasts</h3>
                  <ol className="small stack-4">
                    {data.global_importance.slice(0, 5).map((f) => (
                      <li key={f.feature}>{f.label || f.feature}</li>
                    ))}
                  </ol>
                </>
              )}
            </>
          )}
        </div>
        <div className="drawer-foot muted small">
          Explanations show which inputs influenced the forecast. They do not prove that one thing caused another.
        </div>
      </aside>
    </div>
  );
}
