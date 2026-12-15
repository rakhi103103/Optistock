# Deploying OptiStock

OptiStock has two deployable parts:

| Part | What it is | Runs as |
|---|---|---|
| Backend | FastAPI app `api.main:app` (Python 3.11+; tested on 3.13) | Web service |
| Frontend | React/Vite single-page app in `frontend/` | Static site (`frontend/dist`) |

## 1. What production needs

| Need | Why | Typical service |
|---|---|---|
| PostgreSQL database | Users, businesses, inventory, recommendations, alerts, forecast runs | Render PostgreSQL, Railway, Neon, Supabase (paid tier for data you must keep) |
| **Persistent disk / volume** mounted at `OPTISTOCK_DATA_DIR` | Uploaded originals, mapped/processed datasets, discovery records, trained model files | Render Disk (paid web-service plan), Railway Volume, Fly Volume |
| Static hosting | The built frontend | Render Static Site, Netlify, Vercel (free tiers are fine) |

Do **not** rely on SQLite or on the container filesystem on hosts with
ephemeral storage: both are wiped on redeploy. Run a single backend instance
when using a disk (a disk is attached to one instance).

Paid infrastructure: on Render, persistent disks require a paid web-service
plan, and a paid PostgreSQL plan is needed for long-lived data. Prices change;
check the provider's pricing page.

## 2. Backend settings

| Setting | Value |
|---|---|
| Root directory | repository root |
| Build command | `pip install -r requirements.txt` |
| Start command | `uvicorn api.main:app --host 0.0.0.0 --port $PORT --workers 1 --proxy-headers --forwarded-allow-ips="*"` |
| Health check path | `/api/health` |
| Python version | 3.13 (`.python-version`; Render: `PYTHON_VERSION=3.13.1`) |

The same start command is in `Procfile`; `Dockerfile` builds an equivalent image.

### Backend environment variables

| Variable | Required in production | Example / default | Purpose |
|---|---|---|---|
| `OPTISTOCK_ENV` | yes | `production` | Enables safety checks; hides `/docs` |
| `OPTISTOCK_SECRET_KEY` | yes | 48+ random chars | JWT signing key. Generate: `python -c "import secrets; print(secrets.token_urlsafe(48))"` |
| `DATABASE_URL` | yes | `postgresql+psycopg://user:pass@host:5432/optistock` | `postgres://…` URLs are accepted and converted. Empty → SQLite in the data dir |
| `OPTISTOCK_DATA_DIR` | yes | `/var/data` | Mount path of the persistent disk |
| `OPTISTOCK_CORS_ORIGINS` | yes | `https://optistock-web.onrender.com` | Comma-separated frontend URL(s); localhost is refused in production |
| `OPTISTOCK_TOKEN_MINUTES` | no | `1440` | Login session length |
| `OPTISTOCK_MAX_FILE_MB` / `OPTISTOCK_MAX_BATCH_MB` / `OPTISTOCK_MAX_FILES` | no | `200` / `500` / `50` | Upload limits (also check your host's request-size limit) |
| `OPTISTOCK_MAX_FORECAST_ROWS` | no | `3000000` | Max dense product×store×day rows the model will train on (memory guard) |
| `OPTISTOCK_ENABLE_LEGACY_DEMO` | no | `false` | Old Favorita notebook demo under `/api/demo/*`; never used for businesses |

The server refuses to start in production if the secret is missing/short or
CORS still contains localhost.

## 3. Frontend settings

| Setting | Value |
|---|---|
| Root directory | `frontend` |
| Build command | `npm ci && npm run build` |
| Publish directory | `dist` |
| SPA rewrite | `/*` → `/index.html` (included: `public/_redirects` for Netlify/Render, `vercel.json` for Vercel, `routes` in `render.yaml`) |
| Node version | 18+ (tested with 22) |

### Frontend environment variables (set **before** the build)

| Variable | Example | Purpose |
|---|---|---|
| `VITE_API_BASE_URL` | `https://optistock-api.onrender.com/api` | Backend URL including `/api` |
| `VITE_USE_MOCK` | `false` | Keep `false` in production (mock data is opt-in only) |
| `VITE_MAX_UPLOAD_MB` | `200` | Client-side file-size check |
| `VITE_MODEL_TIMEOUT_MS` | `300000` | Time allowed for the first, model-training request |

## 4. One-click option: Render Blueprint

`render.yaml` defines the API (with a 5 GB disk at `/var/data`), a PostgreSQL
database and the static frontend. After creating the Blueprint:

1. If your service names differ, update `OPTISTOCK_CORS_ORIGINS` on the API and
   `VITE_API_BASE_URL` on the static site, then redeploy the static site.
2. Open `https://<api>/api/health` → `"database": "ok"`.
3. Open the frontend, register, upload data.

## 5. Docker (Railway, Fly.io, any container host)

```bash
docker build -t optistock-api .
docker run -p 8000:8000 \
  -e OPTISTOCK_ENV=production \
  -e OPTISTOCK_SECRET_KEY=... \
  -e DATABASE_URL=postgresql+psycopg://... \
  -e OPTISTOCK_CORS_ORIGINS=https://your-frontend.example \
  -v optistock-data:/var/data \
  optistock-api
```

## 6. Never commit

`.env`, `frontend/.env.local`, `data/` (uploads, processed files, SQLite DB,
models), `*.db`, `*.joblib`, `.venv/`, `frontend/node_modules/`,
`frontend/dist/`. All are listed in `.gitignore`.

## 7. Moving from your laptop to production

Start production with an empty PostgreSQL database and upload the business
files again. The local SQLite database stores absolute Windows file paths,
which do not exist on the server.

## Frontend on Vercel + backend on Render (manual setup)

Render web service (backend), Settings:
* Build command: `pip install -r requirements.txt`
* Start command: `uvicorn api.main:app --host 0.0.0.0 --port $PORT`
* Environment:
  * `OPTISTOCK_ENV=production`
  * `OPTISTOCK_SECRET_KEY=` 48+ random characters
  * `OPTISTOCK_CORS_ORIGINS=https://<your-app>.vercel.app` (exact address, comma-separate several)
  * `DATABASE_URL=` Internal URL of a Render PostgreSQL database (without it, accounts are lost on every restart of a free instance)
  * `PYTHON_VERSION=3.13.1`

Vercel project (frontend): Root Directory `frontend`, environment variable
`VITE_API_BASE_URL=https://<your-api>.onrender.com/api`, then redeploy (the value is built in).

Check: open `https://<your-api>.onrender.com/api/health`. `"status":"ok"` and your Vercel
address in `allowed_frontends` means it is ready; otherwise `problems` lists what to set.

## Hosts with a temporary disk (Render free, Railway, Heroku-style)

The disk is wiped on every deploy and restart. With `DATABASE_URL` pointing at
PostgreSQL, OptiStock also keeps every uploaded and processed data file
(gzip-compressed) in the `stored_files` table and writes them back after a
restart, so dashboards keep working. Trained model files are rebuilt when
needed. `/api/health` shows `"data_files_kept_in_database": true` when this is on
(force it with `OPTISTOCK_STORE_FILES_IN_DB=true/false`).
Uploads processed before this feature existed cannot be recovered: users are
sent to the Upload page with an explanation and need to upload once more.
