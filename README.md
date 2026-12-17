# Trinode-AI · Electricity Demand Forecasting & Grid Planning Platform (`S1`)

Enterprise web platform and Flask backend for forecasting 11 kV feeder electricity demand in Odisha at 15-minute resolution (96 intervals/day).

## Architecture

### Existing ML Pipelines (Preserved in `ml/`)
- `ml/01_baseline_eval.py` — 7-day and 28-day lag seasonal baselines.
- `ml/02_train_lgbm.py` — Day-ahead LightGBM baseline + quantile models.
- `ml/03_train_v2.py` — Meter-slot profiles, Odisha weather/festivals, 50/50 LightGBM + CatBoost GPU ensemble, P10/P90 quantile models, and `dashboard_val_forecasts.parquet` export.
- `ml/04_train_v3.py` — Enhanced day-ahead features (`lag_1d_slope`, 4-week same-slot mean) + `recursive_month_predict` for October 2026 (`Trinode-AI_S1_predictions.parquet`).
- `ml/fetch_odisha_weather.py` — Optional hourly Odisha weather fetcher (`odisha_weather_hourly.parquet`).

### Modular Flask Backend (`app/`)
- `app/config.py` — Environment-driven configuration (`.env` + relative/absolute paths; no hardcoded mandatory Windows path).
- `app/services/data_store.py` — Parquet query engine (DuckDB primary, PyArrow/Pandas fallback), TTL caching, missing-file diagnostics, and empirical validation-residual interval calibration.
- `app/services/model_loader.py` — Startup-only model discovery & memory cache (never reloads models per request or exposes weights publicly).
- `app/services/forecast_service.py` — 15-minute, hourly, and daily forecasts, day-ahead vs monthly recursive separation, and uncertainty analytics.
- `app/services/feeder_service.py` — Searchable/filterable/paginated feeder directory, individual 5-chart feeder analytics, and multi-feeder comparison.
- `app/services/analytics_service.py` — Overview KPIs, coincident vs non-coincident peak analysis, verified feeder-master hierarchy aggregation (`substation` / `division` / `circle`) with reconciliation checks, and power purchase planning simulator.
- `app/services/anomaly_service.py` — Rule-based & statistical data-quality/anomaly monitoring (separating historical zero-rate, suspected outages, missing intervals, and IQR/residual demand drops & spikes).
- `app/services/model_eval_service.py` — Genuine validation WAPE, MAE, peak-hour WAPE, daily peak MAE, 7-day baseline comparison, regime breakdown, and transparent explainability.
- `app/services/report_service.py` — CSV, Excel (`.xlsx`), and PDF (`.pdf`) generation for 8 operational report types.

## Quickstart

### 1. Install dependencies
```powershell
pip install -r requirements.txt
```

### 2. Configure data & output paths
Copy `.env.example` to `.env` and set `S1_OUT_DIR` and `S1_DATA_DIR`:
```powershell
Copy-Item .env.example .env
```
If the forecast Parquet files are not yet present in `S1_OUT_DIR`, the API returns HTTP `503 data_unavailable` with missing-file details and the UI displays a clear setup screen (never silently substituting synthetic mock data).

### 3. Run the Flask platform
```powershell
python app/server.py
```
Open `http://127.0.0.1:5001`.

For production WSGI deployment:
```bash
gunicorn --workers 2 --threads 4 --timeout 120 --bind 0.0.0.0:5001 wsgi:app
```

### 4. Deploy on Render
1. Push this repository to GitHub (datasets, `.env`, `local_outputs/`, and `models/` are gitignored).
2. In the [Render Dashboard](https://dashboard.render.com/), click **New + → Blueprint** and select this repository — Render will automatically read `render.yaml`, `.python-version`, and `wsgi.py`.
3. Health checks run against `GET /api/health`.
4. To connect private forecast `.parquet` and model files on Render without committing them to Git, upgrade to a Starter plan, uncomment the `disk:` block in `render.yaml` (`mountPath: /var/data`), and set `S1_OUT_DIR=/var/data/local_outputs`, `S1_DATA_DIR=/var/data/statement_1`, and `S1_MODELS_DIR=/var/data/models`.

## REST API Reference

| Endpoint | Method | Description |
|---|---|---|
| `/api/dashboard/overview` | GET | Overview KPIs, coincident peak, top-5 watchlists, pipeline status |
| `/api/feeders` | GET | Paginated, searchable, sortable feeder list (`search`, `circle`, `division`, `substation`, `sort_by`, `sort_dir`, `page`, `page_size`) |
| `/api/feeders/<meter_code>` | GET | Individual feeder metadata, 5 chart profiles, accuracy, uncertainty, explainability |
| `/api/feeders/compare` | GET | Multi-feeder comparison (`meters=M1,M2,M3`) |
| `/api/forecast` | GET | 15-min / hourly / daily forecasts (`meter_code`, `start_time`, `end_time`, `forecast_horizon`, `forecast_type`, `page`, `page_size`) |
| `/api/forecast/monthly` | GET | Full-month recursive Oct 2026 daily summary |
| `/api/forecast/uncertainty` | GET | P10/P50/P90 width, diurnal profile, empirical coverage |
| `/api/analytics/peak` | GET | Coincident vs non-coincident peaks, 18–22h distribution, top 10 feeders |
| `/api/analytics/aggregation` | GET | Verified feeder-master aggregation (`level=substation|division|circle`) with reconciliation |
| `/api/analytics/planning` | GET/POST | Power purchase supply-vs-demand planning simulator |
| `/api/anomalies` | GET | Categorized anomaly & data quality flags (`category`, `severity`, `search`, `page`) |
| `/api/model/performance` | GET | Genuine validation WAPE, MAE, peak WAPE, baseline comparison, regime breakdown |
| `/api/reports/{csv,excel,pdf}` | GET | Downloadable reports (`report_type=daily|monthly|feeder|peak|substation|division|anomalies|model_performance`) |
| `/api/forecast/status` | GET | Model availability, file freshness, periods, missing files, cache stats |
| `/api/settings` | GET | Safe runtime configuration & data source diagnostics |

**Data Security:** Never commit `.parquet`, `.csv`, model weights, `.env`, or `local_outputs/` to GitHub.
