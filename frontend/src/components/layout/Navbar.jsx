import { useEffect, useRef, useState } from 'react';
import Icon from '../Icon.jsx';
import Logo from './Logo.jsx';
import { RoleBadge } from '../Badges.jsx';
import { useAuth } from '../../auth/AuthContext.jsx';
import { useAppData } from '../../context/AppDataContext.jsx';

/** Top bar: app name, selected market (country and city), user menu with name, role and Log out. */
export default function Navbar({ onToggleSidebar, sidebarOpen }) {
  const { user, logout } = useAuth();
  const { market, selectedCity } = useAppData();
  const [menuOpen, setMenuOpen] = useState(false);
  const [loggingOut, setLoggingOut] = useState(false);
  const menuRef = useRef(null);

  useEffect(() => {
    if (!menuOpen) return undefined;
    const close = (e) => {
      if (e.type === 'keydown' && e.key !== 'Escape') return;
      if (e.type === 'mousedown' && menuRef.current?.contains(e.target)) return;
      setMenuOpen(false);
    };
    document.addEventListener('mousedown', close);
    document.addEventListener('keydown', close);
    return () => {
      document.removeEventListener('mousedown', close);
      document.removeEventListener('keydown', close);
    };
  }, [menuOpen]);

  const handleLogout = async () => {
    setLoggingOut(true);
    await logout();
  };

  const initials = (user?.full_name || '?')
    .split(/\s+/)
    .map((p) => p[0])
    .slice(0, 2)
    .join('')
    .toUpperCase();

  return (
    <header className="navbar">
      <button
        type="button"
        className="icon-btn sidebar-toggle"
        onClick={onToggleSidebar}
        aria-label={sidebarOpen ? 'Close menu' : 'Open menu'}
        aria-expanded={sidebarOpen}
        aria-controls="app-sidebar"
      >
        <Icon name={sidebarOpen ? 'x' : 'menu'} size={20} />
      </button>
      <Logo />

      <div className="navbar-market" title="Selected market">
        <Icon name="pin" size={14} />
        <span>
          {market?.country_name || user?.country_code || 'No market selected'}
          {selectedCity ? ` · ${selectedCity}` : ''}
        </span>
      </div>

      <div className="user-menu" ref={menuRef}>
        <button type="button" className="user-btn" onClick={() => setMenuOpen((o) => !o)} aria-expanded={menuOpen} aria-haspopup="true">
          <span className="avatar" aria-hidden="true">
            {initials}
          </span>
          <span className="user-btn-text">
            <span className="user-name">{user?.full_name}</span>
            <span className="user-role">{user?.role}</span>
          </span>
        </button>
        {menuOpen && (
          <div className="user-dropdown">
            <div className="user-dropdown-head">
              <strong>{user?.full_name}</strong>
              <span className="muted small">{user?.email}</span>
              <span className="muted small">{user?.retailer_name}</span>
              <RoleBadge role={user?.role} />
            </div>
            <button type="button" className="btn btn-ghost btn-block" onClick={handleLogout} disabled={loggingOut}>
              <Icon name="logout" /> {loggingOut ? 'Logging out...' : 'Log out'}
            </button>
          </div>
        )}
      </div>
    </header>
  );
}
