import Icon from './Icon.jsx';

export default function PageHeader({ title, description, actions }) {
  return (
    <div className="page-header">
      <div>
        <h1>{title}</h1>
        {description && <p className="muted">{description}</p>}
      </div>
      {actions && <div className="page-actions">{actions}</div>}
    </div>
  );
}

/** Low-data banner: shown whenever low_data_warning is true. */
export function LowDataBanner({ show, message }) {
  if (!show) return null;
  return (
    <div className="banner banner-warning" role="status">
      <Icon name="alert" />
      <span>
        <strong>Read with care. </strong>
        {message || 'There is not much history for this selection, so the forecast is less certain.'}
      </span>
    </div>
  );
}

export function Notice({ tone = 'info', children, icon }) {
  return (
    <div className={`banner banner-${tone}`}>
      <Icon name={icon || (tone === 'warning' ? 'alert' : 'info')} />
      <span>{children}</span>
    </div>
  );
}
