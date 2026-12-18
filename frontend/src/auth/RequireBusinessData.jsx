
import { useEffect, useState } from 'react';
import { useLocation, useNavigate, Navigate } from 'react-router-dom';
import { getMe } from '../api/endpoints.js';
import { useAppData } from '../context/AppDataContext.jsx';

// Same rule as the backend (api/saas.py STALE_DATA_DAYS = 14):
// data is old when the newest sales record is 15 or more days before today.
const STALE_DATA_DAYS = 14;
// Pages that do not forecast, so they never need the question.
const NO_FORECAST_PAGES = ['/upload', '/settings', '/users'];

function daysSince(isoDate) {
  if (!isoDate) return null;
  const last = Date.parse(`${String(isoDate).slice(0, 10)}T00:00:00Z`);
  const now = new Date();
  const today = Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate());
  return Number.isNaN(last) ? null : Math.round((today - last) / 86400000);
}

function confirmKey(lastDate) {
  return `optistock_old_data_ok_${lastDate}`;
}

function readConfirmed(lastDate) {
  try { return sessionStorage.getItem(confirmKey(lastDate)) === 'yes'; } catch { return false; }
}

// Shown before any forecast is made when the data is 15+ days old.
function OldDataChoice({ lastDate, age, onContinue, onUpload }) {
  return (
    <div style={{ padding: 40, display: 'flex', justifyContent: 'center' }}>
      <div className="card" style={{ maxWidth: 620 }}>
        <h2>Your sales data is {age} days old</h2>
        <p style={{ marginTop: 8 }}>
          The latest sales record is from <strong>{lastDate}</strong>. A forecast made from this data starts from that date, not
          from today, so it may not reflect recent demand.
        </p>
        <p style={{ marginTop: 8 }}>How would you like to continue?</p>
        <div className="stack-16" style={{ marginTop: 16 }}>
          <div>
            <button type="button" className="btn btn-primary" onClick={onContinue}>
              Option 1: Continue with my current data
            </button>
            <p className="small muted" style={{ marginTop: 4 }}>Forecast now using the data already uploaded.</p>
          </div>
          <div>
            <button type="button" className="btn btn-secondary" onClick={onUpload}>
              Option 2: Upload up-to-date data
            </button>
            <p className="small muted" style={{ marginTop: 4 }}>Add newer sales to your history, then forecast.</p>
          </div>
        </div>
      </div>
    </div>
  );
}

export default function RequireBusinessData({ children }) {
  const location = useLocation();
  const navigate = useNavigate();
  const appData = useAppData();
  const isUploadPage = location.pathname.startsWith('/upload');
  const lastDate = appData?.date_max || null;
  const age = daysSince(lastDate);
  const [oldDataOk, setOldDataOk] = useState(() => readConfirmed(lastDate));
  useEffect(() => { setOldDataOk(readConfirmed(lastDate)); }, [lastDate]);

  const [status, setStatus] = useState('checking');
  const [retry, setRetry] = useState(0);
  const [errorText, setErrorText] = useState('');
  const [notice, setNotice] = useState(null);

  useEffect(() => {
    if (isUploadPage) {
      setStatus('allow');
      return;
    }

    let active = true;
    setStatus('checking');

    getMe()
      .then((response) => {
        if (!active) return;

        const user = response?.user || response;
        const hasBusinessData =
          user?.has_business_data === true ||
          user?.has_ready_upload === true ||
          user?.has_ready_inventory === true;

        if (user?.data_files_missing) {
          // The server lost the files of the last processed upload (disk reset).
          setNotice(user.data_files_missing_message || 'Your processed data is no longer on the server. Please upload it again.');
          setStatus('missing');
          return;
        }
        setNotice(null);
        setStatus(hasBusinessData ? 'allow' : 'missing');
      })
      .catch((error) => {
        if (!active) return;

        console.error('Could not verify business data:', error);
        const code = error?.status ? `HTTP ${error.status}: ` : '';
        setErrorText(`${code}${error?.message || 'No answer from the server.'}`);
        setStatus('error');
      });

    return () => {
      active = false;
    };
  }, [isUploadPage, retry]);

  if (isUploadPage) return children;

  if (status === 'checking') {
    return <div style={{ padding: 40 }}>Checking your business data...</div>;
  }

  if (status === 'missing') {
    return <Navigate to="/upload" replace state={notice ? { notice } : undefined} />;
  }

  if (status === 'error') {
    return (
      <div style={{ padding: 40 }}>
        <h2>Could not verify your business data</h2>
        <p>The server did not answer the check for your account's data.</p>
        <p style={{ color: '#b42318' }}>{errorText}</p>
        <p>If the server is on a free hosting plan it may be waking up or restarting after running out of memory; wait a minute and retry. If it keeps failing, open the server's /api/health page and its logs.</p>
        <button onClick={() => setRetry((value) => value + 1)}>
          Retry
        </button>
      </div>
    );
  }

  const needsChoice =
    age !== null &&
    age > STALE_DATA_DAYS &&
    !oldDataOk &&
    !NO_FORECAST_PAGES.some((path) => location.pathname.startsWith(path));

  if (needsChoice) {
    return (
      <OldDataChoice
        lastDate={lastDate}
        age={age}
        onContinue={() => {
          try { sessionStorage.setItem(confirmKey(lastDate), 'yes'); } catch { /* storage disabled: ask again next time */ }
          setOldDataOk(true);
        }}
        onUpload={() => navigate('/upload?mode=append')}
      />
    );
  }

  return children;
}
