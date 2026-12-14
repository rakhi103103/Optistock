import { Link } from 'react-router-dom';
import Icon from '../components/Icon.jsx';
import Logo from '../components/layout/Logo.jsx';
import Footer from '../components/layout/Footer.jsx';

const FEATURES = [
  { icon: 'forecast', title: 'Forecasts with honest ranges', text: 'See expected sales for 7, 14 or 28 days, always with a likely range and a confidence level.' },
  { icon: 'box', title: 'Stockout and overstock risk', text: 'Spot what may run out before the next delivery and what is piling up on the shelf.' },
  { icon: 'cart', title: 'Reorder suggestions', text: 'Get order quantities rounded to pack size, with a plain reason. Approve or reject in one click.' },
  { icon: 'tag', title: 'Safe pricing', text: 'Price suggestions stay inside your cost and margin limits. Never below cost.' },
  { icon: 'sliders', title: 'What-if lab', text: 'Change price, demand or supplier delay and compare the outcome side by side.' },
  { icon: 'activity', title: 'Measured accuracy', text: 'Every forecast is compared with a simple rule, so you know if it really helps.' },
];

const STEPS = [
  { title: 'Upload your sales CSV', text: 'Date, store, product family and units sold are enough to start.' },
  { title: 'Check what we found', text: 'A data quality report shows gaps, late openings and anything we had to assume.' },
  { title: 'Act on clear suggestions', text: 'Review risks, approve orders and prices, and track alerts in one place.' },
];

/** Public homepage shown at "/" to visitors who are not logged in. */
export default function HomePage() {
  return (
    <div className="public">
      <a href="#home-main" className="skip-link">
        Skip to content
      </a>
      <header className="public-nav">
        <div className="public-nav-inner">
          <Logo />
          <nav aria-label="Homepage" className="public-links">
            <a href="#features">Features</a>
            <a href="#how-it-works">How it works</a>
          </nav>
          <div className="public-actions">
            <Link to="/login" className="btn btn-ghost">
              Log in
            </Link>
            <Link to="/register" className="btn btn-primary">
              Get started
            </Link>
          </div>
        </div>
      </header>

      <main id="home-main">
        <section className="hero">
          <div className="hero-inner">
            <div className="hero-copy">
              <p className="eyebrow">Inventory forecasting for retailers</p>
              <h1>Know what to order, before the shelf is empty.</h1>
              <p className="hero-lead">
                OptiStock turns your sales history into forecasts, stock risks and clear reorder and pricing suggestions. Every
                number shows how sure it is.
              </p>
              <div className="row gap-12 wrap">
                <Link to="/register" className="btn btn-primary btn-large">
                  Create a free account
                </Link>
                <Link to="/login" className="btn btn-secondary btn-large">
                  Log in
                </Link>
              </div>
            </div>
            <HeroPreview />
          </div>
        </section>

        <section id="features" className="section">
          <div className="section-inner">
            <h2 className="section-heading">Everything you need for calm stock decisions</h2>
            <div className="feature-grid">
              {FEATURES.map((f) => (
                <article key={f.title} className="card feature-card">
                  <span className="feature-icon">
                    <Icon name={f.icon} size={20} />
                  </span>
                  <h3>{f.title}</h3>
                  <p className="muted">{f.text}</p>
                </article>
              ))}
            </div>
          </div>
        </section>

        <section id="how-it-works" className="section section-alt">
          <div className="section-inner">
            <h2 className="section-heading">How it works</h2>
            <ol className="steps">
              {STEPS.map((s, i) => (
                <li key={s.title} className="card step">
                  <span className="step-num" aria-hidden="true">
                    {i + 1}
                  </span>
                  <h3>{s.title}</h3>
                  <p className="muted">{s.text}</p>
                </li>
              ))}
            </ol>
          </div>
        </section>

        <section className="section">
          <div className="section-inner cta card">
            <div>
              <h2>Ready to see your own data?</h2>
              <p className="muted">Set up takes a few minutes. You can edit every default the system assumes.</p>
            </div>
            <Link to="/register" className="btn btn-primary btn-large">
              Get started
            </Link>
          </div>
        </section>
      </main>
      <Footer variant="public" />
    </div>
  );
}

/** Decorative product preview (illustration only, hidden from screen readers). */
function HeroPreview() {
  const bars = [42, 55, 48, 62, 70, 58, 66, 74, 80, 72, 84, 90];
  return (
    <div className="hero-preview card" aria-hidden="true">
      <div className="preview-kpis">
        <div>
          <span className="small muted">Forecast, next 14 days</span>
          <strong>18,400 – 21,200</strong>
        </div>
        <div>
          <span className="small muted">Stockout risk</span>
          <strong className="text-high">6 items</strong>
        </div>
      </div>
      <div className="preview-chart">
        {bars.map((h, i) => (
          <span key={i} className={i >= 8 ? 'is-forecast' : ''} style={{ height: `${h}%` }} />
        ))}
      </div>
      <div className="preview-row">
        <span className="badge badge-risk badge-high">High</span>
        <span className="small">GROCERY I · Store 44 may run out in 3 days</span>
      </div>
    </div>
  );
}
