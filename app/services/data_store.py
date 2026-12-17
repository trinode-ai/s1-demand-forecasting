"""High-performance Parquet data access layer with DuckDB primary + PyArrow/Pandas fallback."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

import numpy as np
import pandas as pd
import pyarrow.dataset as ds
import pyarrow.parquet as pq

from app.config import AppConfig
from app.services.cache import TTLCache
from app.services.validation_service import DataUnavailableError

logger = logging.getLogger(__name__)

try:
    import duckdb  # type: ignore

    HAS_DUCKDB = True
except ImportError:
    duckdb = None
    HAS_DUCKDB = False


def _file_info(path: Optional[Path]) -> Dict[str, Any]:
    if path is None or not path.exists():
        return {
            "exists": False,
            "filename": path.name if path else None,
            "size_mb": None,
            "modified_at": None,
        }
    st = path.stat()
    return {
        "exists": True,
        "filename": path.name,
        "size_mb": round(st.st_size / (1024 * 1024), 2),
        "modified_at": datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).isoformat(),
    }


def _find_col(columns: Sequence[str], candidates: Sequence[str]) -> Optional[str]:
    lower_map = {c.lower().strip(): c for c in columns}
    for cand in candidates:
        if cand.lower() in lower_map:
            return lower_map[cand.lower()]
    return None


class ForecastDataStore:
    """Manages Parquet file discovery, caching, and efficient filtered reads."""

    def __init__(
        self,
        out_dir: Optional[Path] = None,
        data_dir: Optional[Path] = None,
        team_id: Optional[str] = None,
        cache_ttl: Optional[int] = None,
    ) -> None:
        self.out_dir = Path(out_dir) if out_dir is not None else AppConfig.OUT_DIR
        self.data_dir = Path(data_dir) if data_dir is not None else AppConfig.DATA_DIR
        self.team_id = team_id or AppConfig.TEAM_ID
        self.cache = TTLCache(ttl_seconds=cache_ttl or AppConfig.CACHE_TTL_SECONDS)

    # ------------------------------------------------------------------
    # Path discovery
    # ------------------------------------------------------------------
    @property
    def val_path(self) -> Path:
        return self.out_dir / "dashboard_val_forecasts.parquet"

    @property
    def test_path(self) -> Path:
        primary = self.out_dir / f"{self.team_id}_S1_predictions.parquet"
        if primary.exists():
            return primary
        if self.out_dir.exists():
            matches = sorted(self.out_dir.glob("*_S1_predictions.parquet"))
            if matches:
                return matches[0]
        return primary

    @property
    def test_quantiles_path(self) -> Path:
        return self.out_dir / f"{self.team_id}_S1_quantiles.parquet"

    @property
    def feeder_master_path(self) -> Optional[Path]:
        candidates = [
            self.data_dir / "reference" / "feeder_master.parquet",
            self.out_dir / "feeder_master.parquet",
            self.data_dir / "feeder_master.parquet",
        ]
        for p in candidates:
            if p.exists():
                return p
        return None

    @property
    def weather_path(self) -> Path:
        return self.out_dir / "odisha_weather_hourly.parquet"

    @property
    def metrics_json_path(self) -> Path:
        return self.out_dir / "model_metrics.json"

    def has_val_data(self) -> bool:
        return self.val_path.exists()

    def has_test_data(self) -> bool:
        return self.test_path.exists()

    def has_any_forecast_data(self) -> bool:
        return self.has_val_data() or self.has_test_data()

    def require_any_data(self) -> None:
        if not self.has_any_forecast_data():
            raise DataUnavailableError(
                "No forecast Parquet files were found in the configured S1_OUT_DIR directory.",
                missing_files=[self.val_path.name, self.test_path.name],
            )

    def require_val_data(self) -> None:
        if not self.has_val_data():
            raise DataUnavailableError(
                "Validation forecast file (dashboard_val_forecasts.parquet) was not found in S1_OUT_DIR.",
                missing_files=[self.val_path.name],
            )

    def require_test_data(self) -> None:
        if not self.has_test_data():
            raise DataUnavailableError(
                f"Monthly recursive forecast file ({self.test_path.name}) was not found in S1_OUT_DIR.",
                missing_files=[self.test_path.name],
            )

    # ------------------------------------------------------------------
    # Low-level Parquet readers (DuckDB when available, else PyArrow)
    # ------------------------------------------------------------------
    def _read_parquet_filtered(
        self,
        path: Path,
        meter_codes: Optional[Sequence[str]] = None,
        start_time: Optional[datetime] = None,
        end_time: Optional[datetime] = None,
        columns: Optional[List[str]] = None,
    ) -> pd.DataFrame:
        if not path.exists():
            return pd.DataFrame()

        if HAS_DUCKDB:
            con = duckdb.connect(read_only=False)
            try:
                cols_sql = ", ".join(f'"{c}"' for c in columns) if columns else "*"
                clauses = []
                params: List[Any] = []
                if meter_codes:
                    placeholders = ", ".join(["?"] * len(meter_codes))
                    clauses.append(f"METER_CODE IN ({placeholders})")
                    params.extend(list(meter_codes))
                if start_time is not None:
                    clauses.append("CAST(INTERVAL_END_TIME AS TIMESTAMP) >= ?")
                    params.append(start_time)
                if end_time is not None:
                    clauses.append("CAST(INTERVAL_END_TIME AS TIMESTAMP) <= ?")
                    params.append(end_time)
                where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
                sql = f"SELECT {cols_sql} FROM read_parquet(?) {where_sql}"
                return con.execute(sql, [str(path), *params]).df()
            finally:
                con.close()

        # PyArrow dataset fallback with column projection and row-group filtering
        dataset = ds.dataset(str(path), format="parquet")
        avail_cols = set(dataset.schema.names)
        proj = [c for c in columns if c in avail_cols] if columns else None

        filter_expr = None
        if meter_codes and "METER_CODE" in avail_cols:
            filter_expr = ds.field("METER_CODE").isin(list(meter_codes))

        table = dataset.to_table(columns=proj, filter=filter_expr)
        df = table.to_pandas()
        if df.empty:
            return df
        if "INTERVAL_END_TIME" in df.columns:
            df["INTERVAL_END_TIME"] = pd.to_datetime(df["INTERVAL_END_TIME"])
            if start_time is not None:
                df = df[df["INTERVAL_END_TIME"] >= pd.Timestamp(start_time)]
            if end_time is not None:
                df = df[df["INTERVAL_END_TIME"] <= pd.Timestamp(end_time)]
        return df

    def load_val_df(
        self,
        meter_codes: Optional[Sequence[str]] = None,
        start_time: Optional[datetime] = None,
        end_time: Optional[datetime] = None,
        columns: Optional[List[str]] = None,
    ) -> pd.DataFrame:
        if not self.has_val_data():
            return pd.DataFrame()
        df = self._read_parquet_filtered(
            self.val_path,
            meter_codes=meter_codes,
            start_time=start_time,
            end_time=end_time,
            columns=columns,
        )
        if not df.empty and "INTERVAL_END_TIME" in df.columns:
            df["INTERVAL_END_TIME"] = pd.to_datetime(df["INTERVAL_END_TIME"])
        return df

    def load_test_df(
        self,
        meter_codes: Optional[Sequence[str]] = None,
        start_time: Optional[datetime] = None,
        end_time: Optional[datetime] = None,
        columns: Optional[List[str]] = None,
    ) -> pd.DataFrame:
        if not self.has_test_data():
            return pd.DataFrame()
        df = self._read_parquet_filtered(
            self.test_path,
            meter_codes=meter_codes,
            start_time=start_time,
            end_time=end_time,
            columns=columns,
        )
        if not df.empty and "INTERVAL_END_TIME" in df.columns:
            df["INTERVAL_END_TIME"] = pd.to_datetime(df["INTERVAL_END_TIME"])
        return df

    def load_test_quantiles_df(
        self,
        meter_codes: Optional[Sequence[str]] = None,
        start_time: Optional[datetime] = None,
        end_time: Optional[datetime] = None,
    ) -> pd.DataFrame:
        if not self.test_quantiles_path.exists():
            return pd.DataFrame()
        df = self._read_parquet_filtered(
            self.test_quantiles_path,
            meter_codes=meter_codes,
            start_time=start_time,
            end_time=end_time,
        )
        if not df.empty and "INTERVAL_END_TIME" in df.columns:
            df["INTERVAL_END_TIME"] = pd.to_datetime(df["INTERVAL_END_TIME"])
        return df

    def load_feeder_master(self) -> pd.DataFrame:
        """Load and normalize feeder master metadata if available."""

        def _compute() -> pd.DataFrame:
            path = self.feeder_master_path
            if path is None or not path.exists():
                return pd.DataFrame(
                    columns=[
                        "METER_CODE",
                        "circle",
                        "division",
                        "substation",
                        "feeder_name",
                        "multiplying_factor",
                    ]
                )
            raw = pd.read_parquet(path)
            cols = list(raw.columns)
            meter_col = _find_col(cols, ["METER_CODE", "meter_code", "FEEDER_CODE", "feeder_id"])
            if not meter_col:
                logger.warning("feeder_master.parquet found but has no METER_CODE column.")
                return pd.DataFrame(
                    columns=[
                        "METER_CODE",
                        "circle",
                        "division",
                        "substation",
                        "feeder_name",
                        "multiplying_factor",
                    ]
                )

            circle_col = _find_col(cols, ["CIRCLE", "CIRCLE_NAME", "circle", "circle_name"])
            div_col = _find_col(cols, ["DIVISION", "DIVISION_NAME", "division", "division_name"])
            sub_col = _find_col(
                cols,
                [
                    "SUB_STATION",
                    "SUBSTATION",
                    "SUB_STATION_NAME",
                    "SUBSTATION_NAME",
                    "PSS",
                    "PSS_NAME",
                    "substation",
                ],
            )
            name_col = _find_col(cols, ["FEEDER_NAME", "feeder_name", "NAME", "METER_NAME"])
            mf_col = _find_col(cols, ["MULTIPLYING_FACTOR", "MF", "multiplying_factor", "mf"])

            out = pd.DataFrame()
            out["METER_CODE"] = raw[meter_col].astype(str).str.strip()
            out["circle"] = raw[circle_col].astype(str).str.strip() if circle_col else "Unmapped"
            out["division"] = raw[div_col].astype(str).str.strip() if div_col else "Unmapped"
            out["substation"] = raw[sub_col].astype(str).str.strip() if sub_col else "Unmapped"
            out["feeder_name"] = raw[name_col].astype(str).str.strip() if name_col else out["METER_CODE"]
            if mf_col:
                out["multiplying_factor"] = pd.to_numeric(raw[mf_col], errors="coerce")
            else:
                out["multiplying_factor"] = np.nan
            return out.drop_duplicates(subset=["METER_CODE"], keep="first")

        return self.cache.get_or_compute("feeder_master_df", _compute)

    def load_weather_df(self) -> Optional[pd.DataFrame]:
        """Load optional Odisha hourly weather Parquet if available."""

        def _compute() -> Optional[pd.DataFrame]:
            if not self.weather_path.exists():
                return None
            df = pd.read_parquet(self.weather_path)
            if "weather_ts" in df.columns:
                df["weather_ts"] = pd.to_datetime(df["weather_ts"])
            return df

        return self.cache.get_or_compute("weather_df", _compute)

    def load_external_metrics_json(self) -> Optional[Dict[str, Any]]:
        if not self.metrics_json_path.exists():
            return None
        try:
            return json.loads(self.metrics_json_path.read_text(encoding="utf-8"))
        except Exception as exc:
            logger.warning("Failed to parse %s: %s", self.metrics_json_path, exc)
            return None

    # ------------------------------------------------------------------
    # Empirical interval calibration from validation residuals
    # ------------------------------------------------------------------
    def get_calibrated_interval_ratios(self) -> Dict[str, Any]:
        """Compute empirical relative P10/P50 and P90/P50 ratios by hour from validation data.

        Used to provide calibrated prediction intervals for October recursive forecasts when
        explicit test quantile predictions are not saved.
        """

        def _compute() -> Dict[str, Any]:
            if not self.has_val_data():
                return {
                    "calibrated": False,
                    "method": "approximate_heuristic_estimate",
                    "description": (
                        "Approximate ±15% heuristic estimate (validation quantile data unavailable "
                        "for calibration; not a statistically validated confidence interval)."
                    ),
                    "global_low_ratio": 0.85,
                    "global_high_ratio": 1.15,
                    "hourly_ratios": {},
                }

            df = self.load_val_df(
                columns=["INTERVAL_END_TIME", "actual_kwh", "pred_p50", "pred_p10", "pred_p90"]
            )
            if df.empty or "pred_p50" not in df.columns:
                return {
                    "calibrated": False,
                    "method": "approximate_heuristic_estimate",
                    "description": "Approximate ±15% heuristic estimate.",
                    "global_low_ratio": 0.85,
                    "global_high_ratio": 1.15,
                    "hourly_ratios": {},
                }

            valid = df[df["pred_p50"] > 0.05].copy()
            if valid.empty:
                return {
                    "calibrated": False,
                    "method": "approximate_heuristic_estimate",
                    "description": "Approximate ±15% heuristic estimate.",
                    "global_low_ratio": 0.85,
                    "global_high_ratio": 1.15,
                    "hourly_ratios": {},
                }

            valid["hour"] = pd.to_datetime(valid["INTERVAL_END_TIME"]).dt.hour
            # Prefer empirical residual quantiles (actual / pred_p50) for true coverage calibration
            if "actual_kwh" in valid.columns and valid["actual_kwh"].notna().any():
                ratios = valid["actual_kwh"] / valid["pred_p50"]
                valid["ratio"] = ratios.clip(0.0, 3.0)
                hourly = (
                    valid.groupby("hour")["ratio"]
                    .quantile([0.10, 0.90])
                    .unstack()
                    .rename(columns={0.10: "low", 0.90: "high"})
                )
                global_low = float(np.clip(valid["ratio"].quantile(0.10), 0.35, 0.98))
                global_high = float(np.clip(valid["ratio"].quantile(0.90), 1.02, 2.20))
                hourly_map = {
                    int(h): {
                        "low": round(float(np.clip(row["low"], 0.35, 0.98)), 4),
                        "high": round(float(np.clip(row["high"], 1.02, 2.20)), 4),
                    }
                    for h, row in hourly.iterrows()
                }
                return {
                    "calibrated": True,
                    "method": "calibrated_empirical_residual_interval",
                    "description": (
                        "Calibrated hourly P10/P90 prediction interval derived from empirical "
                        "validation residual ratios (actual / pred_p50). Recursive multi-day "
                        "uncertainty widens modestly with forecast horizon."
                    ),
                    "global_low_ratio": round(global_low, 4),
                    "global_high_ratio": round(global_high, 4),
                    "hourly_ratios": hourly_map,
                }

            return {
                "calibrated": False,
                "method": "approximate_heuristic_estimate",
                "description": "Approximate ±15% heuristic estimate.",
                "global_low_ratio": 0.85,
                "global_high_ratio": 1.15,
                "hourly_ratios": {},
            }

        return self.cache.get_or_compute("calibrated_interval_ratios", _compute)

    # ------------------------------------------------------------------
    # Period & freshness metadata
    # ------------------------------------------------------------------
    def _parquet_period_summary(self, path: Path) -> Dict[str, Any]:
        if not path.exists():
            return {"available": False, "rows": 0, "feeders": 0, "start": None, "end": None}
        if HAS_DUCKDB:
            con = duckdb.connect(read_only=False)
            try:
                row = con.execute(
                    """
                    SELECT
                        COUNT(*)::BIGINT,
                        COUNT(DISTINCT METER_CODE)::BIGINT,
                        MIN(CAST(INTERVAL_END_TIME AS TIMESTAMP)),
                        MAX(CAST(INTERVAL_END_TIME AS TIMESTAMP))
                    FROM read_parquet(?)
                    """,
                    [str(path)],
                ).fetchone()
                return {
                    "available": True,
                    "rows": int(row[0] or 0),
                    "feeders": int(row[1] or 0),
                    "start": row[2].strftime("%Y-%m-%d %H:%M:%S") if row[2] else None,
                    "end": row[3].strftime("%Y-%m-%d %H:%M:%S") if row[3] else None,
                }
            finally:
                con.close()

        pf = pq.ParquetFile(str(path))
        total_rows = pf.metadata.num_rows
        df_keys = pd.read_parquet(path, columns=["METER_CODE", "INTERVAL_END_TIME"])
        ts = pd.to_datetime(df_keys["INTERVAL_END_TIME"])
        return {
            "available": True,
            "rows": int(total_rows),
            "feeders": int(df_keys["METER_CODE"].nunique()),
            "start": ts.min().strftime("%Y-%m-%d %H:%M:%S") if not ts.empty else None,
            "end": ts.max().strftime("%Y-%m-%d %H:%M:%S") if not ts.empty else None,
        }

    def status(self) -> Dict[str, Any]:
        """Return comprehensive data freshness, file availability, and pipeline status."""

        def _compute() -> Dict[str, Any]:
            val_info = _file_info(self.val_path)
            test_info = _file_info(self.test_path)
            test_q_info = _file_info(self.test_quantiles_path)
            master_info = _file_info(self.feeder_master_path)
            weather_info = _file_info(self.weather_path)

            val_period = self._parquet_period_summary(self.val_path)
            test_period = self._parquet_period_summary(self.test_path)

            missing_required: List[str] = []
            if not val_info["exists"]:
                missing_required.append(self.val_path.name)
            if not test_info["exists"]:
                missing_required.append(self.test_path.name)

            missing_optional: List[str] = []
            if not master_info["exists"]:
                missing_optional.append("feeder_master.parquet")
            if not weather_info["exists"]:
                missing_optional.append("odisha_weather_hourly.parquet")
            if not test_q_info["exists"]:
                missing_optional.append(self.test_quantiles_path.name)

            mtimes = [
                info["modified_at"]
                for info in (val_info, test_info, test_q_info)
                if info["exists"] and info["modified_at"]
            ]
            latest_gen = max(mtimes) if mtimes else None

            if val_info["exists"] and test_info["exists"]:
                pipeline_status = "ready"
            elif val_info["exists"] or test_info["exists"]:
                pipeline_status = "partial"
            else:
                pipeline_status = "data_missing"

            return {
                "pipeline_status": pipeline_status,
                "query_engine": "duckdb" if HAS_DUCKDB else "pyarrow_pandas",
                "latest_forecast_generated_at": latest_gen,
                "available_periods": {
                    "day_ahead_validation": val_period,
                    "monthly_recursive_test": test_period,
                },
                "files": {
                    "validation_forecasts": val_info,
                    "test_predictions": test_info,
                    "test_quantiles": test_q_info,
                    "feeder_master": master_info,
                    "weather_hourly": weather_info,
                },
                "missing_files": missing_required,
                "missing_optional_files": missing_optional,
                "weather_enabled": weather_info["exists"],
                "feeder_master_enabled": master_info["exists"],
                "cache": self.cache.stats(),
            }

        return self.cache.get_or_compute("data_store_status", _compute, ttl_seconds=30)
