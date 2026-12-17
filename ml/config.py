"""Shared local paths for Problem 1 (kept strictly outside git)."""

import os
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
_ENV_FILE = _PROJECT_ROOT / ".env"
if _ENV_FILE.exists():
    for _raw in _ENV_FILE.read_text(encoding="utf-8").splitlines():
        _line = _raw.strip()
        if not _line or _line.startswith("#") or "=" not in _line:
            continue
        _k, _v = _line.split("=", 1)
        _k, _v = _k.strip(), _v.strip().strip('"').strip("'")
        if _k and _k not in os.environ:
            os.environ[_k] = _v


def _resolve_dir(env_key: str, default_path: str) -> Path:
    raw = os.getenv(env_key, default_path).strip()
    p = Path(raw).expanduser()
    return p if p.is_absolute() else (_PROJECT_ROOT / p).resolve()


DATA_DIR = _resolve_dir("S1_DATA_DIR", r"D:\OIE\statement_1")
OUT_DIR = _resolve_dir("S1_OUT_DIR", r"D:\OIE\local_outputs\P1")
OUT_DIR.mkdir(parents=True, exist_ok=True)

TRAIN_GLOB = str(DATA_DIR / "train" / "feeder_load_survey" / "*.parquet")
VAL_GLOB = str(DATA_DIR / "val" / "feeder_load_survey" / "*.parquet")
TEST_GLOB = str(DATA_DIR / "test" / "feeder_load_survey" / "*.parquet")
FEEDER_MASTER_PATH = str(DATA_DIR / "reference" / "feeder_master.parquet")

TEAM_ID = os.getenv("TEAM_ID", "Trinode-AI")
