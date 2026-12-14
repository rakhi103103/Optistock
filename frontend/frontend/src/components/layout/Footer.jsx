import { Link } from 'react-router-dom';
import { USE_MOCK } from '../../config.js';

/** Footer shared by the public homepage (full) and the app (compact). */
export default function Footer({ variant = 'app' }) {
  const year = new Date().getFullYear();
  if (variant === 'app') {
    return (
      <footer className="footer footer-app">
        <span>© {year} OptiStock</span>
        <span className="muted">Forecasts are estimates with a range, not promises.</span>
        {USE_MOCK && <span className="mock-pill">Demo data</span>}
      </footer>
    );
  }
  return (
    <footer className="footer footer-public">
      <div className="footer-inner">
        <div>
          <p className="footer-brand">OptiStock</p>
          <p className="muted small">Demand forecasting and stock decisions for retailers.</p>
        </div>
        <nav aria-label="Footer">
          <ul className="footer-links">
            <li>
              <a href="#features">Features</a>
            </li>
            <li>
              <a href="#how-it-works">How it works</a>
            </li>
            <li>
              <Link to="/login">Log in</Link>
            </li>
            <li>
              <Link to="/register">Create account</Link>
            </li>
          </ul>
        </nav>
      </div>
      <p className="footer-copy muted small">© {year} OptiStock. All rights reserved.</p>
    </footer>
  );
}
