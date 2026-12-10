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
| Frontend | React.js |
| Build Tool | Vite |
| Backend | Python, FastAPI |
| Database | SQLite |
| Data Processing | Pandas, NumPy |
| Machine Learning | Scikit-learn |
| ML Model | HistGradientBoostingRegressor |
| API Communication | REST API |
| Authentication | JWT |

## 6. Project Architecture

```text
OptiStock/
│
├── api/
│   ├── main.py
│   ├── saas.py
│   ├── intelligence.py
│   └── business_metrics.py
│
├── src/
│   ├── data/
│   ├── features/
│   └── forecasting/
│       ├── business.py
│       ├── model.py
│       └── ...
│
├── data/
│   ├── sample/
│   ├── processed/
│   ├── uploads/
│   └── optistock.db
│
├── frontend/
│   └── src/
│       ├── api/
│       ├── components/
│       ├── context/
│       ├── pages/
│       └── ...
│
├── requirements.txt
└── README.md
```

*The structure above describes the main project areas. Individual files may change as development progresses.*

## 7. Installation and Setup

### Prerequisites

- Python
- Node.js and npm
- Visual Studio Code

### Backend Setup

Open a terminal in the project root.

Create a virtual environment if one does not already exist:

```powershell
python -m venv .venv
```

Activate it in Windows PowerShell:

```powershell
.\.venv\Scripts\Activate.ps1
```

Install dependencies:

```powershell
pip install -r requirements.txt
```

Start the backend:

```powershell
python -m uvicorn api.main:app --reload --port 8000
```

Backend API:

```text
http://localhost:8000
```

API documentation:

```text
http://localhost:8000/docs
```

### Frontend Setup

Open a second terminal:

```powershell
cd frontend
```

Install dependencies:

```powershell
npm install
```

Start the frontend:

```powershell
npm run dev
```

Open the local URL displayed by Vite, usually:

```text
http://localhost:5173
```

## 8. Dataset Information

OptiStock can work with datasets containing different types of business information.

Example dataset roles:

| Dataset | Purpose |
|---|---|
| Sales history | Historical product demand |
| Transactions | Store transaction information |
| Inventory | Current product stock |
| Store information | Store details |
| Holiday calendar | Holiday-related information |
| Pricing | Product cost and selling prices |

Different datasets may have different column names and date ranges. OptiStock must validate and map these datasets before using them.

## 9. Forecasting and Data Freshness

The platform must distinguish between the latest date available in an uploaded dataset and the current system date.

If the dataset is outdated, OptiStock should inform the user before forecasting.

Users may choose to continue with historical data after reviewing the warning. Forecasts based on old records must be clearly labelled and must not be presented as reliable current-demand predictions.

When newer records are uploaded, the system should validate the data, handle duplicate and overlapping records, preserve upload history and rebuild the forecasting dataset.

## 10. Future Enhancements

- Improved data freshness analysis.
- Historical dataset version management.
- Automatic detection of updated records.
- More advanced inventory analytics.
- Demand-aware dynamic pricing.
- Supplier management and notifications.
- Improved business reporting.
- Advanced forecasting evaluation.

## 11. Project Purpose

OptiStock aims to transform business records into meaningful insights and practical decisions through Machine Learning, data analysis and intelligent inventory management.

Project:Smart Inventory & Dynamic Pricing Optimizer  
Application Name: OptiStock