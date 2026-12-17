"""Startup model loader service.

Discovers and loads any serialized LightGBM / CatBoost models once at startup,
subject to available files and memory, so API requests never reload models.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)


class ModelRegistry:
    """Manages ML model artifacts and pipeline metadata."""

    MODEL_PATTERNS = ("*.txt", "*.lgb", "*.cbm", "*.pkl", "*.joblib", "*.model")

    def __init__(self, models_dir: Path, out_dir: Path) -> None:
        self.models_dir = models_dir
        self.out_dir = out_dir
        self._loaded_models: Dict[str, Any] = {}
        self._metadata: List[Dict[str, Any]] = []
        self._startup_loaded_at: Optional[str] = None

    def load_at_startup(self) -> None:
        """Scan configured directories and load supported serialized models once."""
        self._loaded_models.clear()
        self._metadata.clear()
        self._startup_loaded_at = datetime.now(timezone.utc).isoformat()

        search_dirs = []
        for candidate in (self.models_dir, self.out_dir, self.out_dir / "models"):
            if candidate and candidate.exists() and candidate not in search_dirs:
                search_dirs.append(candidate)

        seen_paths: set[Path] = set()
        for directory in search_dirs:
            for pattern in self.MODEL_PATTERNS:
                for path in sorted(directory.glob(pattern)):
                    if not path.is_file() or path in seen_paths:
                        continue
                    # Skip non-model text files
                    if path.suffix.lower() == ".txt" and "lgb" not in path.stem.lower() and "model" not in path.stem.lower():
                        continue
                    seen_paths.add(path)
                    self._try_load_model(path)

        logger.info(
            "ModelRegistry startup scan complete: %d model artifact(s) discovered, %d loaded in memory.",
            len(self._metadata),
            len(self._loaded_models),
        )

    def _try_load_model(self, path: Path) -> None:
        stat = path.stat()
        ext = path.suffix.lower()
        entry: Dict[str, Any] = {
            "name": path.stem,
            "filename": path.name,
            "format": ext.lstrip("."),
            "size_mb": round(stat.st_size / (1024 * 1024), 2),
            "modified_at": datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat(),
            "loaded": False,
            "engine": "unknown",
        }
        try:
            if ext in {".txt", ".lgb"}:
                import lightgbm as lgb

                booster = lgb.Booster(model_file=str(path))
                self._loaded_models[path.stem] = booster
                entry["loaded"] = True
                entry["engine"] = "LightGBM"
            elif ext == ".cbm":
                from catboost import CatBoostRegressor

                model = CatBoostRegressor()
                model.load_model(str(path))
                self._loaded_models[path.stem] = model
                entry["loaded"] = True
                entry["engine"] = "CatBoost"
            elif ext in {".pkl", ".joblib"}:
                import joblib

                obj = joblib.load(path)
                self._loaded_models[path.stem] = obj
                entry["loaded"] = True
                entry["engine"] = type(obj).__name__
        except Exception as exc:  # pragma: no cover - defensive
            logger.warning("Could not load model artifact %s: %s", path.name, exc)
            entry["load_error"] = str(exc)

        self._metadata.append(entry)

    def get_model(self, name: str) -> Optional[Any]:
        return self._loaded_models.get(name)

    def has_live_models(self) -> bool:
        return len(self._loaded_models) > 0

    def predict_live(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Run live inference with startup-loaded LightGBM / CatBoost models on user inputs.

        Constructs the exact 30-feature v3 vector from ml/04_train_v3.py without reloading models.
        """
        import hashlib
        import math
        import numpy as np
        import pandas as pd
        from app.config import AppConfig
        from app.services.validation_service import DataUnavailableError, parse_float, parse_iso_datetime

        if not self._loaded_models:
            raise DataUnavailableError(
                "No serialized LightGBM or CatBoost model files are loaded in memory. "
                "Run `python ml/04_train_v3.py` locally (or place lgbm_v3.txt / catboost_v3.cbm in models/) "
                "and restart Flask to enable live on-demand inference.",
                missing_files=["models/lgbm_v3.txt", "models/catboost_v3.cbm"],
            )

        meter_code = str(payload.get("meter_code") or "CUSTOM_FEEDER").strip()
        ts_str = str(payload.get("timestamp") or "2026-10-01 19:30:00").strip()
        dt = parse_iso_datetime(ts_str, "timestamp")
        assert dt is not None

        hour = dt.hour
        minute = dt.minute
        # Match DuckDB dayofweek convention (Sun=0 .. Sat=6)
        dow = (dt.weekday() + 1) % 7
        month = dt.month
        is_weekend = 1 if dow in (0, 6) else 0
        is_holiday = 1 if dt.strftime("%Y-%m-%d") in AppConfig.ODISHA_HOLIDAYS else 0

        sin_hour = math.sin(2.0 * math.pi * (hour + minute / 60.0) / 24.0)
        cos_hour = math.cos(2.0 * math.pi * (hour + minute / 60.0) / 24.0)
        sin_dow = math.sin(2.0 * math.pi * dow / 7.0)
        cos_dow = math.cos(2.0 * math.pi * dow / 7.0)

        # Deterministic hash for meter_hash
        meter_hash = int(hashlib.md5(meter_code.encode("utf-8")).hexdigest()[:8], 16) % 100000

        lag_1d = parse_float(payload.get("lag_1d"), "lag_1d", default=2.0, min_val=0.0)
        lag_1d_m15 = parse_float(payload.get("lag_1d_m15"), "lag_1d_m15", default=lag_1d, min_val=0.0)
        lag_1d_m30 = parse_float(payload.get("lag_1d_m30"), "lag_1d_m30", default=lag_1d, min_val=0.0)
        lag_2d = parse_float(payload.get("lag_2d"), "lag_2d", default=lag_1d, min_val=0.0)
        lag_7d = parse_float(payload.get("lag_7d"), "lag_7d", default=lag_1d, min_val=0.0)
        lag_14d = parse_float(payload.get("lag_14d"), "lag_14d", default=lag_7d, min_val=0.0)
        lag_21d = parse_float(payload.get("lag_21d"), "lag_21d", default=lag_7d, min_val=0.0)
        lag_28d = parse_float(payload.get("lag_28d"), "lag_28d", default=lag_7d, min_val=0.0)

        meter_slot_mean = parse_float(payload.get("meter_slot_mean"), "meter_slot_mean", default=lag_7d, min_val=0.0)
        meter_dow_hour_mean = parse_float(payload.get("meter_dow_hour_mean"), "meter_dow_hour_mean", default=meter_slot_mean, min_val=0.0)
        meter_std = parse_float(payload.get("meter_std"), "meter_std", default=max(0.1, meter_slot_mean * 0.25), min_val=0.0)
        meter_zero_rate = parse_float(payload.get("meter_zero_rate"), "meter_zero_rate", default=0.02, min_val=0.0, max_val=1.0)

        lag_1d_slope = lag_1d - lag_1d_m30
        slot_4w_mean = (lag_7d + lag_14d + lag_21d + lag_28d) / 4.0
        lag_mean_3 = (lag_1d + lag_7d + lag_28d) / 3.0

        def _opt_float(key: str) -> float:
            raw = payload.get(key)
            if raw is None or str(raw).strip() == "":
                return float("nan")
            return parse_float(raw, key)

        feature_row = {
            "meter_hash": meter_hash,
            "hour": hour,
            "minute": minute,
            "dow": dow,
            "month": month,
            "is_weekend": is_weekend,
            "is_holiday": is_holiday,
            "sin_hour": sin_hour,
            "cos_hour": cos_hour,
            "sin_dow": sin_dow,
            "cos_dow": cos_dow,
            "meter_slot_mean": meter_slot_mean,
            "meter_dow_hour_mean": meter_dow_hour_mean,
            "meter_std": meter_std,
            "meter_zero_rate": meter_zero_rate,
            "lag_1d": lag_1d,
            "lag_1d_m15": lag_1d_m15,
            "lag_1d_m30": lag_1d_m30,
            "lag_1d_slope": lag_1d_slope,
            "lag_2d": lag_2d,
            "lag_7d": lag_7d,
            "lag_14d": lag_14d,
            "lag_21d": lag_21d,
            "lag_28d": lag_28d,
            "slot_4w_mean": slot_4w_mean,
            "lag_mean_3": lag_mean_3,
            "temp_c": _opt_float("temp_c"),
            "humidity": _opt_float("humidity"),
            "apparent_temp_c": _opt_float("apparent_temp_c"),
            "precip_mm": _opt_float("precip_mm"),
        }
        X = pd.DataFrame([feature_row])

        lgb_pred = None
        cb_pred = None
        models_used: List[str] = []

        for name, model in self._loaded_models.items():
            cls_name = type(model).__name__
            if cls_name == "Booster":
                # LightGBM Booster
                n_feat = model.num_feature()
                X_use = X.iloc[:, :n_feat] if n_feat <= X.shape[1] else X
                val = float(np.clip(model.predict(X_use)[0], 0.0, None))
                lgb_pred = round(val, 4)
                models_used.append(f"LightGBM ({name})")
            elif "CatBoost" in cls_name:
                val = float(np.clip(model.predict(X)[0], 0.0, None))
                cb_pred = round(val, 4)
                models_used.append(f"CatBoost ({name})")

        preds = [p for p in (lgb_pred, cb_pred) if p is not None]
        if not preds:
            raise DataUnavailableError("Loaded model artifacts do not support tabular demand prediction.")

        ens = round(float(np.mean(preds)), 4)
        return {
            "meter_code": meter_code,
            "timestamp": dt.strftime("%Y-%m-%d %H:%M:%S"),
            "ensemble_pred_kwh": ens,
            "avg_power_kw": round(ens * 4.0, 3),
            "lightgbm_pred_kwh": lgb_pred,
            "catboost_pred_kwh": cb_pred,
            "models_used": models_used,
            "inference_source": "local_in_memory_ml_models",
        }

    def status(self) -> Dict[str, Any]:
        """Return safe model availability summary (never exposes raw file paths or weights)."""
        return {
            "startup_loaded_at": self._startup_loaded_at,
            "loaded_in_memory_count": len(self._loaded_models),
            "discovered_artifacts": self._metadata,
            "architecture": {
                "point_forecast_ensemble": "50% LightGBM (regression_l1) + 50% CatBoost GPU (MAE)",
                "uncertainty_models": "LightGBM Quantile Regressors (alpha=0.10, alpha=0.90) from 03_train_v2.py",
                "day_ahead_pipeline": "ml/04_train_v3.py (lags >= 24h + ramp + 4-week same-slot mean + optional weather)",
                "monthly_recursive_pipeline": "recursive_month_predict (day-by-day feedback loop for Oct 2026)",
                "inference_mode": "precomputed_parquet_primary_with_startup_model_cache",
            },
        }
