# 🎬 CineMetrics — AI-Powered Cinema Intelligence Platform

[![Status: Active](https://img.shields.io/badge/Status-Active-emerald?style=flat-square)](docs/01_PROJECT_VISION.md)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-blue?style=flat-square&logo=python)](https://www.python.org/)
[![React + TypeScript](https://img.shields.io/badge/Frontend-React%20%2B%20TypeScript-61dafb?style=flat-square&logo=react)](https://react.dev/)
[![FastAPI](https://img.shields.io/badge/API-FastAPI-009688?style=flat-square&logo=fastapi)](https://fastapi.tiangolo.com/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green?style=flat-square)](LICENSE)

---

## Overview

**CineMetrics** is a full-stack cinema box-office forecasting and risk-intelligence platform covering **Hollywood** and **Indian cinema** (Bollywood, Tollywood, Kollywood, Mollywood, Sandalwood). Trained on **21,033 verified movies** (`19,688` dated with real revenue `> $10k`, zero synthetic datasets) with **36 point-in-time engineered features** (per-entity talent history, industry familiarity, top-3 ensemble star power, true franchise momentum, ±7d competition clash density, festival calendar, MPAA/CBFC certification, and `budget_is_imputed`), it combines a CatBoost + LightGBM + XGBoost stacking ensemble, exact weighted TreeSHAP attribution, **per-industry split-conformal intervals**, and release-week live telemetry recalibration inside a React + TypeScript terminal.

### Model Benchmarks & Progression (`v1.0` → `v3.0`, Out-of-Time `2024–2026` Holdout)

| Version | Key Upgrade | Test R² (ALL) | Obs-Budget R² | Holly R² | Bolly Obs R² | South Obs R² |
|---|---|:---:|:---:|:---:|:---:|:---:|
| `v1.0` | Legacy 28 feat (`<=2013`, Holly-only test) | `0.5035` | — | `0.5035` | — | — |
| `v2.0` | Scrubbed Lakehouse v2 (`21,033` movies, 36 feat) | `0.6337` | `0.6870` | `0.7128` | `0.4544` | `0.5606` |
| `v2.1` | + `num_languages`, `studio_tier`, franchise recency (40 feat) | `0.6423` | `0.6982` | `0.7377` | `0.4721` | `0.5684` |
| **`v3.0`** | **+ Pre-release Wikipedia buzz (`T-30..T-1`) + monotonic constraints (44 feat)** | **`0.6495`** | **`0.7039`** | **`0.7327`** | **`0.5004`** | **`0.5737`** |

- **Rolling 4-Fold Time-Series CV (`Obs-Budget R²`):** `2018–19: 0.6381` · `2020–21 (COVID): 0.4272` · `2022–23: 0.6367` · **`2024–26: 0.7014`**
- **Conformal Calibration (`Market × Budget-Tier`):** `80%` → **`77.59%`** (Hollywood Tentpole narrowed to `±0.549` log10) · `95%` → **`90.89%`** (global `93.75%`)
- **7-Tier Success Classifier (v2, 36 feat):** QWK **`0.2958`** · Macro-F1 **`0.2218`** *(regression-derived QWK **`0.3628`**)*
- **Explainable ML Artifacts:** [MODEL_CARD.md](MODEL_CARD.md) · [ERROR_ANALYSIS_REPORT.md](ml/evaluation/ERROR_ANALYSIS_REPORT.md) · [EXPERIMENT_LOG.md](ml/evaluation/EXPERIMENT_LOG.md) · [ROLLING_CV_REPORT.md](ml/evaluation/ROLLING_CV_REPORT.md) · [CLASSIFICATION_REPORT.md](ml/training/CLASSIFICATION_REPORT.md)

---

## Core Features

| Feature | Description |
|---|---|
| **Account Authentication** | Real email/password registration & sign-in (`PBKDF2-SHA256` + HMAC-signed session tokens) protecting all dashboard, dossier, and simulator routes |
| **Multi-Stage Lifecycle Forecasting** | Dynamic progression across Stage 1 (Greenlight), Stage 2 (Teaser/Trailer), Stage 3 (Campaign), and Stage 4 (Release Week `T-7` to `T-0`) |
| **Automatic Stage 4 Live Telemetry** | Auto-syncs live YouTube trailer view counts, TMDB buzz, and early positive critic review percentages—plus verified ticketing feed ingestion (`POST /api/v1/sync/advance-bookings`) and an optional What-If manual ticket override |
| **TreeSHAP Dollar Attribution** | Explains every forecast feature-by-feature using exact SHAP waterfall attribution |
| **Split-Conformal Prediction Intervals** | 80% / 90% low-to-high revenue bounds calibrated against empirical out-of-sample residuals |
| **What-If Counterfactual Simulator** | Test alternative budgets, cast changes, genres, or release windows with instant forecast deltas |
| **Live Upcoming Radar** | System-date synchronized upcoming slate with clash alerts, regional filters, official posters, and trailers |
| **Dual Currency Normalization** | Instant global toggle between **USD (`$M` / `$B`)** and **INR (`₹ Cr`)** |

---

## Tech Stack

| Layer | Technology | Purpose |
|---|---|---|
| **Backend** | Python 3.11+, FastAPI, Uvicorn, Pydantic v2, SlowAPI | REST API, validation, rate limiting |
| **Database** | SQLAlchemy 2.x, SQLite (`cinemetrics.db` default) / PostgreSQL fallback | Movies, predictions, buzz telemetry, advance bookings, users |
| **ML Ensemble** | CatBoost, LightGBM, XGBoost, Scikit-learn, SHAP, Joblib | 3-way revenue stacking, quantile bounds, TreeSHAP attribution |
| **Data Sync** | TMDB API, OMDb API, YouTube trailer metrics, background scheduler | Poster/trailer enrichment & weekly forecast recalibration |
| **Frontend** | React 19, TypeScript, Vite, Tailwind CSS v4, Recharts, Lucide React | Executive dashboard, movie dossiers, simulator, comparison views |
| **Testing** | Pytest + FastAPI `TestClient` | API integration & auth test suite |

---

## Quick Start

### Prerequisites
- **Python 3.11+**
- **Node.js 18+** and **npm**

### 1. Clone & Configure Environment
```bash
git clone https://github.com/Naitik142006/CineMetrics.git
cd CineMetrics
cp .env.example .env
```
Edit `.env` if needed to supply your `TMDB_API_KEY`, `OMDB_API_KEY`, `AUTH_SECRET_KEY`, or a PostgreSQL `DATABASE_URL` (leave `DATABASE_URL` blank to use the bundled local SQLite database automatically).

### 2. Install Dependencies
```bash
# Backend Python dependencies
pip install -r requirements.txt

# Frontend Node dependencies
cd frontend
npm install
cd ..
```

### 3. Run the Application

**Option A — One-Click Windows Launcher:**
```bat
start_cinemetrics.bat
```

**Option B — Start Backend & Frontend Manually:**
```bash
# Terminal 1: FastAPI Backend (http://localhost:8000)
python -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000 --reload

# Terminal 2: React Frontend (http://localhost:5173)
cd frontend
npm run dev
```

**Option C — Docker Compose (PostgreSQL + Backend + Nginx Frontend):**
```bash
docker compose up --build
```
*(Note: trained model artifacts in `ml/models/production/` are `.gitignore`d and mounted as a local volume. Run the training pipeline once locally or mount pre-built artifacts before starting containers.)*

- **Web App:** `http://localhost:5173` *(or `http://localhost` with Docker; click **Sign In** → **Create Account** on first visit)*
- **API Docs (Swagger):** `http://localhost:8000/docs`
- **Health Check:** `http://localhost:8000/api/v1/health`

---

## Key API Endpoints (`/api/v1`)

| Group | Endpoints |
|---|---|
| **Auth** | `POST /auth/register`, `POST /auth/login`, `GET /auth/me` |
| **Health & Model** | `GET /health`, `GET /model/performance` |
| **Movies & Dossiers** | `GET /movies`, `GET /movies/{id}`, `GET /movies/{id}/similar` |
| **Upcoming Radar** | `GET /upcoming`, `GET /upcoming/dashboard` |
| **Predictions & Stage 4** | `GET /movies/{id}/prediction`, `GET /movies/{id}/explanation`, `GET /movies/{id}/prediction/history`, `POST /movies/{id}/sync-stage4`, `POST /movies/{id}/advance-booking-update` |
| **Simulation & Analytics** | `POST /simulate/what-if`, `GET /analytics/actor/{name}`, `GET /analytics/director/{name}`, `GET /analytics/market` |
| **Data Sync & Ticketing Feeds** | `GET /sync/status`, `POST /sync/trigger`, `POST /sync/advance-bookings` |

---

## Testing & Verification

```bash
# Run backend API test suite (26 tests)
pytest -v

# Type-check and build frontend bundle
cd frontend
npm run build
```

---

## Architecture & Planning Docs

Comprehensive architecture specs and design notes live in [`docs/`](docs/) and [`planning/`](planning/).

---

## License

This project is licensed under the **MIT License** — see [LICENSE](LICENSE) for details.

---

## Disclaimer

> All revenue predictions generated by CineMetrics are statistical estimates based on historical data and live pre-release signals. They are intended for research and analytical exploration and do not constitute financial or investment advice.
