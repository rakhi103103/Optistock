import { useId } from 'react';

/**
 * Form field wrapper: label, control, help text, and an error written next to the field
 * and announced to screen readers (role="alert").
 */
export function Field({ label, error, help, children, required, className = '' }) {
  const id = useId();
  const helpId = help ? `${id}-help` : undefined;
  const errId = error ? `${id}-err` : undefined;
  const describedBy = [helpId, errId].filter(Boolean).join(' ') || undefined;
  return (
    <div className={`field ${error ? 'has-error' : ''} ${className}`}>
      <label htmlFor={id} className="field-label">
        {label}
        {required && (
          <span className="req" aria-hidden="true">
            {' '}
            *
          </span>
        )}
      </label>
      {children({ id, 'aria-describedby': describedBy, 'aria-invalid': error ? true : undefined })}
      {help && (
        <div id={helpId} className="field-help">
          {help}
        </div>
      )}
      {error && (
        <div id={errId} className="field-error" role="alert">
          {error}
        </div>
      )}
    </div>
  );
}

export function TextField({ label, error, help, required, ...inputProps }) {
  return (
    <Field label={label} error={error} help={help} required={required}>
      {(a11y) => <input className="input" {...a11y} {...inputProps} aria-required={required || undefined} />}
    </Field>
  );
}

export function SelectField({ label, error, help, required, options, placeholder, ...selectProps }) {
  return (
    <Field label={label} error={error} help={help} required={required}>
      {(a11y) => (
        <select className="input" {...a11y} {...selectProps} aria-required={required || undefined}>
          {placeholder !== undefined && <option value="">{placeholder}</option>}
          {options.map((o) => (
            <option key={String(o.value)} value={o.value} disabled={o.disabled}>
              {o.label}
            </option>
          ))}
        </select>
      )}
    </Field>
  );
}

/** Top-of-form summary for errors that do not belong to one field. */
export function FormError({ message }) {
  if (!message) return null;
  return (
    <div className="banner banner-error" role="alert">
      {message}
    </div>
  );
}
