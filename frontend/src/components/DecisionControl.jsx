import { useId, useState } from 'react';
import Icon from './Icon.jsx';
import { StatusBadge } from './Badges.jsx';
import { NOTE_MAX_LENGTH } from '../config.js';
import { validateDecision } from '../utils/validation.js';

/**
 * Approve / Reject with an optional note. Only pending items can be decided.
 * `onDecide(decision, note)` returns a promise; the button stays disabled while it runs.
 */
export default function DecisionControl({ item, canDecide, onDecide }) {
  const [choice, setChoice] = useState(null);
  const [note, setNote] = useState('');
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);
  const noteId = useId();

  const stop = (e) => e.stopPropagation();

  if (item.status !== 'pending') {
    return (
      <div className="decision" onClick={stop}>
        <StatusBadge status={item.status} />
        {item.note && <p className="small muted decision-note">“{item.note}”</p>}
      </div>
    );
  }

  if (!canDecide) {
    return (
      <div className="decision" onClick={stop}>
        <StatusBadge status="pending" />
        <p className="small muted">Read only for your role</p>
      </div>
    );
  }

  const submit = async (e) => {
    e.preventDefault();
    const errs = validateDecision(choice, note);
    if (errs.note || errs.decision) {
      setError(errs.note || errs.decision);
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await onDecide(choice, note.trim() || undefined);
    } catch (err) {
      // Parent shows the message; keep the form so the user can try again.
    } finally {
      setBusy(false);
    }
  };

  if (!choice) {
    return (
      <div className="decision decision-buttons" onClick={stop}>
        <button type="button" className="btn btn-small btn-approve" onClick={() => setChoice('approved')}>
          <Icon name="check" /> Approve
        </button>
        <button type="button" className="btn btn-small btn-reject" onClick={() => setChoice('rejected')}>
          <Icon name="x" /> Reject
        </button>
      </div>
    );
  }

  return (
    <form className="decision decision-form" onSubmit={submit} onClick={stop} onKeyDown={stop}>
      <label htmlFor={noteId} className="small">
        {choice === 'approved' ? 'Approve' : 'Reject'} – note (optional)
      </label>
      <textarea
        id={noteId}
        className="input"
        rows={2}
        value={note}
        maxLength={NOTE_MAX_LENGTH}
        onChange={(e) => setNote(e.target.value)}
        aria-invalid={error ? true : undefined}
        aria-describedby={`${noteId}-count`}
        autoFocus
      />
      <div className="decision-form-foot">
        <span id={`${noteId}-count`} className="small muted">
          {note.length}/{NOTE_MAX_LENGTH}
        </span>
        <div className="row gap-8">
          <button type="button" className="btn btn-small btn-ghost" onClick={() => setChoice(null)} disabled={busy}>
            Cancel
          </button>
          <button type="submit" className={`btn btn-small ${choice === 'approved' ? 'btn-approve' : 'btn-reject'}`} disabled={busy}>
            {busy ? 'Saving...' : `Confirm ${choice === 'approved' ? 'approve' : 'reject'}`}
          </button>
        </div>
      </div>
      {error && (
        <p className="field-error" role="alert">
          {error}
        </p>
      )}
    </form>
  );
}
