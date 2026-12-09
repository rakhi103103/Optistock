import { Link } from 'react-router-dom';

export default function Logo({ to = '/', onClick }) {
  return (
    <Link to={to} className="logo" onClick={onClick} aria-label="OptiStock home">
      <svg width="28" height="28" viewBox="0 0 32 32" aria-hidden="true" focusable="false">
        <rect width="32" height="32" rx="8" fill="var(--color-primary)" />
        <path d="M8 22V14M14 22V10M20 22V16M26 22V8" stroke="#fff" strokeWidth="3" strokeLinecap="round" />
      </svg>
      <span>OptiStock</span>
    </Link>
  );
}
