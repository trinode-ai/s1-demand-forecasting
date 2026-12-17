"""Feeder intelligence service: searchable directory, individual deep-dive, and comparison."""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence

import numpy as np
import pandas as pd

from app.services.data_store import ForecastDataStore
from app.services.validation_service import ValidationError


class FeederService:
    """Provides feeder-level metadata, profiles, comparisons, and pagination."""

    def __init__(self, store: ForecastDataStore) -> None:
        self.store = store

    def _build_feeder_summary_df(self) -> pd.DataFrame:
        """Cached per-feeder summary table combining validation/test forecasts + feeder master."""

        def _compute() -> pd.DataFrame:
            self.store.require_any_data()
            master = self.store.load_feeder_master()

            if self.store.has_val_data():
                df = self.store.load_val_df(
                    columns=[
                        "METER_CODE",
                        "INTERVAL_END_TIME",
                        "actual_kwh",
                        "pred_p50",
                        "pred_p10",
                        "pred_p90",
                        "zero_rate",
                    ]
                )
                df["abs_err"] = (df["actual_kwh"] - df["pred_p50"]).abs()
                df["abs_actual"] = df["actual_kwh"].abs()
                df["width"] = (df["pred_p90"] - df["pred_p10"]).clip(lower=0.0)
                df["date"] = df["INTERVAL_END_TIME"].dt.date

                daily_tot = df.groupby(["METER_CODE", "date"], as_index=False)["pred_p50"].sum()
                daily_avg = daily_tot.groupby("METER_CODE")["pred_p50"].mean()

                agg = df.groupby("METER_CODE", as_index=False).agg(
                    avg_kwh=("actual_kwh", "mean"),
                    avg_pred_kwh=("pred_p50", "mean"),
                    peak_pred_kwh=("pred_p50", "max"),
                    peak_actual_kwh=("actual_kwh", "max"),
                    std_kwh=("pred_p50", "std"),
                    total_pred_kwh=("pred_p50", "sum"),
                    zero_rate=("zero_rate", "max"),
                    avg_interval_width=("width", "mean"),
                    sum_abs_err=("abs_err", "sum"),
                    sum_abs_actual=("abs_actual", "sum"),
                    n_intervals=("pred_p50", "count"),
                )
                agg["daily_avg_kwh"] = agg["METER_CODE"].map(daily_avg).fillna(0.0)
                agg["feeder_wape"] = np.where(
                    agg["sum_abs_actual"] > 0,
                    agg["sum_abs_err"] / agg["sum_abs_actual"],
                    np.nan,
                )
                agg["std_kwh"] = agg["std_kwh"].fillna(0.0)
                agg["zero_rate"] = agg["zero_rate"].fillna(0.0)
                agg["variability_cv"] = np.where(
                    agg["avg_pred_kwh"] > 0.01, agg["std_kwh"] / agg["avg_pred_kwh"], 0.0
                )
            else:
                df = self.store.load_test_df(
                    columns=["METER_CODE", "INTERVAL_END_TIME", "pred_kwh_import"]
                )
                df["pred_p50"] = pd.to_numeric(df["pred_kwh_import"], errors="coerce").fillna(0.0)
                df["date"] = df["INTERVAL_END_TIME"].dt.date
                daily_tot = df.groupby(["METER_CODE", "date"], as_index=False)["pred_p50"].sum()
                daily_avg = daily_tot.groupby("METER_CODE")["pred_p50"].mean()

                agg = df.groupby("METER_CODE", as_index=False).agg(
                    avg_pred_kwh=("pred_p50", "mean"),
                    peak_pred_kwh=("pred_p50", "max"),
                    std_kwh=("pred_p50", "std"),
                    total_pred_kwh=("pred_p50", "sum"),
                    zero_rate=("pred_p50", lambda s: float((s <= 0.0001).mean())),
                    n_intervals=("pred_p50", "count"),
                )
                agg["avg_kwh"] = agg["avg_pred_kwh"]
                agg["peak_actual_kwh"] = np.nan
                agg["daily_avg_kwh"] = agg["METER_CODE"].map(daily_avg).fillna(0.0)
                agg["avg_interval_width"] = agg["avg_pred_kwh"] * 0.30
                agg["feeder_wape"] = np.nan
                agg["std_kwh"] = agg["std_kwh"].fillna(0.0)
                agg["zero_rate"] = agg["zero_rate"].fillna(0.0)
                agg["variability_cv"] = np.where(
                    agg["avg_pred_kwh"] > 0.01, agg["std_kwh"] / agg["avg_pred_kwh"], 0.0
                )

            agg["METER_CODE"] = agg["METER_CODE"].astype(str)
            if not master.empty:
                merged = agg.merge(master, on="METER_CODE", how="left")
            else:
                merged = agg.copy()
                merged["circle"] = "Unmapped"
                merged["division"] = "Unmapped"
                merged["substation"] = "Unmapped"
                merged["feeder_name"] = merged["METER_CODE"]
                merged["multiplying_factor"] = np.nan

            for col in ("circle", "division", "substation"):
                merged[col] = merged[col].fillna("Unmapped").replace("", "Unmapped")
            merged["feeder_name"] = merged["feeder_name"].fillna(merged["METER_CODE"])
            return merged

        return self.store.cache.get_or_compute("feeder_summary_df", _compute)

    def get_filter_options(self) -> Dict[str, List[str]]:
        df = self._build_feeder_summary_df()
        return {
            "circles": sorted(c for c in df["circle"].dropna().unique().tolist() if c),
            "divisions": sorted(d for d in df["division"].dropna().unique().tolist() if d),
            "substations": sorted(s for s in df["substation"].dropna().unique().tolist() if s),
        }

    def list_feeders(
        self,
        search: Optional[str] = None,
        circle: Optional[str] = None,
        division: Optional[str] = None,
        substation: Optional[str] = None,
        sort_by: str = "peak_pred_kwh",
        sort_dir: str = "desc",
        page: int = 1,
        page_size: int = 50,
    ) -> Dict[str, Any]:
        df = self._build_feeder_summary_df()
        filtered = df

        if search:
            q = search.strip().lower()
            filtered = filtered[
                filtered["METER_CODE"].str.lower().str.contains(q, na=False)
                | filtered["feeder_name"].str.lower().str.contains(q, na=False)
                | filtered["substation"].str.lower().str.contains(q, na=False)
            ]
        if circle:
            filtered = filtered[filtered["circle"].str.lower() == circle.strip().lower()]
        if division:
            filtered = filtered[filtered["division"].str.lower() == division.strip().lower()]
        if substation:
            filtered = filtered[filtered["substation"].str.lower() == substation.strip().lower()]

        sort_map = {
            "meter_code": "METER_CODE",
            "avg_kwh": "avg_kwh",
            "daily_avg_kwh": "daily_avg_kwh",
            "peak_pred_kwh": "peak_pred_kwh",
            "zero_rate": "zero_rate",
            "feeder_wape": "feeder_wape",
            "variability_cv": "variability_cv",
            "circle": "circle",
            "division": "division",
            "substation": "substation",
        }
        sort_col = sort_map.get(sort_by, "peak_pred_kwh")
        filtered = filtered.sort_values(
            sort_col, ascending=(sort_dir == "asc"), na_position="last"
        )

        total = int(len(filtered))
        offset = (page - 1) * page_size
        page_df = filtered.iloc[offset : offset + page_size]

        items = [
            {
                "meter_code": str(r.METER_CODE),
                "feeder_name": str(r.feeder_name),
                "circle": str(r.circle),
                "division": str(r.division),
                "substation": str(r.substation),
                "multiplying_factor": None if pd.isna(r.multiplying_factor) else round(float(r.multiplying_factor), 3),
                "avg_kwh": round(float(r.avg_kwh or 0.0), 4),
                "daily_avg_kwh": round(float(r.daily_avg_kwh or 0.0), 2),
                "peak_pred_kwh": round(float(r.peak_pred_kwh or 0.0), 4),
                "peak_power_kw": round(float(r.peak_pred_kwh or 0.0) * 4.0, 3),
                "variability_cv": round(float(r.variability_cv or 0.0), 3),
                "zero_rate": round(float(r.zero_rate or 0.0), 4),
                "zero_rate_pct": round(float(r.zero_rate or 0.0) * 100.0, 1),
                "avg_interval_width": round(float(r.avg_interval_width or 0.0), 4),
                "feeder_wape": None if pd.isna(r.feeder_wape) else round(float(r.feeder_wape), 4),
                "status": "critical" if (r.zero_rate or 0) > 0.25 else ("warning" if (r.zero_rate or 0) > 0.10 else "normal"),
            }
            for r in page_df.itertuples(index=False)
        ]

        return {
            "items": items,
            "filters": self.get_filter_options(),
            "pagination": {
                "page": page,
                "page_size": page_size,
                "total_rows": total,
                "total_pages": max(1, (total + page_size - 1) // page_size),
            },
        }

    def get_feeder_detail(self, meter_code: str) -> Dict[str, Any]:
        """Detailed feeder analytics: metadata, 24h profile, weekly/monthly trends, accuracy, anomalies."""
        self.store.require_any_data()
        summary_df = self._build_feeder_summary_df()
        row_match = summary_df[summary_df["METER_CODE"] == meter_code]
        if row_match.empty:
            raise ValidationError(f"Feeder '{meter_code}' was not found in the forecast dataset.", field="meter_code", status_code=404)

        meta = row_match.iloc[0]
        val_df = self.store.load_val_df(
            meter_codes=[meter_code],
            columns=["METER_CODE", "INTERVAL_END_TIME", "actual_kwh", "pred_p50", "pred_p10", "pred_p90", "zero_rate"],
        )
        test_df = self.store.load_test_df(
            meter_codes=[meter_code],
            columns=["METER_CODE", "INTERVAL_END_TIME", "pred_kwh_import"],
        )

        # Primary series for 24-hour, weekly, and daily peak profiles
        primary_df = val_df if not val_df.empty else test_df.rename(columns={"pred_kwh_import": "pred_p50"})
        primary_df = primary_df.sort_values("INTERVAL_END_TIME")
        primary_df["hour"] = primary_df["INTERVAL_END_TIME"].dt.hour
        primary_df["dow"] = primary_df["INTERVAL_END_TIME"].dt.dayofweek
        primary_df["date"] = primary_df["INTERVAL_END_TIME"].dt.strftime("%Y-%m-%d")

        # 1. 24-hour demand profile
        hourly_grp = primary_df.groupby("hour", as_index=False).agg(
            pred_kwh=("pred_p50", "mean"),
            actual_kwh=("actual_kwh", "mean") if "actual_kwh" in primary_df.columns else ("pred_p50", lambda _: np.nan),
            p10_kwh=("pred_p10", "mean") if "pred_p10" in primary_df.columns else ("pred_p50", lambda s: s.mean() * 0.85),
            p90_kwh=("pred_p90", "mean") if "pred_p90" in primary_df.columns else ("pred_p50", lambda s: s.mean() * 1.15),
        )
        profile_24h = [
            {
                "hour": int(r.hour),
                "label": f"{int(r.hour):02d}:00",
                "pred_kwh": round(float(r.pred_kwh), 4),
                "actual_kwh": None if pd.isna(r.actual_kwh) else round(float(r.actual_kwh), 4),
                "p10_kwh": round(float(r.p10_kwh), 4),
                "p90_kwh": round(float(r.p90_kwh), 4),
            }
            for r in hourly_grp.itertuples(index=False)
        ]

        # 2. Weekly pattern (Mon=0 .. Sun=6)
        dow_names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
        dow_grp = primary_df.groupby("dow", as_index=False).agg(
            avg_kwh=("pred_p50", "mean"),
            peak_kwh=("pred_p50", "max"),
        )
        weekly_pattern = [
            {
                "dow": int(r.dow),
                "day": dow_names[int(r.dow)],
                "avg_kwh": round(float(r.avg_kwh), 4),
                "peak_kwh": round(float(r.peak_kwh), 4),
            }
            for r in dow_grp.itertuples(index=False)
        ]

        # 3. Daily peak & energy trend
        daily_grp = primary_df.groupby("date", as_index=False).agg(
            total_pred_kwh=("pred_p50", "sum"),
            peak_pred_kwh=("pred_p50", "max"),
            total_actual_kwh=("actual_kwh", "sum") if "actual_kwh" in primary_df.columns else ("pred_p50", lambda _: np.nan),
        )
        daily_trend = [
            {
                "date": str(r.date),
                "total_pred_kwh": round(float(r.total_pred_kwh), 2),
                "peak_pred_kwh": round(float(r.peak_pred_kwh), 4),
                "total_actual_kwh": None if pd.isna(r.total_actual_kwh) else round(float(r.total_actual_kwh), 2),
            }
            for r in daily_grp.itertuples(index=False)
        ]

        # 4. Monthly recursive trend (Oct 2026) if test data exists
        monthly_trend: List[Dict[str, Any]] = []
        monthly_energy_kwh = None
        if not test_df.empty:
            tdf = test_df.sort_values("INTERVAL_END_TIME").copy()
            tdf["date"] = tdf["INTERVAL_END_TIME"].dt.strftime("%Y-%m-%d")
            tdaily = tdf.groupby("date", as_index=False).agg(
                total_kwh=("pred_kwh_import", "sum"),
                peak_kwh=("pred_kwh_import", "max"),
            )
            monthly_energy_kwh = round(float(tdaily["total_kwh"].sum()), 2)
            monthly_trend = [
                {
                    "date": str(r.date),
                    "total_kwh": round(float(r.total_kwh), 2),
                    "peak_kwh": round(float(r.peak_kwh), 4),
                }
                for r in tdaily.itertuples(index=False)
            ]

        # 5. Historical vs Predicted recent 7-day sample
        hist_vs_pred: List[Dict[str, Any]] = []
        if not val_df.empty:
            sample = val_df.sort_values("INTERVAL_END_TIME").tail(7 * 96)
            hist_vs_pred = [
                {
                    "timestamp": pd.Timestamp(r.INTERVAL_END_TIME).strftime("%Y-%m-%d %H:%M"),
                    "actual_kwh": None if pd.isna(r.actual_kwh) else round(float(r.actual_kwh), 4),
                    "pred_kwh": round(float(r.pred_p50), 4),
                    "p10_kwh": round(float(r.pred_p10), 4),
                    "p90_kwh": round(float(r.pred_p90), 4),
                }
                for r in sample.itertuples(index=False)
            ]

        # 6. Abnormality indicators (explicitly non-ML rule-based / statistical)
        zero_rate = float(meta["zero_rate"] or 0.0)
        indicators: List[Dict[str, Any]] = []
        if zero_rate > 0.25:
            indicators.append({
                "category": "historical_zero_rate",
                "severity": "critical",
                "method": "historical_threshold_rule",
                "message": f"Historical zero-reading rate is {zero_rate * 100:.1f}% (>25% threshold). Verify whether due to outages, load shedding, or meter replacement.",
            })
        elif zero_rate > 0.10:
            indicators.append({
                "category": "historical_zero_rate",
                "severity": "warning",
                "method": "historical_threshold_rule",
                "message": f"Elevated historical zero-reading rate ({zero_rate * 100:.1f}%).",
            })
        if float(meta["variability_cv"] or 0.0) > 0.85:
            indicators.append({
                "category": "high_demand_variability",
                "severity": "warning",
                "method": "statistical_cv_threshold",
                "message": f"High demand variability (CV = {float(meta['variability_cv']):.2f}); forecast uncertainty is wider than typical feeders.",
            })

        # 7. Plain-English forecast drivers (rule-grounded, no fabricated SHAP)
        peak_hour = int(hourly_grp.loc[hourly_grp["pred_kwh"].idxmax(), "hour"]) if not hourly_grp.empty else 19
        drivers = [
            f"Peak demand typically concentrates around {peak_hour:02d}:00 based on this feeder's per-slot historical profile.",
            "Weekday vs weekend differences are captured via day-of-week × hour profiles and 7/14/21/28-day same-slot lags.",
        ]
        if zero_rate > 0.10:
            drivers.append(
                f"Forecast uncertainty is elevated because {zero_rate * 100:.1f}% of historical intervals recorded near-zero import."
            )
        if self.store.weather_path.exists():
            drivers.append("Hourly Odisha temperature, apparent temperature, humidity, and precipitation are included in the ensemble.")

        return {
            "info": {
                "meter_code": str(meta["METER_CODE"]),
                "feeder_name": str(meta["feeder_name"]),
                "circle": str(meta["circle"]),
                "division": str(meta["division"]),
                "substation": str(meta["substation"]),
                "multiplying_factor": None if pd.isna(meta["multiplying_factor"]) else round(float(meta["multiplying_factor"]), 3),
            },
            "metrics": {
                "historical_avg_kwh": round(float(meta["avg_kwh"] or 0.0), 4),
                "predicted_avg_kwh": round(float(meta["avg_pred_kwh"] or 0.0), 4),
                "daily_avg_kwh": round(float(meta["daily_avg_kwh"] or 0.0), 2),
                "daily_peak_kwh": round(float(meta["peak_pred_kwh"] or 0.0), 4),
                "daily_peak_power_kw": round(float(meta["peak_pred_kwh"] or 0.0) * 4.0, 3),
                "monthly_energy_forecast_kwh": monthly_energy_kwh,
                "demand_std_kwh": round(float(meta["std_kwh"] or 0.0), 4),
                "variability_cv": round(float(meta["variability_cv"] or 0.0), 3),
                "forecast_wape": None if pd.isna(meta["feeder_wape"]) else round(float(meta["feeder_wape"]), 4),
                "avg_uncertainty_width_kwh": round(float(meta["avg_interval_width"] or 0.0), 4),
                "zero_rate_pct": round(zero_rate * 100.0, 2),
            },
            "abnormality_indicators": indicators,
            "explainability_drivers": drivers,
            "charts": {
                "profile_24h": profile_24h,
                "hist_vs_pred": hist_vs_pred,
                "daily_trend": daily_trend,
                "weekly_pattern": weekly_pattern,
                "monthly_trend": monthly_trend,
            },
        }

    def compare_feeders(self, meter_codes: Sequence[str], forecast_type: str = "day_ahead") -> Dict[str, Any]:
        """Compare 2 to 6 feeders side by side on 24-hour profile and key metrics."""
        cleaned = [m.strip() for m in meter_codes if m and m.strip()][:6]
        if len(cleaned) < 2:
            raise ValidationError("Provide at least 2 meter_codes to compare.", field="meters")

        summary_df = self._build_feeder_summary_df()
        sub = summary_df[summary_df["METER_CODE"].isin(cleaned)]
        if sub.empty:
            raise ValidationError("None of the requested feeders were found.", field="meters", status_code=404)

        if forecast_type == "monthly_recursive" and self.store.has_test_data():
            raw = self.store.load_test_df(
                meter_codes=cleaned, columns=["METER_CODE", "INTERVAL_END_TIME", "pred_kwh_import"]
            ).rename(columns={"pred_kwh_import": "pred_p50"})
        else:
            raw = self.store.load_val_df(
                meter_codes=cleaned, columns=["METER_CODE", "INTERVAL_END_TIME", "pred_p50"]
            )
            if raw.empty and self.store.has_test_data():
                raw = self.store.load_test_df(
                    meter_codes=cleaned, columns=["METER_CODE", "INTERVAL_END_TIME", "pred_kwh_import"]
                ).rename(columns={"pred_kwh_import": "pred_p50"})

        raw["hour"] = raw["INTERVAL_END_TIME"].dt.hour
        piv = raw.groupby(["METER_CODE", "hour"])["pred_p50"].mean().unstack(fill_value=0.0)
        hours = list(range(24))

        series = []
        for m in cleaned:
            if m in piv.index:
                vals = [round(float(piv.loc[m, h]) if h in piv.columns else 0.0, 4) for h in hours]
                series.append({"meter_code": m, "hourly_avg_kwh": vals})

        metrics = [
            {
                "meter_code": str(r.METER_CODE),
                "circle": str(r.circle),
                "division": str(r.division),
                "substation": str(r.substation),
                "daily_avg_kwh": round(float(r.daily_avg_kwh or 0.0), 2),
                "peak_pred_kwh": round(float(r.peak_pred_kwh or 0.0), 4),
                "variability_cv": round(float(r.variability_cv or 0.0), 3),
                "zero_rate_pct": round(float(r.zero_rate or 0.0) * 100.0, 1),
                "feeder_wape": None if pd.isna(r.feeder_wape) else round(float(r.feeder_wape), 4),
            }
            for r in sub.itertuples(index=False)
        ]

        return {
            "hours": [f"{h:02d}:00" for h in hours],
            "series": series,
            "metrics": metrics,
        }
