
import { useEffect, useState } from 'react';
import { useLocation, Navigate } from 'react-router-dom';
import { getMe } from '../api/endpoints.js';

export default function RequireBusinessData({ children }) {
  const location = useLocation();
  const isUploadPage = location.pathname.startsWith('/upload');

  const [status, setStatus] = useState('checking');
  const [retry, setRetry] = useState(0);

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

        setStatus(hasBusinessData ? 'allow' : 'missing');
      })
      .catch((error) => {
        if (!active) return;

        console.error('Could not verify business data:', error);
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
    return <Navigate to="/upload" replace />;
  }

  if (status === 'error') {
    return (
      <div style={{ padding: 40 }}>
        <h2>Could not verify your business data</h2>
        <p>Please check that the backend is running and try again.</p>
        <button onClick={() => setRetry((value) => value + 1)}>
          Retry
        </button>
      </div>
    );
  }

  return children;
}
