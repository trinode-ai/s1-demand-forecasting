# Trinode-AI — Problem 1: Energy Demand Forecasting (`S1`)

## Structure
- `ml/` — Data pipeline, baselines, and LightGBM + quantile models (reads from `D:\OIE\statement_1` outside git).
- `app/` — Flask operator dashboard (Satyabrata & Trupti).

## Quickstart
```powershell
pip install -r requirements.txt
python ml/01_baseline_eval.py
python ml/02_train_lgbm.py
```

**Data Security:** Never commit `.parquet`, `.csv`, model weights, or `local_outputs/` to GitHub.
