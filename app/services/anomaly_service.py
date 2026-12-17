"""Anomaly and abnormal feeder monitoring service.

Explicitly separates:
- historical_zero_rate (static threshold on training zero rate)
- suspected_outage (sustained consecutive near-zero reading runs)
- missing_meter_readings (gaps against expected 96 intervals/day)
- unusual_demand_drop / sudden_demand_spike (statistical rolling-median & IQR deviations)

Never presents rule-based or statistical flags as a trained ML anomaly classifier.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

from app.services.data_store import ForecastDataStore
from app.services.feeder_service import FeederService


class AnomalyService:
    """Monitors feeder data quality, zero-reading streaks, missing intervals, and demand deviations."""

    def __init__(self, store: ForecastDataStore, feeder_service: FeederService) -> None:
        self.store = store
        self.feeder_service = feeder_service

    def get_anomalies(
        self,
        category: Optional[str] = None,
        severity: Optional[str] = None,
        search: Optional[str] = None,
        page: int = 1,
        page_size: int = 50,
    ) -> Dict[str, Any]:
        all_events = self._compute_all_anomalies()

        filtered = all_events["items"]
        if category and category != "all":
            filtered = [e for e in filtered if e["category"] == category]
        if severity and severity != "all":
            filtered = [e for e in filtered if e["severity"] == severity]
        if search:
            q = search.strip().lower()
            filtered = [
                e for e in filtered
                if q in e["meter_code"].lower() or q in e["supporting_evidence"].lower()
            ]

        total = len(filtered)
        offset = (page - 1) * page_size
        page_items = filtered[offset : offset + page_size]

        return {
            "methodology_note": (
                "Abnormality flags combine transparent rule-based data-quality checks (historical zero rate, "
                "sustained zero streaks, missing 15-min intervals) with statistical IQR/median deviation "
                "analysis. They are NOT outputs of a separately trained anomaly classification model. "
                "Low or zero readings may reflect legitimate scheduled shutdowns, load shedding, or meter replacement."
            ),
            "summary": all_events["summary"],
            "pagination": {
                "page": page,
                "page_size": page_size,
                "total_rows": total,
                "total_pages": max(1, (total + page_size - 1) // page_size),
            },
            "items": page_items,
        }

    def _compute_all_anomalies(self) -> Dict[str, Any]:
        def _compute() -> Dict[str, Any]:
            self.store.require_any_data()
            master_map = self.feeder_service._build_feeder_summary_df().set_index("METER_CODE")

            if self.store.has_val_data():
                df = self.store.load_val_df(
                    columns=["METER_CODE", "INTERVAL_END_TIME", "actual_kwh", "pred_p50", "zero_rate"]
                )
                value_col = "actual_kwh"
                has_actual = True
            else:
                df = self.store.load_test_df(
                    columns=["METER_CODE", "INTERVAL_END_TIME", "pred_kwh_import"]
                ).rename(columns={"pred_kwh_import": "pred_p50"})
                df["actual_kwh"] = np.nan
                df["zero_rate"] = 0.0
                value_col = "pred_p50"
                has_actual = False

            events: List[Dict[str, Any]] = []
            category_counts = {
                "historical_zero_rate": 0,
                "suspected_outage": 0,
                "missing_meter_readings": 0,
                "unusual_demand_drop": 0,
                "sudden_demand_spike": 0,
            }

            global_ts_max = df["INTERVAL_END_TIME"].max() if not df.empty else None

            for meter, grp in df.groupby("METER_CODE", sort=False):
                grp = grp.sort_values("INTERVAL_END_TIME")
                ts = grp["INTERVAL_END_TIME"]
                vals = grp[value_col].astype(float)
                preds = grp["pred_p50"].astype(float)
                hist_zr = float(grp["zero_rate"].max()) if "zero_rate" in grp.columns else float((vals <= 0.0001).mean())
                substation = str(master_map.loc[meter, "substation"]) if meter in master_map.index else "Unmapped"

                # 1. Historical zero-reading rate check (clearly labeled as historical threshold)
                if hist_zr > 0.20:
                    sev = "critical" if hist_zr > 0.35 else "warning"
                    category_counts["historical_zero_rate"] += 1
                    events.append({
                        "meter_code": str(meter),
                        "substation": substation,
                        "category": "historical_zero_rate",
                        "detection_date": pd.Timestamp(ts.max()).strftime("%Y-%m-%d"),
                        "zero_reading_rate": round(hist_zr * 100.0, 1),
                        "missing_intervals": 0,
                        "demand_deviation": None,
                        "supporting_evidence": (
                            f"Historical training zero-reading rate is {hist_zr * 100:.1f}% "
                            f"(threshold >20%). Could reflect frequent outages, seasonal load shedding, or meter replacement."
                        ),
                        "severity": sev,
                        "detection_method": "Rule-based historical zero-rate threshold (>20%)",
                        "is_ml_anomaly_model": False,
                    })

                # 2. Missing 15-minute intervals check (interior gaps + tail drop-off vs dataset end)
                if len(ts) >= 2:
                    span_end = global_ts_max if global_ts_max is not None else ts.max()
                    expected_slots = int((span_end - ts.min()).total_seconds() // 900) + 1
                    missing_count = max(0, expected_slots - int(ts.nunique()))
                    missing_pct = (missing_count / expected_slots * 100.0) if expected_slots > 0 else 0.0
                    if missing_count >= 8 and missing_pct >= 2.0:
                        sev = "critical" if missing_pct >= 15.0 else "warning"
                        category_counts["missing_meter_readings"] += 1
                        events.append({
                            "meter_code": str(meter),
                            "substation": substation,
                            "category": "missing_meter_readings",
                            "detection_date": pd.Timestamp(ts.max()).strftime("%Y-%m-%d"),
                            "zero_reading_rate": round(hist_zr * 100.0, 1),
                            "missing_intervals": int(missing_count),
                            "demand_deviation": None,
                            "supporting_evidence": (
                                f"{missing_count:,} missing 15-min intervals ({missing_pct:.1f}% of expected "
                                f"{expected_slots:,} slots between {ts.min().strftime('%Y-%m-%d')} and {ts.max().strftime('%Y-%m-%d')})."
                            ),
                            "severity": sev,
                            "detection_method": "Timestamp continuity audit (expected 96 slots/day)",
                            "is_ml_anomaly_model": False,
                        })

                # 3. Suspected outage (consecutive near-zero runs >= 4 intervals = 1+ hour on active feeders)
                median_val = float(vals.median()) if len(vals) else 0.0
                if median_val > 0.10:
                    is_zero = (vals <= 0.0001).values
                    max_run = 0
                    cur_run = 0
                    max_end_idx = 0
                    for idx, flag in enumerate(is_zero):
                        if flag:
                            cur_run += 1
                            if cur_run > max_run:
                                max_run = cur_run
                                max_end_idx = idx
                        else:
                            cur_run = 0
                    if max_run >= 8:  # 2+ continuous hours of zero import on an otherwise active feeder
                        sev = "critical" if max_run >= 24 else "warning"
                        det_dt = pd.Timestamp(ts.iloc[max_end_idx]).strftime("%Y-%m-%d %H:%M")
                        category_counts["suspected_outage"] += 1
                        events.append({
                            "meter_code": str(meter),
                            "substation": substation,
                            "category": "suspected_outage",
                            "detection_date": det_dt,
                            "zero_reading_rate": round(hist_zr * 100.0, 1),
                            "missing_intervals": 0,
                            "demand_deviation": round(-median_val, 3),
                            "supporting_evidence": (
                                f"Detected {max_run} consecutive near-zero intervals ({max_run * 0.25:.1f} hours) "
                                f"on an active feeder (median {median_val:.2f} kWh/slot). Verify against planned shutdowns."
                            ),
                            "severity": sev,
                            "detection_method": "Consecutive zero-reading streak detector (>=2h)",
                            "is_ml_anomaly_model": False,
                        })

                # 4. Statistical unusual demand drops & spikes (IQR + residual vs forecast)
                if has_actual and len(vals) >= 48 and median_val > 0.05:
                    q25 = float(vals.quantile(0.25))
                    q75 = float(vals.quantile(0.75))
                    iqr = max(q75 - q25, 0.05)
                    upper_fence = q75 + 3.0 * iqr
                    residuals = vals - preds
                    res_std = float(residuals.std()) or 0.1

                    spike_mask = (vals > upper_fence) & (residuals > 3.5 * res_std)
                    if int(spike_mask.sum()) >= 2:
                        peak_i = int(residuals[spike_mask].idxmax())
                        row_s = grp.loc[peak_i]
                        dev = float(row_s["actual_kwh"] - row_s["pred_p50"])
                        category_counts["sudden_demand_spike"] += 1
                        events.append({
                            "meter_code": str(meter),
                            "substation": substation,
                            "category": "sudden_demand_spike",
                            "detection_date": pd.Timestamp(row_s["INTERVAL_END_TIME"]).strftime("%Y-%m-%d %H:%M"),
                            "zero_reading_rate": round(hist_zr * 100.0, 1),
                            "missing_intervals": 0,
                            "demand_deviation": round(dev, 3),
                            "supporting_evidence": (
                                f"{int(spike_mask.sum())} interval(s) exceeded IQR upper fence ({upper_fence:.2f} kWh) "
                                f"and +3.5σ forecast residual; max observed {float(row_s['actual_kwh']):.2f} vs "
                                f"predicted {float(row_s['pred_p50']):.2f} kWh."
                            ),
                            "severity": "elevated",
                            "detection_method": "Statistical IQR (Q3 + 3×IQR) + 3.5σ forecast residual",
                            "is_ml_anomaly_model": False,
                        })

                    drop_mask = (vals > 0.0001) & (preds > median_val * 0.6) & (residuals < -3.5 * res_std)
                    if int(drop_mask.sum()) >= 3:
                        min_i = int(residuals[drop_mask].idxmin())
                        row_d = grp.loc[min_i]
                        dev = float(row_d["actual_kwh"] - row_d["pred_p50"])
                        category_counts["unusual_demand_drop"] += 1
                        events.append({
                            "meter_code": str(meter),
                            "substation": substation,
                            "category": "unusual_demand_drop",
                            "detection_date": pd.Timestamp(row_d["INTERVAL_END_TIME"]).strftime("%Y-%m-%d %H:%M"),
                            "zero_reading_rate": round(hist_zr * 100.0, 1),
                            "missing_intervals": 0,
                            "demand_deviation": round(dev, 3),
                            "supporting_evidence": (
                                f"{int(drop_mask.sum())} interval(s) dropped >3.5σ below predicted demand; "
                                f"observed {float(row_d['actual_kwh']):.2f} vs predicted {float(row_d['pred_p50']):.2f} kWh. "
                                f"May indicate partial feeder tripping or load shedding."
                            ),
                            "severity": "warning",
                            "detection_method": "Statistical forecast-residual drop detector (<-3.5σ)",
                            "is_ml_anomaly_model": False,
                        })

            sev_order = {"critical": 0, "elevated": 1, "warning": 2, "info": 3}
            events.sort(key=lambda e: (sev_order.get(e["severity"], 9), -(e["zero_reading_rate"] or 0)))

            return {
                "summary": {
                    "total_flags": len(events),
                    "affected_feeders": len({e["meter_code"] for e in events}),
                    "critical_count": sum(1 for e in events if e["severity"] == "critical"),
                    "warning_count": sum(1 for e in events if e["severity"] == "warning"),
                    "elevated_count": sum(1 for e in events if e["severity"] == "elevated"),
                    "by_category": category_counts,
                },
                "items": events,
            }

        return self.store.cache.get_or_compute("all_anomalies_v1", _compute)
