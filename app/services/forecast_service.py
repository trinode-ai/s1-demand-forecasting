"""Forecasting service for 15-minute, day-ahead, monthly recursive, and uncertainty views."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

from app.services.data_store import ForecastDataStore
from app.services.validation_service import DataUnavailableError, ValidationError


class ForecastService:
    """Exposes 15-minute, hourly, and daily forecasts with calibrated uncertainty bounds."""

    def __init__(self, store: ForecastDataStore) -> None:
        self.store = store

    def _attach_test_bounds(self, df: pd.DataFrame) -> tuple[pd.DataFrame, str, str]:
        """Attach prediction intervals to October recursive test forecasts.

        Priority:
        1. Explicit trained quantile predictions parquet ({TEAM_ID}_S1_quantiles.parquet)
        2. Empirically calibrated hourly residual ratios from validation data (widening modestly with horizon)
        3. Explicitly labeled approximate heuristic estimate (±15%)
        """
        df = df.copy()
        df["pred_kwh"] = pd.to_numeric(df["pred_kwh_import"], errors="coerce").fillna(0.0).clip(lower=0.0)

        if self.store.test_quantiles_path.exists():
            meters = df["METER_CODE"].unique().tolist()
            qdf = self.store.load_test_quantiles_df(meter_codes=meters)
            if not qdf.empty and {"pred_p10", "pred_p90"}.issubset(qdf.columns):
                merged = df.merge(
                    qdf[["METER_CODE", "INTERVAL_END_TIME", "pred_p10", "pred_p90"]],
                    on=["METER_CODE", "INTERVAL_END_TIME"],
                    how="left",
                )
                merged["lower_bound"] = merged["pred_p10"].fillna(merged["pred_kwh"] * 0.85).clip(lower=0.0)
                merged["upper_bound"] = merged["pred_p90"].fillna(merged["pred_kwh"] * 1.15).clip(lower=merged["pred_kwh"])
                return (
                    merged,
                    "trained_quantile_p10_p90",
                    "Trained LightGBM P10/P90 quantile prediction intervals.",
                )

        cal = self.store.get_calibrated_interval_ratios()
        ts = pd.to_datetime(df["INTERVAL_END_TIME"])
        hours = ts.dt.hour
        min_date = ts.min().normalize() if not ts.empty else None
        # Horizon growth factor for recursive multi-day forecasts (up to +10% wider by day 30)
        if min_date is not None:
            horizon_days = (ts.dt.normalize() - min_date).dt.days.clip(lower=0, upper=31)
            widening = 1.0 + 0.003 * horizon_days
        else:
            widening = pd.Series(1.0, index=df.index)

        if cal["calibrated"] and cal["hourly_ratios"]:
            low_r = hours.map(lambda h: cal["hourly_ratios"].get(int(h), {}).get("low", cal["global_low_ratio"]))
            high_r = hours.map(lambda h: cal["hourly_ratios"].get(int(h), {}).get("high", cal["global_high_ratio"]))
            # Widen distance from 1.0 modestly with recursive horizon
            adj_low = (1.0 - (1.0 - low_r) * widening).clip(lower=0.25, upper=0.98)
            adj_high = (1.0 + (high_r - 1.0) * widening).clip(lower=1.02, upper=2.50)
            df["lower_bound"] = (df["pred_kwh"] * adj_low).clip(lower=0.0)
            df["upper_bound"] = np.maximum(df["pred_kwh"], df["pred_kwh"] * adj_high)
            return df, cal["method"], cal["description"]

        df["lower_bound"] = (df["pred_kwh"] * 0.85).clip(lower=0.0)
        df["upper_bound"] = (df["pred_kwh"] * 1.15).clip(lower=df["pred_kwh"])
        return df, cal["method"], cal["description"]

    def _resolve_forecast_source(self, forecast_type: str) -> str:
        ft = forecast_type.lower()
        if ft in {"day_ahead", "val", "validation"}:
            self.store.require_val_data()
            return "day_ahead"
        if ft in {"monthly_recursive", "monthly", "recursive", "test"}:
            self.store.require_test_data()
            return "monthly_recursive"
        # auto: prefer day_ahead if available, else monthly_recursive
        if self.store.has_val_data():
            return "day_ahead"
        if self.store.has_test_data():
            return "monthly_recursive"
        self.store.require_any_data()
        return "day_ahead"

    def get_forecast(
        self,
        meter_code: Optional[str] = None,
        start_time: Optional[datetime] = None,
        end_time: Optional[datetime] = None,
        forecast_horizon: str = "15min",
        forecast_type: str = "auto",
        days: Optional[int] = None,
        page: int = 1,
        page_size: int = 96,
        search: Optional[str] = None,
        sort_by: str = "timestamp",
        sort_dir: str = "asc",
    ) -> Dict[str, Any]:
        """Return 15-minute, hourly, or daily forecast series & paginated table."""
        resolved_type = self._resolve_forecast_source(forecast_type)
        is_all = not meter_code or meter_code.upper() == "ALL"
        meter_filter = None if is_all else [meter_code]

        if resolved_type == "day_ahead":
            df = self.store.load_val_df(
                meter_codes=meter_filter,
                start_time=start_time,
                end_time=end_time,
                columns=["METER_CODE", "INTERVAL_END_TIME", "actual_kwh", "pred_p50", "pred_p10", "pred_p90"],
            )
            if df.empty:
                return self._empty_forecast_response(resolved_type, forecast_horizon, meter_code)
            df = df.rename(
                columns={
                    "pred_p50": "pred_kwh",
                    "pred_p10": "lower_bound",
                    "pred_p90": "upper_bound",
                }
            )
            interval_method = "trained_quantile_p10_p90"
            interval_note = "Trained LightGBM quantile regression bounds (P10 lower, P90 upper) from 03_train_v2.py."
            horizon_label = "Day-Ahead (t >= 24h lags, Aug–Sep 2026 Validation)"
        else:
            df = self.store.load_test_df(
                meter_codes=meter_filter,
                start_time=start_time,
                end_time=end_time,
                columns=["METER_CODE", "INTERVAL_END_TIME", "pred_kwh_import"],
            )
            if df.empty:
                return self._empty_forecast_response(resolved_type, forecast_horizon, meter_code)
            df, interval_method, interval_note = self._attach_test_bounds(df)
            df["actual_kwh"] = np.nan
            horizon_label = "Monthly Recursive (recursive_month_predict, Oct 2026 Schedule)"

        if search:
            q = search.strip().lower()
            df = df[df["METER_CODE"].astype(str).str.lower().str.contains(q, na=False)]
            if df.empty:
                return self._empty_forecast_response(resolved_type, forecast_horizon, meter_code)

        # Apply default window if no explicit start/end given
        ts_min = df["INTERVAL_END_TIME"].min()
        ts_max = df["INTERVAL_END_TIME"].max()
        if start_time is None and end_time is None and days is not None:
            cutoff = ts_min + timedelta(days=days)
            df = df[df["INTERVAL_END_TIME"] < cutoff]

        # Build chart series (aggregated across selected feeders if ALL, and resampled by horizon)
        series_df = self._aggregate_series(df, forecast_horizon)

        # Build paginated table rows (always at requested granularity, preserving meter_code when single or 15min)
        table_df = df if forecast_horizon == "15min" else series_df
        if forecast_horizon == "15min":
            sort_map = {
                "timestamp": "INTERVAL_END_TIME",
                "meter_code": "METER_CODE",
                "predicted_kwh": "pred_kwh",
                "lower_bound": "lower_bound",
                "upper_bound": "upper_bound",
            }
            sort_col = sort_map.get(sort_by, "INTERVAL_END_TIME")
            table_df = table_df.sort_values(sort_col, ascending=(sort_dir == "asc"))
        else:
            table_df = table_df.sort_values("INTERVAL_END_TIME", ascending=(sort_dir == "asc"))

        total_rows = int(len(table_df))
        offset = (page - 1) * page_size
        page_slice = table_df.iloc[offset : offset + page_size]

        records: List[Dict[str, Any]] = []
        for row in page_slice.itertuples(index=False):
            pred_kwh = float(getattr(row, "pred_kwh", 0.0) or 0.0)
            lower = float(getattr(row, "lower_bound", 0.0) or 0.0)
            upper = float(getattr(row, "upper_bound", pred_kwh) or pred_kwh)
            actual_raw = getattr(row, "actual_kwh", np.nan)
            actual_val = None if pd.isna(actual_raw) else round(float(actual_raw), 4)
            # Average power in kW: for 15-min interval kWh * 4; for hourly kWh * 1; for daily kWh / 24
            kw_factor = 4.0 if forecast_horizon == "15min" else (1.0 if forecast_horizon == "hourly" else (1.0 / 24.0))
            ts_val = getattr(row, "INTERVAL_END_TIME")
            ts_str = pd.Timestamp(ts_val).strftime("%Y-%m-%d %H:%M:%S")
            m_code = getattr(row, "METER_CODE", "ALL_FEEDERS")
            status_label = "recursive_forecast" if resolved_type == "monthly_recursive" else "day_ahead_validated"
            records.append({
                "meter_code": str(m_code),
                "timestamp": ts_str,
                "predicted_kwh": round(pred_kwh, 4),
                "avg_power_kw": round(pred_kwh * kw_factor, 4),
                "actual_kwh": actual_val,
                "lower_bound": round(lower, 4),
                "upper_bound": round(upper, 4),
                "interval_width_kwh": round(max(0.0, upper - lower), 4),
                "forecast_type": resolved_type,
                "forecast_status": status_label,
            })

        # Series arrays for plotting
        kw_factor = 4.0 if forecast_horizon == "15min" else (1.0 if forecast_horizon == "hourly" else (1.0 / 24.0))
        labels = [pd.Timestamp(t).strftime("%Y-%m-%d %H:%M") for t in series_df["INTERVAL_END_TIME"]]
        pred_list = [round(float(v), 4) for v in series_df["pred_kwh"]]
        lower_list = [round(float(v), 4) for v in series_df["lower_bound"]]
        upper_list = [round(float(v), 4) for v in series_df["upper_bound"]]
        actual_list = [
            None if pd.isna(v) else round(float(v), 4) for v in series_df["actual_kwh"]
        ]
        power_kw_list = [round(v * kw_factor, 4) for v in pred_list]

        peak_idx = int(np.argmax(pred_list)) if pred_list else -1
        summary = {
            "total_predicted_kwh": round(float(series_df["pred_kwh"].sum()), 2),
            "total_predicted_mwh": round(float(series_df["pred_kwh"].sum()) / 1000.0, 3),
            "avg_interval_kwh": round(float(series_df["pred_kwh"].mean()), 4) if not series_df.empty else 0.0,
            "peak_predicted_kwh": pred_list[peak_idx] if peak_idx >= 0 else 0.0,
            "peak_avg_power_kw": power_kw_list[peak_idx] if peak_idx >= 0 else 0.0,
            "peak_timestamp": labels[peak_idx] if peak_idx >= 0 else None,
            "avg_interval_width_kwh": round(
                float((series_df["upper_bound"] - series_df["lower_bound"]).mean()), 4
            ) if not series_df.empty else 0.0,
            "available_start": pd.Timestamp(ts_min).strftime("%Y-%m-%d %H:%M:%S") if pd.notna(ts_min) else None,
            "available_end": pd.Timestamp(ts_max).strftime("%Y-%m-%d %H:%M:%S") if pd.notna(ts_max) else None,
        }

        return {
            "meter_code": "ALL" if is_all else meter_code,
            "forecast_type": resolved_type,
            "forecast_horizon": forecast_horizon,
            "horizon_label": horizon_label,
            "interval_method": interval_method,
            "interval_note": interval_note,
            "units": {
                "energy": "kWh per interval" if forecast_horizon == "15min" else f"kWh per {forecast_horizon}",
                "power": "kW (average power over interval; 15-min kW = kWh × 4)",
            },
            "summary": summary,
            "series": {
                "labels": labels,
                "actual": actual_list,
                "predicted": pred_list,
                "power_kw": power_kw_list,
                "lower_bound": lower_list,
                "upper_bound": upper_list,
            },
            "pagination": {
                "page": page,
                "page_size": page_size,
                "total_rows": total_rows,
                "total_pages": max(1, (total_rows + page_size - 1) // page_size),
            },
            "rows": records,
        }

    def _aggregate_series(self, df: pd.DataFrame, horizon: str) -> pd.DataFrame:
        work = df[["INTERVAL_END_TIME", "actual_kwh", "pred_kwh", "lower_bound", "upper_bound"]].copy()
        if horizon == "hourly":
            work["INTERVAL_END_TIME"] = work["INTERVAL_END_TIME"].dt.floor("h")
        elif horizon == "daily":
            work["INTERVAL_END_TIME"] = work["INTERVAL_END_TIME"].dt.floor("D")

        has_actual = work["actual_kwh"].notna().any()
        grouped = (
            work.groupby("INTERVAL_END_TIME", as_index=False)
            .agg(
                pred_kwh=("pred_kwh", "sum"),
                lower_bound=("lower_bound", "sum"),
                upper_bound=("upper_bound", "sum"),
                actual_kwh=("actual_kwh", "sum"),
            )
            .sort_values("INTERVAL_END_TIME")
        )
        if not has_actual:
            grouped["actual_kwh"] = np.nan
        return grouped

    def _empty_forecast_response(
        self, forecast_type: str, forecast_horizon: str, meter_code: Optional[str]
    ) -> Dict[str, Any]:
        return {
            "meter_code": meter_code or "ALL",
            "forecast_type": forecast_type,
            "forecast_horizon": forecast_horizon,
            "horizon_label": "No records matched the selected filter window",
            "interval_method": "unavailable",
            "interval_note": "No forecast rows matched the requested feeder and time window.",
            "units": {"energy": "kWh", "power": "kW"},
            "summary": {},
            "series": {"labels": [], "actual": [], "predicted": [], "power_kw": [], "lower_bound": [], "upper_bound": []},
            "pagination": {"page": 1, "page_size": 96, "total_rows": 0, "total_pages": 1},
            "rows": [],
        }

    def get_monthly_summary(self, meter_code: Optional[str] = None) -> Dict[str, Any]:
        """Daily breakdown of the full-month recursive October 2026 forecast."""
        self.store.require_test_data()
        is_all = not meter_code or meter_code.upper() == "ALL"
        cache_key = f"monthly_summary:{'ALL' if is_all else meter_code}"

        def _compute() -> Dict[str, Any]:
            df = self.store.load_test_df(
                meter_codes=None if is_all else [meter_code],
                columns=["METER_CODE", "INTERVAL_END_TIME", "pred_kwh_import"],
            )
            if df.empty:
                raise ValidationError(f"No monthly recursive forecast data found for feeder '{meter_code}'.", field="meter_code", status_code=404)

            df, interval_method, interval_note = self._attach_test_bounds(df)
            # First sum across feeders per 15-min slot if ALL so daily peak is coincident!
            slot_df = (
                df.groupby("INTERVAL_END_TIME", as_index=False)
                .agg(
                    pred_kwh=("pred_kwh", "sum"),
                    lower_bound=("lower_bound", "sum"),
                    upper_bound=("upper_bound", "sum"),
                )
                .sort_values("INTERVAL_END_TIME")
            )
            slot_df["date"] = slot_df["INTERVAL_END_TIME"].dt.strftime("%Y-%m-%d")
            daily = (
                slot_df.groupby("date", as_index=False)
                .agg(
                    total_kwh=("pred_kwh", "sum"),
                    avg_interval_kwh=("pred_kwh", "mean"),
                    max_interval_kwh=("pred_kwh", "max"),
                    std_interval_kwh=("pred_kwh", "std"),
                    lower_total_kwh=("lower_bound", "sum"),
                    upper_total_kwh=("upper_bound", "sum"),
                    intervals=("pred_kwh", "count"),
                )
                .sort_values("date")
            )
            daily["std_interval_kwh"] = daily["std_interval_kwh"].fillna(0.0)
            peak_row = daily.loc[daily["total_kwh"].idxmax()]
            total_energy_kwh = float(daily["total_kwh"].sum())

            return {
                "meter_code": "ALL" if is_all else meter_code,
                "forecast_type": "monthly_recursive",
                "methodology": (
                    "Full-month recursive forecast via recursive_month_predict (Oct 2026). "
                    "Day 1 uses observed Sep 2026 lags; Days 2–31 recursively feed prior predicted values "
                    "into lag_1d, lag_2d, lag_7d, lag_14d, lag_21d, and lag_28d."
                ),
                "interval_method": interval_method,
                "interval_note": interval_note,
                "summary": {
                    "days_forecasted": int(len(daily)),
                    "total_energy_kwh": round(total_energy_kwh, 2),
                    "total_energy_mwh": round(total_energy_kwh / 1000.0, 3),
                    "avg_daily_kwh": round(float(daily["total_kwh"].mean()), 2),
                    "highest_demand_date": str(peak_row["date"]),
                    "highest_daily_kwh": round(float(peak_row["total_kwh"]), 2),
                    "max_15min_kwh": round(float(daily["max_interval_kwh"].max()), 4),
                    "max_avg_power_kw": round(float(daily["max_interval_kwh"].max()) * 4.0, 3),
                    "daily_variability_cv_pct": round(
                        float(daily["total_kwh"].std() / daily["total_kwh"].mean() * 100.0)
                        if daily["total_kwh"].mean() > 0 else 0.0,
                        2,
                    ),
                },
                "daily_series": [
                    {
                        "date": str(r.date),
                        "total_kwh": round(float(r.total_kwh), 2),
                        "avg_interval_kwh": round(float(r.avg_interval_kwh), 4),
                        "max_interval_kwh": round(float(r.max_interval_kwh), 4),
                        "max_power_kw": round(float(r.max_interval_kwh) * 4.0, 3),
                        "std_interval_kwh": round(float(r.std_interval_kwh), 4),
                        "lower_total_kwh": round(float(r.lower_total_kwh), 2),
                        "upper_total_kwh": round(float(r.upper_total_kwh), 2),
                        "intervals": int(r.intervals),
                        "source": "recursive_forecast",
                    }
                    for r in daily.itertuples(index=False)
                ],
            }

        return self.store.cache.get_or_compute(cache_key, _compute)

    def get_uncertainty_summary(self, forecast_type: str = "auto") -> Dict[str, Any]:
        """Feeder-wise and overall prediction interval width and coverage diagnostics."""
        resolved = self._resolve_forecast_source(forecast_type)
        cache_key = f"uncertainty_summary:{resolved}"

        def _compute() -> Dict[str, Any]:
            if resolved == "day_ahead":
                df = self.store.load_val_df(
                    columns=["METER_CODE", "INTERVAL_END_TIME", "actual_kwh", "pred_p50", "pred_p10", "pred_p90"]
                )
                if df.empty:
                    raise DataUnavailableError("Validation forecast data is empty.")
                df = df.rename(columns={"pred_p50": "pred_kwh", "pred_p10": "lower_bound", "pred_p90": "upper_bound"})
                method = "trained_quantile_p10_p90"
                note = (
                    "Trained LightGBM quantile regression prediction intervals (P10 lower, P90 upper). "
                    "Empirical coverage is measured directly against observed validation actuals."
                )
            else:
                df = self.store.load_test_df(columns=["METER_CODE", "INTERVAL_END_TIME", "pred_kwh_import"])
                if df.empty:
                    raise DataUnavailableError("Test forecast data is empty.")
                df, method, note = self._attach_test_bounds(df)
                df["actual_kwh"] = np.nan

            df["width"] = (df["upper_bound"] - df["lower_bound"]).clip(lower=0.0)
            df["rel_width"] = np.where(df["pred_kwh"] > 0.05, df["width"] / df["pred_kwh"], np.nan)
            has_actual = df["actual_kwh"].notna().any()
            if has_actual:
                df["in_interval"] = (
                    (df["actual_kwh"] >= df["lower_bound"]) & (df["actual_kwh"] <= df["upper_bound"])
                ).astype(float)
                overall_coverage = round(float(df["in_interval"].mean() * 100.0), 2)
            else:
                overall_coverage = None

            feeder_stats = (
                df.groupby("METER_CODE", as_index=False)
                .agg(
                    avg_pred_kwh=("pred_kwh", "mean"),
                    avg_p10_kwh=("lower_bound", "mean"),
                    avg_p90_kwh=("upper_bound", "mean"),
                    avg_width_kwh=("width", "mean"),
                    median_rel_width=("rel_width", "median"),
                )
                .sort_values("avg_width_kwh", ascending=False)
            )
            if has_actual:
                cov_by_feeder = df.groupby("METER_CODE")["in_interval"].mean() * 100.0
                feeder_stats["empirical_coverage_pct"] = feeder_stats["METER_CODE"].map(cov_by_feeder).round(2)
            else:
                feeder_stats["empirical_coverage_pct"] = None

            df["hour"] = df["INTERVAL_END_TIME"].dt.hour
            hourly = (
                df.groupby("hour", as_index=False)
                .agg(
                    avg_p10=("lower_bound", "mean"),
                    avg_p50=("pred_kwh", "mean"),
                    avg_p90=("upper_bound", "mean"),
                    avg_width=("width", "mean"),
                )
                .sort_values("hour")
            )

            return {
                "forecast_type": resolved,
                "interval_method": method,
                "interval_note": note,
                "is_statistically_calibrated": method in {"trained_quantile_p10_p90", "calibrated_empirical_residual_interval"},
                "summary": {
                    "avg_interval_width_kwh": round(float(df["width"].mean()), 4),
                    "median_relative_width_pct": round(float(df["rel_width"].median() * 100.0), 2)
                    if df["rel_width"].notna().any() else None,
                    "empirical_coverage_pct": overall_coverage,
                    "nominal_target_coverage_pct": 80.0,
                    "feeders_analyzed": int(len(feeder_stats)),
                },
                "hourly_profile": [
                    {
                        "hour": int(r.hour),
                        "avg_p10": round(float(r.avg_p10), 4),
                        "avg_p50": round(float(r.avg_p50), 4),
                        "avg_p90": round(float(r.avg_p90), 4),
                        "avg_width": round(float(r.avg_width), 4),
                    }
                    for r in hourly.itertuples(index=False)
                ],
                "top_uncertain_feeders": [
                    {
                        "meter_code": str(r.METER_CODE),
                        "avg_pred_kwh": round(float(r.avg_pred_kwh), 4),
                        "avg_p10_kwh": round(float(r.avg_p10_kwh), 4),
                        "avg_p90_kwh": round(float(r.avg_p90_kwh), 4),
                        "avg_width_kwh": round(float(r.avg_width_kwh), 4),
                        "median_rel_width_pct": round(float(r.median_rel_width * 100.0), 1)
                        if pd.notna(r.median_rel_width) else None,
                        "empirical_coverage_pct": None if pd.isna(r.empirical_coverage_pct) else float(r.empirical_coverage_pct),
                    }
                    for r in feeder_stats.head(30).itertuples(index=False)
                ],
            }

        return self.store.cache.get_or_compute(cache_key, _compute)

    # ------------------------------------------------------------------
    # Interactive Test Dataset Lookup (Single & Batch Input)
    # ------------------------------------------------------------------
    def lookup_test_single(
        self,
        meter_code: str,
        date_str: Optional[str] = None,
        time_str: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Look up exact test-dataset (Oct 2026) predictions for a user-supplied feeder, date, and optional 15-min time."""
        self.store.require_test_data()
        meter = meter_code.strip()
        if not meter:
            raise ValidationError("meter_code is required for test dataset lookup.", field="meter_code")

        df = self.store.load_test_df(
            meter_codes=[meter],
            columns=["METER_CODE", "INTERVAL_END_TIME", "pred_kwh_import"],
        )
        if df.empty:
            raise ValidationError(
                f"Feeder '{meter}' was not found in the test prediction dataset ({self.store.test_path.name}).",
                field="meter_code",
                status_code=404,
            )

        df, interval_method, interval_note = self._attach_test_bounds(df)
        df = df.sort_values("INTERVAL_END_TIME")
        df["date_str"] = df["INTERVAL_END_TIME"].dt.strftime("%Y-%m-%d")
        df["time_str"] = df["INTERVAL_END_TIME"].dt.strftime("%H:%M")

        available_dates = sorted(df["date_str"].unique().tolist())
        selected_date = date_str.strip() if date_str and date_str.strip() else available_dates[0]
        day_df = df[df["date_str"] == selected_date].copy()
        if day_df.empty:
            raise ValidationError(
                f"Date '{selected_date}' is not in the test dataset for '{meter}'. Available range: {available_dates[0]} to {available_dates[-1]}.",
                field="date",
                status_code=404,
            )

        matched_slot = None
        requested_time = time_str.strip()[:5] if time_str and time_str.strip() else None
        if requested_time:
            slot_match = day_df[day_df["time_str"] == requested_time]
            if not slot_match.empty:
                r = slot_match.iloc[0]
                matched_slot = {
                    "meter_code": meter,
                    "timestamp": pd.Timestamp(r["INTERVAL_END_TIME"]).strftime("%Y-%m-%d %H:%M:%S"),
                    "predicted_kwh": round(float(r["pred_kwh"]), 4),
                    "avg_power_kw": round(float(r["pred_kwh"]) * 4.0, 3),
                    "lower_bound": round(float(r["lower_bound"]), 4),
                    "upper_bound": round(float(r["upper_bound"]), 4),
                    "found": True,
                }
            else:
                matched_slot = {
                    "meter_code": meter,
                    "timestamp": f"{selected_date} {requested_time}:00",
                    "predicted_kwh": None,
                    "avg_power_kw": None,
                    "lower_bound": None,
                    "upper_bound": None,
                    "found": False,
                    "message": "Exact 15-minute slot not found (valid slots are :00, :15, :30, :45).",
                }

        peak_idx = int(day_df["pred_kwh"].idxmax())
        peak_row = day_df.loc[peak_idx]

        rows = [
            {
                "meter_code": meter,
                "timestamp": pd.Timestamp(r.INTERVAL_END_TIME).strftime("%Y-%m-%d %H:%M:%S"),
                "time": str(r.time_str),
                "predicted_kwh": round(float(r.pred_kwh), 4),
                "avg_power_kw": round(float(r.pred_kwh) * 4.0, 3),
                "lower_bound": round(float(r.lower_bound), 4),
                "upper_bound": round(float(r.upper_bound), 4),
                "is_requested": bool(requested_time and str(r.time_str) == requested_time),
            }
            for r in day_df.itertuples(index=False)
        ]

        return {
            "meter_code": meter,
            "selected_date": selected_date,
            "requested_time": requested_time,
            "available_dates": available_dates,
            "forecast_type": "monthly_recursive",
            "interval_method": interval_method,
            "interval_note": interval_note,
            "matched_slot": matched_slot,
            "day_summary": {
                "intervals": int(len(day_df)),
                "total_kwh": round(float(day_df["pred_kwh"].sum()), 3),
                "avg_15min_kwh": round(float(day_df["pred_kwh"].mean()), 4),
                "peak_15min_kwh": round(float(peak_row["pred_kwh"]), 4),
                "peak_power_kw": round(float(peak_row["pred_kwh"]) * 4.0, 3),
                "peak_time": pd.Timestamp(peak_row["INTERVAL_END_TIME"]).strftime("%H:%M"),
            },
            "series": {
                "labels": [r["time"] for r in rows],
                "actual": [None for _ in rows],
                "predicted": [r["predicted_kwh"] for r in rows],
                "power_kw": [r["avg_power_kw"] for r in rows],
                "lower_bound": [r["lower_bound"] for r in rows],
                "upper_bound": [r["upper_bound"] for r in rows],
            },
            "rows": rows,
        }

    def lookup_test_batch(self, queries: List[Dict[str, str]]) -> Dict[str, Any]:
        """Look up a batch of (meter_code, timestamp) pairs against the test prediction dataset."""
        self.store.require_test_data()
        if not queries:
            raise ValidationError("Provide at least one (meter_code, timestamp) query.", field="queries")
        if len(queries) > 500:
            raise ValidationError("Batch lookup is limited to 500 rows per request.", field="queries")

        normalized = []
        meters_needed = set()
        for idx, q in enumerate(queries):
            m = str(q.get("meter_code", "")).strip()
            ts_raw = str(q.get("timestamp", "")).strip()
            if not m or not ts_raw:
                normalized.append({"row_index": idx + 1, "meter_code": m, "timestamp": ts_raw, "ts_parsed": None})
                continue
            try:
                ts_parsed = pd.to_datetime(ts_raw)
                meters_needed.add(m)
                normalized.append({"row_index": idx + 1, "meter_code": m, "timestamp": ts_parsed.strftime("%Y-%m-%d %H:%M:%S"), "ts_parsed": ts_parsed})
            except Exception:
                normalized.append({"row_index": idx + 1, "meter_code": m, "timestamp": ts_raw, "ts_parsed": None})

        lookup_map: Dict[tuple[str, pd.Timestamp], Dict[str, float]] = {}
        interval_method = "unavailable"
        interval_note = ""
        if meters_needed:
            df = self.store.load_test_df(
                meter_codes=sorted(meters_needed),
                columns=["METER_CODE", "INTERVAL_END_TIME", "pred_kwh_import"],
            )
            if not df.empty:
                df, interval_method, interval_note = self._attach_test_bounds(df)
                for r in df.itertuples(index=False):
                    lookup_map[(str(r.METER_CODE), pd.Timestamp(r.INTERVAL_END_TIME))] = {
                        "pred_kwh": round(float(r.pred_kwh), 4),
                        "avg_power_kw": round(float(r.pred_kwh) * 4.0, 3),
                        "lower_bound": round(float(r.lower_bound), 4),
                        "upper_bound": round(float(r.upper_bound), 4),
                    }

        results = []
        matched_count = 0
        for item in normalized:
            hit = lookup_map.get((item["meter_code"], item["ts_parsed"])) if item["ts_parsed"] is not None else None
            if hit:
                matched_count += 1
                results.append({
                    "row_index": item["row_index"],
                    "meter_code": item["meter_code"],
                    "timestamp": item["timestamp"],
                    "matched": True,
                    "predicted_kwh": hit["pred_kwh"],
                    "avg_power_kw": hit["avg_power_kw"],
                    "lower_bound": hit["lower_bound"],
                    "upper_bound": hit["upper_bound"],
                })
            else:
                results.append({
                    "row_index": item["row_index"],
                    "meter_code": item["meter_code"],
                    "timestamp": item["timestamp"],
                    "matched": False,
                    "predicted_kwh": None,
                    "avg_power_kw": None,
                    "lower_bound": None,
                    "upper_bound": None,
                })

        return {
            "total_queries": len(results),
            "matched_count": matched_count,
            "unmatched_count": len(results) - matched_count,
            "interval_method": interval_method,
            "interval_note": interval_note,
            "results": results,
        }
