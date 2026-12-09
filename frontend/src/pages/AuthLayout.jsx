import Logo from '../components/layout/Logo.jsx';
import { USE_MOCK } from '../config.js';

/** Centered card used by Login and Register. */
export default function AuthLayout({ title, subtitle, children, footer }) {
  return (
    <div className="auth-page">
      <main className="auth-card card">
        <Logo />
        <h1>{title}</h1>
        {subtitle && <p className="muted">{subtitle}</p>}
        {children}
        {footer && <div className="auth-footer">{footer}</div>}
      </main>
      {USE_MOCK && (
        <aside className="demo-hint card small">
          <strong>Demo mode.</strong> Log in as <code>owner@demo.com</code>, <code>manager@demo.com</code> or <code>viewer@demo.com</code>{' '}
          with password <code>password1</code>.
        </aside>
      )}
    </div>
  );
}
