"""Shared local paths for Problem 1 (kept strictly outside git)."""

import os
from pathlib import Path

DATA_DIR = Path(os.getenv("S1_DATA_DIR", r"D:\OIE\statement_1"))
OUT_DIR = Path(os.getenv("S1_OUT_DIR", r"D:\OIE\local_outputs\P1"))
OUT_DIR.mkdir(parents=True, exist_ok=True)

TRAIN_GLOB = str(DATA_DIR / "train" / "feeder_load_survey" / "*.parquet")
VAL_GLOB = str(DATA_DIR / "val" / "feeder_load_survey" / "*.parquet")
TEST_GLOB = str(DATA_DIR / "test" / "feeder_load_survey" / "*.parquet")
FEEDER_MASTER_PATH = str(DATA_DIR / "reference" / "feeder_master.parquet")

TEAM_ID = os.getenv("TEAM_ID", "Trinode-AI")
