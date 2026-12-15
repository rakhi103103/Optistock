
import { useEffect, useState } from 'react';
import { useLocation, Navigate } from 'react-router-dom';
import { getMe } from '../api/endpoints.js';

export default function RequireBusinessData({ children }) {
  const location = useLocation();
  const isUploadPage = location.pathname.startsWith('/upload');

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

  return children;
}
