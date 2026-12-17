"""Application configuration for the Electricity Demand Forecasting Platform."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Dict

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv(env_path: Path) -> None:
    """Load key=value pairs from .env without requiring python-dotenv."""
    if not env_path.exists():
        return
    try:
        for raw_line in env_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = val
    except OSError:
        pass


_load_dotenv(PROJECT_ROOT / ".env")


def _resolve_path(env_key: str, default_rel: str, legacy_fallback: str | None = None) -> Path:
    """Resolve configurable path from env var, relative path, or legacy fallback."""
    raw = os.getenv(env_key, "").strip()
    if raw:
        p = Path(raw).expanduser()
        return p if p.is_absolute() else (PROJECT_ROOT / p).resolve()

    rel_candidate = (PROJECT_ROOT / default_rel).resolve()
    if rel_candidate.exists():
        return rel_candidate

    if legacy_fallback:
        legacy_path = Path(legacy_fallback)
        if legacy_path.exists():
            return legacy_path

    return rel_candidate


class AppConfig:
    """Runtime settings for Flask backend and data/model directories."""

    PROJECT_ROOT: Path = PROJECT_ROOT
    DATA_DIR: Path = _resolve_path("S1_DATA_DIR", "data", r"D:\OIE\statement_1")
    OUT_DIR: Path = _resolve_path("S1_OUT_DIR", "local_outputs", r"D:\OIE\local_outputs\P1")
    MODELS_DIR: Path = _resolve_path("S1_MODELS_DIR", "models", None)
    TEAM_ID: str = os.getenv("TEAM_ID", "Trinode-AI").strip() or "Trinode-AI"

    HOST: str = os.getenv("FLASK_HOST", "127.0.0.1")
    PORT: int = int(os.getenv("FLASK_PORT", "5001"))
    DEBUG: bool = os.getenv("FLASK_DEBUG", "false").lower() in {"1", "true", "yes"}
    CACHE_TTL_SECONDS: int = int(os.getenv("CACHE_TTL_SECONDS", "300"))
    MAX_PAGE_SIZE: int = int(os.getenv("MAX_PAGE_SIZE", "500"))
    LOG_LEVEL: str = os.getenv("LOG_LEVEL", "INFO").upper()

    # Odisha electricity tariff reference (OERC FY25-26 Bulk Supply Price)
    BSP_TARIFF_INR_PER_KWH: float = float(os.getenv("BSP_TARIFF_INR_PER_KWH", "3.31"))

    # Major Odisha & Indian festivals/holidays (Oct 2025 - Oct 2026)
    ODISHA_HOLIDAYS = frozenset({
        "2025-10-02", "2025-10-20", "2025-10-21", "2025-11-05", "2025-12-25",
        "2026-01-01", "2026-01-14", "2026-01-26", "2026-02-15", "2026-03-04",
        "2026-03-27", "2026-04-01", "2026-04-14", "2026-05-01", "2026-06-15",
        "2026-07-16", "2026-08-15", "2026-09-04", "2026-09-14", "2026-09-15",
        "2026-10-02", "2026-10-19", "2026-10-20", "2026-10-21",
    })

    @classmethod
    def as_safe_dict(cls) -> Dict[str, object]:
        """Return non-sensitive runtime configuration (never exposes raw local filesystem paths)."""
        return {
            "team_id": cls.TEAM_ID,
            "data_dir_status": "configured" if cls.DATA_DIR.exists() else "missing",
            "out_dir_status": "configured" if cls.OUT_DIR.exists() else "missing",
            "models_dir_status": "configured" if cls.MODELS_DIR.exists() else "missing",
            "cache_ttl_seconds": cls.CACHE_TTL_SECONDS,
            "max_page_size": cls.MAX_PAGE_SIZE,
            "bsp_tariff_inr_per_kwh": cls.BSP_TARIFF_INR_PER_KWH,
            "holidays_tracked": len(cls.ODISHA_HOLIDAYS),
            "forecast_resolution_minutes": 15,
            "intervals_per_day": 96,
            "ensemble_weights": {"lightgbm": 0.50, "catboost": 0.50},
        }
