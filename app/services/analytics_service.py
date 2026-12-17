"""Operational analytics service: dashboard overview, peak demand, hierarchy aggregation, and planning."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

from app.config import AppConfig
from app.services.data_store import ForecastDataStore
from app.services.feeder_service import FeederService
from app.services.validation_service import DataUnavailableError, ValidationError


class AnalyticsService:
    """Computes overview KPIs, peak demand analytics, reconciled aggregations, and supply planning."""

    def __init__(self, store: ForecastDataStore, feeder_service: FeederService) -> None:
        self.store = store
        self.feeder_service = feeder_service

    def _load_primary_forecast(
        self,
        forecast_type: str = "auto",
        start_time: Optional[datetime] = None,
        end_time: Optional[datetime] = None,
    ) -> tuple[pd.DataFrame, str]:
        ft = forecast_type.lower()
        use_test = ft in {"monthly_recursive", "monthly", "test"} or (
            ft == "auto" and not self.store.has_val_data() and self.store.has_test_data()
        )
        if use_test:
            self.store.require_test_data()
            df = self.store.load_test_df(
                start_time=start_time,
                end_time=end_time,
                columns=["METER_CODE", "INTERVAL_END_TIME", "pred_kwh_import"],
            ).rename(columns={"pred_kwh_import": "pred_kwh"})
            df["actual_kwh"] = np.nan
            return df, "monthly_recursive"

        if ft == "auto" and not self.store.has_val_data():
            self.store.require_any_data()

        self.store.require_val_data()
        df = self.store.load_val_df(
            start_time=start_time,
            end_time=end_time,
            columns=["METER_CODE", "INTERVAL_END_TIME", "actual_kwh", "pred_p50", "zero_rate"],
        ).rename(columns={"pred_p50": "pred_kwh"})
        return df, "day_ahead"

    # ------------------------------------------------------------------
    # 1. Dashboard Overview
    # ------------------------------------------------------------------
    def get_dashboard_overview(self, forecast_type: str = "auto") -> Dict[str, Any]:
        cache_key = f"dashboard_overview:{forecast_type}"

        def _compute() -> Dict[str, Any]:
            df, resolved = self._load_primary_forecast(forecast_type)
            if df.empty:
                raise DataUnavailableError("Forecast dataset is empty.")

            n_feeders = int(df["METER_CODE"].nunique())
            n_rows = int(len(df))
            total_pred_kwh = float(df["pred_kwh"].sum())
            total_pred_mwh = total_pred_kwh / 1000.0

            # System-level coincident 15-minute demand
            slot_totals = (
                df.groupby("INTERVAL_END_TIME", as_index=False)["pred_kwh"]
                .sum()
                .sort_values("INTERVAL_END_TIME")
            )
            slot_totals["date"] = slot_totals["INTERVAL_END_TIME"].dt.strftime("%Y-%m-%d")
            daily_totals = slot_totals.groupby("date", as_index=False)["pred_kwh"].sum()
            avg_daily_kwh = float(daily_totals["pred_kwh"].mean()) if not daily_totals.empty else 0.0

            peak_idx = int(slot_totals["pred_kwh"].idxmax())
            peak_slot = slot_totals.loc[peak_idx]
            max_system_15min_kwh = float(peak_slot["pred_kwh"])
            peak_time_str = pd.Timestamp(peak_slot["INTERVAL_END_TIME"]).strftime("%Y-%m-%d %H:%M")

            # Previous day peak comparison (latest full day vs prior day)
            daily_peaks = slot_totals.groupby("date", as_index=False).agg(
                peak_kwh=("pred_kwh", "max"),
                total_kwh=("pred_kwh", "sum"),
            ).sort_values("date")
            latest_day_peak = float(daily_peaks.iloc[-1]["peak_kwh"]) if len(daily_peaks) >= 1 else 0.0
            prev_day_peak = float(daily_peaks.iloc[-2]["peak_kwh"]) if len(daily_peaks) >= 2 else None
            peak_change_pct = (
                round(((latest_day_peak - prev_day_peak) / prev_day_peak) * 100.0, 2)
                if prev_day_peak and prev_day_peak > 0 else None
            )

            # Highest-demand feeder (by single-interval peak and by total)
            feeder_summary = self.feeder_service._build_feeder_summary_df()
            top_feeder_row = feeder_summary.sort_values("peak_pred_kwh", ascending=False).iloc[0]
            highest_demand_feeder = {
                "meter_code": str(top_feeder_row["METER_CODE"]),
                "substation": str(top_feeder_row["substation"]),
                "peak_pred_kwh": round(float(top_feeder_row["peak_pred_kwh"]), 4),
                "peak_power_kw": round(float(top_feeder_row["peak_pred_kwh"]) * 4.0, 2),
                "daily_avg_kwh": round(float(top_feeder_row["daily_avg_kwh"]), 2),
            }

            n_abnormal = int((feeder_summary["zero_rate"] > 0.25).sum())

            # Validation accuracy metrics when actuals exist
            wape_val = None
            mae_val = None
            total_actual_mwh = None
            if df["actual_kwh"].notna().any():
                valid = df[df["actual_kwh"].notna()]
                denom = float(valid["actual_kwh"].abs().sum())
                if denom > 0:
                    wape_val = round(float((valid["actual_kwh"] - valid["pred_kwh"]).abs().sum() / denom), 4)
                mae_val = round(float((valid["actual_kwh"] - valid["pred_kwh"]).abs().mean()), 4)
                total_actual_mwh = round(float(valid["actual_kwh"].sum()) / 1000.0, 2)

            # Top 5 watchlist slices for homepage
            top_demand = feeder_summary.sort_values("peak_pred_kwh", ascending=False).head(5)
            top_variable = feeder_summary.sort_values("variability_cv", ascending=False).head(5)
            top_abnormal = feeder_summary[feeder_summary["zero_rate"] > 0.15].sort_values(
                "zero_rate", ascending=False
            ).head(5)

            def _pack_watch(sub: pd.DataFrame) -> List[Dict[str, Any]]:
                return [
                    {
                        "meter_code": str(r.METER_CODE),
                        "substation": str(r.substation),
                        "peak_pred_kwh": round(float(r.peak_pred_kwh), 3),
                        "variability_cv": round(float(r.variability_cv), 3),
                        "zero_rate_pct": round(float(r.zero_rate) * 100.0, 1),
                        "feeder_wape": None if pd.isna(r.feeder_wape) else round(float(r.feeder_wape), 4),
                    }
                    for r in sub.itertuples(index=False)
                ]

            st = self.store.status()
            return {
                "forecast_type": resolved,
                "n_feeders": n_feeders,
                "n_rows": n_rows,
                "total_forecast_kwh": round(total_pred_kwh, 2),
                "total_forecast_mwh": round(total_pred_mwh, 2),
                "total_actual_mwh": total_actual_mwh,
                "average_daily_kwh": round(avg_daily_kwh, 2),
                "average_daily_mwh": round(avg_daily_kwh / 1000.0, 3),
                "max_predicted_15min_kwh": round(max_system_15min_kwh, 3),
                "max_predicted_power_mw": round((max_system_15min_kwh * 4.0) / 1000.0, 3),
                "peak_demand_time": peak_time_str,
                "latest_day_peak_kwh": round(latest_day_peak, 3),
                "previous_day_peak_kwh": round(prev_day_peak, 3) if prev_day_peak is not None else None,
                "peak_change_pct": peak_change_pct,
                "highest_demand_feeder": highest_demand_feeder,
                "n_abnormal_feeders": n_abnormal,
                "wape": wape_val,
                "mae": mae_val,
                "forecast_generation_status": st["pipeline_status"],
                "latest_forecast_generated_at": st["latest_forecast_generated_at"],
                "weather_enabled": st["weather_enabled"],
                "feeder_master_enabled": st["feeder_master_enabled"],
                "watchlist": {
                    "highest_demand": _pack_watch(top_demand),
                    "highest_variability": _pack_watch(top_variable),
                    "abnormal_warnings": _pack_watch(top_abnormal),
                },
            }

        return self.store.cache.get_or_compute(cache_key, _compute)

    # ------------------------------------------------------------------
    # 2. Peak Demand Analysis
    # ------------------------------------------------------------------
    def get_peak_analysis(
        self,
        forecast_type: str = "auto",
        date_str: Optional[str] = None,
        meter_code: Optional[str] = None,
        circle: Optional[str] = None,
        division: Optional[str] = None,
        substation: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Coincident vs non-coincident peak demand analysis with weekday/weekend split."""
        df, resolved = self._load_primary_forecast(forecast_type)
        if df.empty:
            raise DataUnavailableError("Forecast dataset is empty.")

        # Optional hierarchy or feeder filtering
        if any([meter_code, circle, division, substation]):
            summary = self.feeder_service._build_feeder_summary_df()
            sub = summary
            if meter_code:
                sub = sub[sub["METER_CODE"] == meter_code]
            if circle:
                sub = sub[sub["circle"].str.lower() == circle.strip().lower()]
            if division:
                sub = sub[sub["division"].str.lower() == division.strip().lower()]
            if substation:
                sub = sub[sub["substation"].str.lower() == substation.strip().lower()]
            valid_meters = set(sub["METER_CODE"].tolist())
            df = df[df["METER_CODE"].isin(valid_meters)]
            if df.empty:
                raise ValidationError("No forecast rows match the selected peak-analysis filters.", status_code=404)

        if date_str:
            df = df[df["INTERVAL_END_TIME"].dt.strftime("%Y-%m-%d") == date_str]
            if df.empty:
                raise ValidationError(f"No forecast data found for date '{date_str}'.", field="date", status_code=404)

        # Coincident system demand per 15-min interval (sum across selected feeders at the SAME timestamp)
        coincident = (
            df.groupby("INTERVAL_END_TIME", as_index=False)
            .agg(
                pred_kwh=("pred_kwh", "sum"),
                actual_kwh=("actual_kwh", "sum"),
            )
            .sort_values("INTERVAL_END_TIME")
        )
        has_actual = df["actual_kwh"].notna().any()
        if not has_actual:
            coincident["actual_kwh"] = np.nan

        coincident["date"] = coincident["INTERVAL_END_TIME"].dt.strftime("%Y-%m-%d")
        coincident["hour"] = coincident["INTERVAL_END_TIME"].dt.hour
        coincident["is_weekend"] = coincident["INTERVAL_END_TIME"].dt.dayofweek >= 5

        # Daily coincident peaks
        daily_peak_idx = coincident.groupby("date")["pred_kwh"].idxmax()
        daily_peaks_df = coincident.loc[daily_peak_idx, ["date", "INTERVAL_END_TIME", "pred_kwh", "is_weekend"]].sort_values("date")

        # Overall coincident peak
        overall_idx = int(coincident["pred_kwh"].idxmax())
        overall_peak_row = coincident.loc[overall_idx]
        coincident_peak_kwh = float(overall_peak_row["pred_kwh"])
        coincident_peak_time = pd.Timestamp(overall_peak_row["INTERVAL_END_TIME"]).strftime("%Y-%m-%d %H:%M")

        # Non-coincident sum of individual feeder peaks (explicitly separated!)
        feeder_peaks = (
            df.groupby("METER_CODE", as_index=False)
            .agg(
                peak_kwh=("pred_kwh", "max"),
                avg_kwh=("pred_kwh", "mean"),
                total_kwh=("pred_kwh", "sum"),
            )
            .sort_values("peak_kwh", ascending=False)
        )
        non_coincident_sum_kwh = float(feeder_peaks["peak_kwh"].sum())
        diversity_factor = (
            round(non_coincident_sum_kwh / coincident_peak_kwh, 3)
            if coincident_peak_kwh > 0 else None
        )

        # Peak-hour WAPE (18:00 - 22:00) on individual observations when actuals exist
        peak_hour_wape = None
        if has_actual:
            peak_obs = df[(df["INTERVAL_END_TIME"].dt.hour >= 18) & (df["INTERVAL_END_TIME"].dt.hour <= 22) & df["actual_kwh"].notna()]
            denom = float(peak_obs["actual_kwh"].abs().sum())
            if denom > 0:
                peak_hour_wape = round(float((peak_obs["actual_kwh"] - peak_obs["pred_kwh"]).abs().sum() / denom), 4)

        # Peak-hour distribution (average and max coincident demand by hour 0..23)
        hourly_dist = (
            coincident.groupby("hour", as_index=False)
            .agg(
                avg_coincident_kwh=("pred_kwh", "mean"),
                max_coincident_kwh=("pred_kwh", "max"),
            )
            .sort_values("hour")
        )

        # Weekday vs weekend peak comparison
        wk_grp = daily_peaks_df.groupby("is_weekend")["pred_kwh"].agg(["mean", "max", "count"])
        weekday_avg = round(float(wk_grp.loc[False, "mean"]), 3) if False in wk_grp.index else None
        weekend_avg = round(float(wk_grp.loc[True, "mean"]), 3) if True in wk_grp.index else None

        # Top 10 highest-demand feeders with peak timestamp
        top10_codes = feeder_peaks.head(10)["METER_CODE"].tolist()
        top10_df = df[df["METER_CODE"].isin(top10_codes)]
        top10_idx = top10_df.groupby("METER_CODE")["pred_kwh"].idxmax()
        top10_peak_times = top10_df.loc[top10_idx].set_index("METER_CODE")["INTERVAL_END_TIME"]
        master_map = self.feeder_service._build_feeder_summary_df().set_index("METER_CODE")

        top10_feeders = []
        for r in feeder_peaks.head(10).itertuples(index=False):
            ts_p = top10_peak_times.get(r.METER_CODE)
            sub_name = str(master_map.loc[r.METER_CODE, "substation"]) if r.METER_CODE in master_map.index else "Unmapped"
            top10_feeders.append({
                "meter_code": str(r.METER_CODE),
                "substation": sub_name,
                "peak_15min_kwh": round(float(r.peak_kwh), 4),
                "peak_avg_power_kw": round(float(r.peak_kwh) * 4.0, 3),
                "avg_15min_kwh": round(float(r.avg_kwh), 4),
                "peak_timestamp": pd.Timestamp(ts_p).strftime("%Y-%m-%d %H:%M") if pd.notna(ts_p) else None,
            })

        return {
            "forecast_type": resolved,
            "coincident_note": (
                "Coincident peak is the maximum summed demand occurring at the exact same 15-minute "
                "interval across selected feeders; non-coincident sum adds individual feeder peaks "
                "occurring at different times."
            ),
            "summary": {
                "coincident_peak_15min_kwh": round(coincident_peak_kwh, 3),
                "coincident_peak_power_mw": round((coincident_peak_kwh * 4.0) / 1000.0, 3),
                "coincident_peak_time": coincident_peak_time,
                "non_coincident_peak_sum_kwh": round(non_coincident_sum_kwh, 3),
                "diversity_factor": diversity_factor,
                "peak_hour_wape": peak_hour_wape,
                "weekday_avg_daily_peak_kwh": weekday_avg,
                "weekend_avg_daily_peak_kwh": weekend_avg,
            },
            "top_10_feeders": top10_feeders,
            "hourly_distribution": [
                {
                    "hour": int(r.hour),
                    "label": f"{int(r.hour):02d}:00",
                    "avg_kwh": round(float(r.avg_coincident_kwh), 3),
                    "max_kwh": round(float(r.max_coincident_kwh), 3),
                    "max_power_mw": round((float(r.max_coincident_kwh) * 4.0) / 1000.0, 3),
                    "is_critical_peak_hour": 18 <= int(r.hour) <= 22,
                }
                for r in hourly_dist.itertuples(index=False)
            ],
            "daily_peak_trend": [
                {
                    "date": str(r.date),
                    "peak_time": pd.Timestamp(r.INTERVAL_END_TIME).strftime("%H:%M"),
                    "coincident_peak_kwh": round(float(r.pred_kwh), 3),
                    "coincident_peak_mw": round((float(r.pred_kwh) * 4.0) / 1000.0, 3),
                    "is_weekend": bool(r.is_weekend),
                }
                for r in daily_peaks_df.itertuples(index=False)
            ],
        }

    # ------------------------------------------------------------------
    # 3. Verified Hierarchy Aggregation (Substation / Division / Circle)
    # ------------------------------------------------------------------
    def get_hierarchy_aggregation(
        self,
        level: str = "substation",
        forecast_type: str = "auto",
        date_str: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Aggregate feeder forecasts strictly using verified feeder_master mappings."""
        if level not in {"substation", "division", "circle"}:
            raise ValidationError("level must be 'substation', 'division', or 'circle'.", field="level")

        master = self.store.load_feeder_master()
        if master.empty:
            return {
                "level": level,
                "forecast_type": forecast_type,
                "mapping_available": False,
                "message": (
                    "Verified feeder_master.parquet was not found in S1_DATA_DIR/reference or S1_OUT_DIR. "
                    "Hierarchy aggregation is disabled until reliable substation/division/circle mappings are provided."
                ),
                "reconciliation": {},
                "groups": [],
            }

        df, resolved = self._load_primary_forecast(forecast_type)
        if date_str:
            df = df[df["INTERVAL_END_TIME"].dt.strftime("%Y-%m-%d") == date_str]
            if df.empty:
                raise ValidationError(f"No forecast data found for date '{date_str}'.", field="date", status_code=404)

        df["METER_CODE"] = df["METER_CODE"].astype(str)
        total_all_kwh = float(df["pred_kwh"].sum())
        total_all_feeders = int(df["METER_CODE"].nunique())

        merged = df.merge(master[["METER_CODE", "circle", "division", "substation"]], on="METER_CODE", how="inner")
        mapped_feeders = int(merged["METER_CODE"].nunique())
        unmapped_feeders = total_all_feeders - mapped_feeders
        mapped_total_kwh = float(merged["pred_kwh"].sum())

        if merged.empty:
            return {
                "level": level,
                "forecast_type": resolved,
                "mapping_available": False,
                "message": "No forecast METER_CODE values matched feeder_master.parquet.",
                "reconciliation": {
                    "total_feeders_in_forecast": total_all_feeders,
                    "mapped_feeders": 0,
                    "unmapped_feeders": unmapped_feeders,
                },
                "groups": [],
            }

        # Coincident peak per hierarchy group (sum across feeders at same timestamp first!)
        group_slots = (
            merged.groupby([level, "INTERVAL_END_TIME"], as_index=False)["pred_kwh"]
            .sum()
        )
        group_peaks = group_slots.groupby(level, as_index=False).agg(
            coincident_peak_15min_kwh=("pred_kwh", "max"),
            avg_slot_kwh=("pred_kwh", "mean"),
            total_kwh=("pred_kwh", "sum"),
        )
        feeder_counts = merged.groupby(level)["METER_CODE"].nunique().rename("feeder_count")
        group_peaks = group_peaks.merge(feeder_counts, on=level, how="left").sort_values("total_kwh", ascending=False)

        sum_of_groups_kwh = float(group_peaks["total_kwh"].sum())
        reconciliation_diff = abs(sum_of_groups_kwh - mapped_total_kwh)

        groups = [
            {
                "name": str(getattr(r, level)),
                "feeder_count": int(r.feeder_count),
                "total_kwh": round(float(r.total_kwh), 2),
                "total_mwh": round(float(r.total_kwh) / 1000.0, 3),
                "share_pct": round(float(r.total_kwh) / mapped_total_kwh * 100.0, 2) if mapped_total_kwh > 0 else 0.0,
                "coincident_peak_15min_kwh": round(float(r.coincident_peak_15min_kwh), 3),
                "coincident_peak_mw": round((float(r.coincident_peak_15min_kwh) * 4.0) / 1000.0, 3),
                "avg_slot_kwh": round(float(r.avg_slot_kwh), 3),
            }
            for r in group_peaks.itertuples(index=False)
        ]

        return {
            "level": level,
            "forecast_type": resolved,
            "date_filter": date_str,
            "mapping_available": True,
            "reconciliation": {
                "total_feeders_in_forecast": total_all_feeders,
                "mapped_feeders": mapped_feeders,
                "unmapped_feeders": unmapped_feeders,
                "total_forecast_kwh": round(total_all_kwh, 2),
                "mapped_forecast_kwh": round(mapped_total_kwh, 2),
                "sum_of_groups_kwh": round(sum_of_groups_kwh, 2),
                "reconciliation_error_kwh": round(reconciliation_diff, 6),
                "reconciled": reconciliation_diff < 1e-2,
            },
            "groups": groups,
        }

    # ------------------------------------------------------------------
    # 4. Power Purchase Planning Simulator
    # ------------------------------------------------------------------
    def simulate_power_purchase(
        self,
        available_supply_mw: float,
        forecast_type: str = "auto",
        date_str: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Compare user-assumed available power supply (MW) against aggregated 15-min demand."""
        df, resolved = self._load_primary_forecast(forecast_type)
        if df.empty:
            raise DataUnavailableError("Forecast dataset is empty.")

        slot_df = (
            df.groupby("INTERVAL_END_TIME", as_index=False)["pred_kwh"]
            .sum()
            .sort_values("INTERVAL_END_TIME")
        )
        slot_df["date"] = slot_df["INTERVAL_END_TIME"].dt.strftime("%Y-%m-%d")
        available_dates = sorted(slot_df["date"].unique().tolist())

        selected_date = date_str or available_dates[0]
        day_df = slot_df[slot_df["date"] == selected_date].copy()
        if day_df.empty:
            raise ValidationError(
                f"Date '{selected_date}' not found in {resolved} forecast. Available range: {available_dates[0]} to {available_dates[-1]}.",
                field="date",
                status_code=404,
            )

        # Convert 15-min kWh to average MW: kWh * 4 / 1000
        day_df["demand_mw"] = (day_df["pred_kwh"] * 4.0) / 1000.0
        day_df["supply_mw"] = float(available_supply_mw)
        day_df["balance_mw"] = day_df["supply_mw"] - day_df["demand_mw"]
        day_df["deficit_mw"] = (-day_df["balance_mw"]).clip(lower=0.0)
        day_df["surplus_mw"] = day_df["balance_mw"].clip(lower=0.0)

        # Energy over 15-min slot in MWh = MW * 0.25
        total_demand_mwh = float(day_df["pred_kwh"].sum()) / 1000.0
        total_supply_mwh = float(available_supply_mw) * (len(day_df) * 0.25)
        net_balance_mwh = total_supply_mwh - total_demand_mwh
        pct_diff = round((net_balance_mwh / total_demand_mwh) * 100.0, 2) if total_demand_mwh > 0 else 0.0

        peak_demand_mw = float(day_df["demand_mw"].max())
        peak_deficit_mw = max(0.0, peak_demand_mw - float(available_supply_mw))
        deficit_intervals = int((day_df["deficit_mw"] > 0).sum())
        additional_energy_mwh = float((day_df["deficit_mw"] * 0.25).sum())
        est_procurement_cost_inr = additional_energy_mwh * 1000.0 * AppConfig.BSP_TARIFF_INR_PER_KWH

        return {
            "disclaimer": (
                "Planning estimate only — derived from aggregated feeder forecasts and user-entered "
                "supply assumptions. Not an automated grid dispatch or SLDC scheduling instruction."
            ),
            "forecast_type": resolved,
            "selected_date": selected_date,
            "available_dates": available_dates,
            "assumed_supply_mw": round(float(available_supply_mw), 3),
            "summary": {
                "total_demand_mwh": round(total_demand_mwh, 3),
                "total_supply_mwh": round(total_supply_mwh, 3),
                "net_surplus_mwh": round(max(0.0, net_balance_mwh), 3),
                "net_deficit_mwh": round(max(0.0, -net_balance_mwh), 3),
                "percentage_difference_pct": pct_diff,
                "peak_demand_mw": round(peak_demand_mw, 3),
                "peak_period_deficit_mw": round(peak_deficit_mw, 3),
                "deficit_intervals_count": deficit_intervals,
                "estimated_additional_power_mwh": round(additional_energy_mwh, 3),
                "estimated_procurement_cost_lakhs_inr": round(est_procurement_cost_inr / 100000.0, 2),
                "bsp_tariff_inr_per_kwh": AppConfig.BSP_TARIFF_INR_PER_KWH,
            },
            "intervals": [
                {
                    "timestamp": pd.Timestamp(r.INTERVAL_END_TIME).strftime("%H:%M"),
                    "demand_mw": round(float(r.demand_mw), 3),
                    "supply_mw": round(float(r.supply_mw), 3),
                    "surplus_mw": round(float(r.surplus_mw), 3),
                    "deficit_mw": round(float(r.deficit_mw), 3),
                }
                for r in day_df.itertuples(index=False)
            ],
        }
