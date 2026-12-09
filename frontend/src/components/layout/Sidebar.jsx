import { NavLink } from 'react-router-dom';
import Icon from '../Icon.jsx';
import { NAV_SECTIONS } from '../../navigation.js';
import { useAuth } from '../../auth/AuthContext.jsx';
import { roleAllowed } from '../../utils/roles.js';

/** Left sidebar (240 px, slides in on small screens). Hides items the role cannot open. */
export default function Sidebar({ open, onNavigate }) {
  const { user } = useAuth();
  return (
    <>
      <nav id="app-sidebar" className={`sidebar ${open ? 'is-open' : ''}`} aria-label="Main menu">
        {NAV_SECTIONS.map((section) => {
          const items = section.items.filter((i) => roleAllowed(user, i.roles));
          if (!items.length) return null;
          return (
            <div key={section.title} className="nav-section">
              <p className="nav-title">{section.title}</p>
              <ul>
                {items.map((item) => (
                  <li key={item.path}>
                    <NavLink to={item.path} end={item.path === '/'} className="nav-link" onClick={onNavigate}>
                      <Icon name={item.icon} size={18} />
                      <span>{item.label}</span>
                    </NavLink>
                  </li>
                ))}
              </ul>
            </div>
          );
        })}
      </nav>
      {open && <div className="sidebar-scrim" onClick={onNavigate} aria-hidden="true" />}
    </>
  );
}
