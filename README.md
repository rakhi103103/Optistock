# OptiStock – Smart Inventory & Dynamic Pricing Optimizer

## 1. Project Overview

OptiStock is an AI-powered Smart Inventory and Dynamic Pricing Optimization platform designed to help businesses make informed decisions using their sales and inventory data.

The platform analyzes historical business records, forecasts future product demand using Machine Learning, identifies inventory risks, and supports better stock replenishment and pricing decisions.

OptiStock is designed as a multi-business SaaS platform where each business can upload and manage its own datasets.

## 2. Problem Statement

Businesses often struggle with:
- Predicting future product demand.
- Managing insufficient or excess inventory.
- Identifying products with low or no sales.
- Making informed stock replenishment decisions.
- Adjusting product prices based on business conditions.
- Managing historical and frequently updated business records.

Traditional inventory management systems may rely heavily on manual calculations and fixed assumptions.

OptiStock aims to address these challenges through data analysis, machine learning and automated decision support.

## 3. Project Objectives

- Forecast product demand using historical sales data.
- Identify potential stockout and overstock risks.
- Support inventory replenishment decisions.
- Identify potentially dead or slow-moving stock.
- Provide pricing recommendations using business cost and pricing information.
- Allow businesses to upload their own datasets.
- Preserve historical uploads and forecasting records.
- Detect the latest available date in uploaded datasets.
- Identify outdated data and inform users before forecasting.
- Support future data updates without losing historical records.

## 4. Key Features

### Dataset Management
- Upload business datasets.
- Support CSV, XLSX, XLS, JSON and TSV formats.
- Detect and map different dataset structures.
- Identify dataset roles such as sales history, inventory, transactions, store information and holiday calendars.
- Validate uploaded records.

### Machine Learning Forecasting
- Historical sales analysis.
- Product demand forecasting.
- Time-based feature engineering.
- Model evaluation.
- Forecasting using the HistGradientBoostingRegressor model.

### Inventory Intelligence
- Stockout risk analysis.
- Overstock detection.
- Dead-stock analysis.
- Reorder recommendations.

These calculations require appropriate inventory and sales information.

### Dynamic Pricing
- Pricing recommendations using product cost and configured business assumptions.
- Support for future improvements using demand and price-response modelling.

### Data Freshness Management
- Detect the first and latest dates in uploaded records.
- Compare dataset dates with the current system date.
- Warn users when data is outdated.
- Allow users to proceed with an explicit warning.
- Support newer uploads while preserving historical records.

### SaaS Management
- Business registration and authentication.
- Business-specific data isolation.
- Business inventory and upload management.

## 5. Technology Stack

| Component | Technology |
|---|---|
| Frontend | React 18, React Router, Recharts |
| Build Tool | Vite |
| Backend | Python, FastAPI |
| Database | PostgreSQL in production, SQLite for local development (SQLAlchemy) |
| Data Processing | Pandas, NumPy |
| Machine Learning | Scikit-learn `HistGradientBoostingRegressor` |
| Authentication | JWT (PyJWT), Argon2 password hashing |

## 6. Project Architecture

```text
OptiStock/
├── api/
│   ├── main.py                    FastAPI app, CORS, health, router registration
│   ├── config.py                  environment-driven settings
│   ├── saas.py                    auth, tenants, uploads, processing, dashboard/forecast/inventory APIs
│   ├── data_discovery.py          column profiling, meaning detection, file roles, relationships
│   ├── discovery_routes.py        discover / confirm-mapping endpoints
│   ├── relationship_integration.py approved joins: orders, lines, products, stock, suppliers, ledgers
│   ├── forecast_service.py        one stored forecast run per processed dataset (shared by all modules)
│   ├── intelligence.py            risk, reorder, pricing, alerts, suppliers, what-if, explain, users
│   └── business_metrics.py        dashboard metrics, central alert refresh, model performance
├── src/
│   ├── features/build.py          calendar and lag features (no look-ahead)
│   └── forecasting/               business.py (pipeline), model.py (HistGradientBoostingRegressor), metrics.py
├── frontend/                      React app (pages, components, API client)
├── tests/                         unit, discovery, integration and end-to-end API tests + sample datasets
├── requirements.txt, render.yaml, Dockerfile, Procfile
├── AUDIT_REPORT.md                what was fixed and why, schema, data flow, test results
└── DEPLOYMENT.md                  production settings and environment variables
```

## 7. Run Locally

### Backend (Windows PowerShell)

```powershell
cd "C:\Users\<you>\Desktop\Optistock"
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m uvicorn api.main:app --reload --port 8000
```

macOS/Linux: `python3 -m venv .venv && source .venv/bin/activate`, then the same `pip` and `uvicorn` commands.

* API: http://localhost:8000 · health: http://localhost:8000/api/health · docs: http://localhost:8000/docs
* Local data (SQLite DB, uploads, models) is stored in `data/` unless `OPTISTOCK_DATA_DIR` / `DATABASE_URL` are set (see `.env.example`).

### Frontend (second terminal)

```powershell
cd frontend
copy .env.example .env.local     # macOS/Linux: cp .env.example .env.local
npm install
npm run dev
```

Open http://localhost:5173, register a business and upload data.

### Tests

```powershell
python -m pip install -r requirements-dev.txt
python -m pytest -q tests
cd frontend; npm run build
```

`python tests/sample_datasets.py` writes six example datasets with different
column names and structures to `tests/sample_data/` for trying the upload flow.

## 8. Data Workflow

Registration → business details → file upload (one file or a folder) →
column inspection → suggested meanings → user confirmation (date format,
units vs revenue, single location, relationships) → validation and
processing → forecast training (first request) → inventory intelligence → dashboard.

OptiStock does not need fixed column names: `Qty Sold`, `units`, `quantity`
or a value-only column can all be the units-sold field once their values pass
validation. Different businesses can upload completely different files. See
`AUDIT_REPORT.md` sections 4–6 for the detection logic and data flow.

Before a business has processed its own data, no forecast or sample data is
shown. Missing information is explained (for example: revenue-only data
cannot drive stock calculations; weekly data cannot drive a daily model).

## 9. Forecasting and Data Freshness

* Model: `HistGradientBoostingRegressor`, evaluated on the last 16 days it did
  not see, compared with a 28-day-average baseline using MAE and WAPE.
* Days without a sales record count as zero demand; returns are netted.
* If the newest record is more than 14 days old, every forecast view says so:
  forecasts continue from the last record date, not from today.

## 10. Deployment

See `DEPLOYMENT.md` (Render Blueprint, Docker, environment variables).

## 11. Future Enhancements

- Holiday/event calendars and price-elasticity estimation from business data.
- Object storage (S3-compatible) for uploaded files.
- Background training queue for very large datasets.
- Email delivery of team invitations.

Project: Smart Inventory & Dynamic Pricing Optimizer
Application Name: OptiStock
