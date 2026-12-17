"""Model performance evaluation and explainability service.

Computes all validation metrics directly from actual vs predicted validation Parquet data.
Never hardcodes model accuracy scores or fabricates SHAP values.
"""

from __future__ import annotations

from typing import Any, Dict, List

import numpy as np
import pandas as pd

from app.config import AppConfig
from app.services.data_store import ForecastDataStore
from app.services.validation_service import DataUnavailableError


def _wape(y_true: np.ndarray, y_pred: np.ndarray) -> float | None:
    denom = float(np.sum(np.abs(y_true)))
    if denom <= 0:
        return None
    return round(float(np.sum(np.abs(y_true - y_pred)) / denom), 4)


def _mae(y_true: np.ndarray, y_pred: np.ndarray) -> float | None:
    if len(y_true) == 0:
        return None
    return round(float(np.mean(np.abs(y_true - y_pred))), 4)


class ModelEvalService:
    """Computes genuine validation metrics, regime comparisons, and feeder accuracy."""

    def __init__(self, store: ForecastDataStore) -> None:
        self.store = store

    def get_performance(self) -> Dict[str, Any]:
        return self.store.cache.get_or_compute("model_performance_v1", self._compute_performance)

    def _compute_performance(self) -> Dict[str, Any]:
        if not self.store.has_val_data():
            if self.store.has_test_data():
                st = self.store.status()
                test_p = st["available_periods"]["monthly_recursive_test"]
                return {
                    "validation_available": False,
                    "message": (
                        "Test predictions (Trinode-AI_S1_predictions.parquet) are connected, but "
                        "validation actuals (dashboard_val_forecasts.parquet) were not found in S1_OUT_DIR. "
                        "Run ml/03_train_v2.py or ml/04_train_v3.py to generate validation accuracy metrics."
                    ),
                    "validation_rows": 0,
                    "feeders_evaluated": test_p.get("feeders", 0),
                    "period": {"start": test_p.get("start"), "end": test_p.get("end")},
                    "metrics": {
                        "wape": None, "mae": None, "peak_hour_wape": None, "peak_hour_mae": None,
                        "daily_peak_mae": None, "baseline_wape": None, "baseline_mae": None,
                        "improvement_over_baseline_pct": None, "p10_p90_empirical_coverage_pct": None,
                    },
                    "model_comparison": [],
                    "regime_breakdown": [],
                    "best_feeders": [],
                    "worst_feeders": [],
                    "error_distribution": [],
                    "explainability_notes": [
                        "50/50 LightGBM (regression_l1) + CatBoost GPU (MAE) ensemble at 15-minute resolution.",
                        "Validation accuracy metrics require observed actuals in dashboard_val_forecasts.parquet.",
                    ],
                }
            self.store.require_val_data()

        df = self.store.load_val_df(
            columns=["METER_CODE", "INTERVAL_END_TIME", "actual_kwh", "pred_p50", "pred_p10", "pred_p90", "zero_rate"]
        )
        df = df[df["actual_kwh"].notna() & df["pred_p50"].notna()].copy()
        if df.empty:
            raise DataUnavailableError("Validation Parquet contains no non-null actual vs predicted rows.")

        y_true = df["actual_kwh"].to_numpy(dtype=float)
        y_pred = df["pred_p50"].to_numpy(dtype=float)
        ts = pd.to_datetime(df["INTERVAL_END_TIME"])
        df["hour"] = ts.dt.hour
        df["dow"] = ts.dt.dayofweek
        df["month"] = ts.dt.month
        df["date_str"] = ts.dt.strftime("%Y-%m-%d")

        overall_wape = _wape(y_true, y_pred)
        overall_mae = _mae(y_true, y_pred)

        # Peak-hour (18:00 - 22:00) WAPE & MAE
        peak_mask = (df["hour"] >= 18) & (df["hour"] <= 22)
        peak_wape = _wape(y_true[peak_mask], y_pred[peak_mask])
        peak_mae = _mae(y_true[peak_mask], y_pred[peak_mask])

        # Daily coincident peak MAE
        coincident = df.groupby("INTERVAL_END_TIME", as_index=False).agg(
            actual=("actual_kwh", "sum"),
            pred=("pred_p50", "sum"),
        )
        coincident["date"] = coincident["INTERVAL_END_TIME"].dt.strftime("%Y-%m-%d")
        daily_peaks = coincident.groupby("date", as_index=False).agg(
            actual_peak=("actual", "max"),
            pred_peak=("pred", "max"),
        )
        daily_peak_mae = _mae(
            daily_peaks["actual_peak"].to_numpy(dtype=float),
            daily_peaks["pred_peak"].to_numpy(dtype=float),
        )

        # Genuine 7-day lag seasonal baseline computed directly on validation actuals
        df_sorted = df.sort_values(["METER_CODE", "INTERVAL_END_TIME"]).copy()
        df_sorted["lag_7d_actual"] = df_sorted.groupby("METER_CODE")["actual_kwh"].shift(96 * 7)
        base_valid = df_sorted[df_sorted["lag_7d_actual"].notna()]
        computed_baseline_wape = (
            _wape(
                base_valid["actual_kwh"].to_numpy(dtype=float),
                base_valid["lag_7d_actual"].to_numpy(dtype=float),
            )
            if not base_valid.empty
            else None
        )
        computed_baseline_mae = (
            _mae(
                base_valid["actual_kwh"].to_numpy(dtype=float),
                base_valid["lag_7d_actual"].to_numpy(dtype=float),
            )
            if not base_valid.empty
            else None
        )

        # Merge optional external model_metrics.json (if training script exported LGBM/CatBoost splits)
        ext = self.store.load_external_metrics_json() or {}
        baseline_wape = computed_baseline_wape if computed_baseline_wape is not None else ext.get("baseline_7d_wape")
        improvement_pct = (
            round(((baseline_wape - overall_wape) / baseline_wape) * 100.0, 2)
            if (baseline_wape and overall_wape is not None and baseline_wape > 0)
            else None
        )

        # Model comparison table (only genuine computed or exported numbers — never fabricated)
        model_comparison: List[Dict[str, Any]] = [
            {
                "model": "50/50 LightGBM + CatBoost Ensemble (Active)",
                "wape": overall_wape,
                "mae": overall_mae,
                "peak_hour_wape": peak_wape,
                "source": "computed_from_validation_parquet",
            },
            {
                "model": "Weekly Seasonal Baseline (7-day lag)",
                "wape": baseline_wape,
                "mae": computed_baseline_mae if computed_baseline_mae is not None else ext.get("baseline_7d_mae"),
                "peak_hour_wape": ext.get("baseline_7d_peak_wape"),
                "source": "computed_from_validation_actuals" if computed_baseline_wape is not None else "unavailable_in_parquet",
            },
        ]
        if "lightgbm_wape" in ext:
            model_comparison.insert(
                1,
                {
                    "model": "LightGBM (regression_l1)",
                    "wape": ext.get("lightgbm_wape"),
                    "mae": ext.get("lightgbm_mae"),
                    "peak_hour_wape": ext.get("lightgbm_peak_wape"),
                    "source": "model_metrics.json",
                },
            )
        if "catboost_wape" in ext:
            model_comparison.insert(
                2,
                {
                    "model": "CatBoost GPU (MAE)",
                    "wape": ext.get("catboost_wape"),
                    "mae": ext.get("catboost_mae"),
                    "peak_hour_wape": ext.get("catboost_peak_wape"),
                    "source": "model_metrics.json",
                },
            )

        # Regime breakdown
        is_weekend = df["dow"].isin([5, 6])
        is_holiday = df["date_str"].isin(AppConfig.ODISHA_HOLIDAYS)
        is_monsoon = df["month"].isin([6, 7, 8, 9])
        is_high_zero = df["zero_rate"] > 0.20 if "zero_rate" in df.columns else pd.Series(False, index=df.index)
        is_normal = (~is_weekend) & (~is_holiday)

        def _regime(name: str, mask: pd.Series) -> Dict[str, Any]:
            n = int(mask.sum())
            if n == 0:
                return {"regime": name, "rows": 0, "wape": None, "mae": None}
            return {
                "regime": name,
                "rows": n,
                "wape": _wape(y_true[mask.values], y_pred[mask.values]),
                "mae": _mae(y_true[mask.values], y_pred[mask.values]),
            }

        regimes = [
            _regime("Normal Weekdays", is_normal),
            _regime("Weekends (Sat–Sun)", is_weekend),
            _regime("Odisha Festival / Holiday Days", is_holiday),
            _regime("Monsoon Months (Jun–Sep)", is_monsoon),
            _regime("Evening Peak Hours (18:00–22:00)", peak_mask),
            _regime("High Zero-Rate Feeders (>20%)", is_high_zero),
        ]

        # Feeder-wise performance
        df["abs_err"] = (df["actual_kwh"] - df["pred_p50"]).abs()
        df["abs_actual"] = df["actual_kwh"].abs()
        f_agg = df.groupby("METER_CODE", as_index=False).agg(
            sum_abs_err=("abs_err", "sum"),
            sum_abs_actual=("abs_actual", "sum"),
            mae=("abs_err", "mean"),
            avg_actual=("actual_kwh", "mean"),
            rows=("actual_kwh", "count"),
        )
        f_agg = f_agg[f_agg["sum_abs_actual"] > 1.0].copy()
        f_agg["wape"] = f_agg["sum_abs_err"] / f_agg["sum_abs_actual"]
        f_sorted = f_agg.sort_values("wape", ascending=True)

        def _pack_feeders(sub: pd.DataFrame) -> List[Dict[str, Any]]:
            return [
                {
                    "meter_code": str(r.METER_CODE),
                    "wape": round(float(r.wape), 4),
                    "mae": round(float(r.mae), 4),
                    "avg_actual_kwh": round(float(r.avg_actual), 3),
                    "rows": int(r.rows),
                }
                for r in sub.itertuples(index=False)
            ]

        # Error distribution histogram (signed error actual - pred)
        signed_err = y_true - y_pred
        p02, p98 = np.percentile(signed_err, [2, 98])
        if p98 <= p02:
            p02, p98 = float(signed_err.min()), float(signed_err.max()) + 1e-3
        counts, edges = np.histogram(np.clip(signed_err, p02, p98), bins=16)
        error_hist = [
            {
                "bin_label": f"{edges[i]:.2f} to {edges[i+1]:.2f}",
                "count": int(counts[i]),
            }
            for i in range(len(counts))
        ]

        # Empirical P10-P90 coverage
        p10_p90_coverage = None
        if {"pred_p10", "pred_p90"}.issubset(df.columns):
            cov = ((df["actual_kwh"] >= df["pred_p10"]) & (df["actual_kwh"] <= df["pred_p90"])).mean()
            p10_p90_coverage = round(float(cov * 100.0), 2)

        return {
            "validation_available": True,
            "validation_rows": int(len(df)),
            "feeders_evaluated": int(df["METER_CODE"].nunique()),
            "period": {
                "start": ts.min().strftime("%Y-%m-%d %H:%M:%S"),
                "end": ts.max().strftime("%Y-%m-%d %H:%M:%S"),
            },
            "metrics": {
                "wape": overall_wape,
                "mae": overall_mae,
                "peak_hour_wape": peak_wape,
                "peak_hour_mae": peak_mae,
                "daily_peak_mae": daily_peak_mae,
                "baseline_wape": baseline_wape,
                "baseline_mae": computed_baseline_mae,
                "improvement_over_baseline_pct": improvement_pct,
                "p10_p90_empirical_coverage_pct": p10_p90_coverage,
            },
            "model_comparison": model_comparison,
            "regime_breakdown": regimes,
            "best_feeders": _pack_feeders(f_sorted.head(10)),
            "worst_feeders": _pack_feeders(f_sorted.tail(10).sort_values("wape", ascending=False)),
            "error_distribution": error_hist,
            "explainability_notes": [
                "Per-slot feeder historical averages (`meter_slot_mean`, `meter_dow_hour_mean`) anchor each feeder's diurnal load curve.",
                "Multi-week same-slot lags (`lag_7d`, `lag_14d`, `lag_21d`, `lag_28d`, `slot_4w_mean`) capture weekly periodicity and gradual seasonal drift.",
                "Yesterday's load and 30-minute ramp (`lag_1d`, `lag_1d_m15`, `lag_1d_m30`, `lag_1d_slope`) adjust for recent operational shifts while strictly enforcing day-ahead (t >= 24h) compliance.",
                "Optional Odisha hourly weather (`temp_c`, `humidity`, `apparent_temp_c`, `precip_mm`) and Odisha festival indicators capture cooling-load and holiday shifts.",
                "Note: Feature attributions above reflect the engineered model structure in ml/04_train_v3.py; per-prediction SHAP values are not fabricated.",
            ],
        }
