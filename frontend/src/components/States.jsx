import { Link } from 'react-router-dom';
import Icon from './Icon.jsx';
import { errorMessage, isRetryable, ApiError, FORBIDDEN_MESSAGE } from '../api/client.js';

/** Loading: never an endless spinner. After a few seconds it says it is still working. */
export function LoadingState({ label = 'Loading...', slow = false, compact = false }) {
  return (
    <div className={`state state-loading ${compact ? 'state-compact' : ''}`} role="status" aria-live="polite">
      <span className="spinner" aria-hidden="true" />
      <p>{slow ? 'Still working... this is taking longer than usual.' : label}</p>
    </div>
  );
}

export function EmptyState({ title = 'Nothing to show yet', text, action, icon = 'box' }) {
  return (
    <div className="state state-empty">
      <Icon name={icon} size={28} />
      <p className="state-title">{title}</p>
      {text && <p className="muted">{text}</p>}
      {action}
    </div>
  );
}

/** Error screen following brief section 9: retry for 5xx/429/no connection, way back for 404. */
export function ErrorState({ error, onRetry, compact = false }) {
  if (error instanceof ApiError && error.status === 401) return null; // session flow already redirects
  if (error instanceof ApiError && error.status === 404) {
    return (
      <EmptyState
        icon="help"
        title="Not found"
        text={errorMessage(error)}
        action={
          <Link className="btn btn-secondary" to="/">
            Back to dashboard
          </Link>
        }
      />
    );
  }
  return (
    <div className={`state state-error ${compact ? 'state-compact' : ''}`} role="alert">
      <Icon name="alert" size={24} />
      <p>{errorMessage(error)}</p>
      {onRetry && (isRetryable(error) || !(error instanceof ApiError)) && (
        <button type="button" className="btn btn-secondary" onClick={onRetry}>
          <Icon name="refresh" /> Retry
        </button>
      )}
    </div>
  );
}

/** Inline banner variant used above content that is still shown (data kept as it was). */
export function ErrorBanner({ error, onRetry }) {
  if (!error || (error instanceof ApiError && error.status === 401)) return null;
  return (
    <div className="banner banner-error" role="alert">
      <Icon name="alert" />
      <span>{errorMessage(error)}</span>
      {onRetry && isRetryable(error) && (
        <button type="button" className="btn btn-small btn-secondary" onClick={onRetry}>
          Retry
        </button>
      )}
    </div>
  );
}

export function ForbiddenState() {
  return (
    <div className="state state-forbidden">
      <Icon name="alert" size={28} />
      <p className="state-title">You do not have access</p>
      <p className="muted">Your role does not include this page. Ask your account owner if you need it.</p>
      <Link className="btn btn-secondary" to="/">
        Back to dashboard
      </Link>
    </div>
  );
}

/** Uniform loading / error / empty switch for a useApi result. */
export function AsyncContent({ result, isEmpty, empty, children, loadingLabel }) {
  const { data, loading, slow, error, reload } = result;
  if (!data && loading) return <LoadingState slow={slow} label={loadingLabel} />;
  if (!data && error) return <ErrorState error={error} onRetry={reload} />;
  if (!data) return <LoadingState slow={slow} label={loadingLabel} />;
  if (isEmpty && isEmpty(data)) return empty || <EmptyState />;
  return (
    <>
      <ErrorBanner error={error} onRetry={reload} />
      {children(data)}
    </>
  );
}

export { FORBIDDEN_MESSAGE };
