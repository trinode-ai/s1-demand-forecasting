"""Day-ahead (t - 24h) LightGBM model with P10/P50/P90 quantile bounds via DuckDB."""

import duckdb
import lightgbm as lgb
import numpy as np
import pandas as pd

from config import OUT_DIR, TEAM_ID, TEST_GLOB, TRAIN_GLOB, VAL_GLOB


def build_features_to_parquet(con: duckdb.DuckDBPyConnection) -> tuple[str, str, str]:
    """Create leakage-free day-ahead lag + calendar features in local OUT_DIR."""
    train_feat = str(OUT_DIR / "tmp_train_features.parquet")
    val_feat = str(OUT_DIR / "tmp_val_features.parquet")
    test_feat = str(OUT_DIR / "tmp_test_features.parquet")

    # Combine train + val + test keys into one unified timeline for lag lookup.
    # Only lags >= 1 day (96 x 15-min slots) are used, guaranteeing strict day-ahead compliance.
    con.sql(f"""
    CREATE OR REPLACE TEMP VIEW timeline AS
    SELECT METER_CODE, CAST(INTERVAL_END_TIME AS TIMESTAMP) AS ts, "Int-kWh-I" AS y, 'train' AS split
    FROM read_parquet('{TRAIN_GLOB}')
    UNION ALL
    SELECT METER_CODE, CAST(INTERVAL_END_TIME AS TIMESTAMP) AS ts, "Int-kWh-I" AS y, 'val' AS split
    FROM read_parquet('{VAL_GLOB}')
    UNION ALL
    SELECT METER_CODE, CAST(INTERVAL_END_TIME AS TIMESTAMP) AS ts, NULL::DOUBLE AS y, 'test' AS split
    FROM read_parquet('{TEST_GLOB}');
    """)

    feature_sql = """
    WITH lagged AS (
        SELECT
            METER_CODE,
            ts,
            split,
            y,
            EXTRACT(hour FROM ts) AS hour,
            EXTRACT(minute FROM ts) AS minute,
            EXTRACT(dayofweek FROM ts) AS dow,
            EXTRACT(month FROM ts) AS month,
            CASE WHEN EXTRACT(dayofweek FROM ts) IN (0, 6) THEN 1 ELSE 0 END AS is_weekend,
            LAG(y, 96) OVER (PARTITION BY METER_CODE ORDER BY ts) AS lag_1d,
            LAG(y, 96 * 2) OVER (PARTITION BY METER_CODE ORDER BY ts) AS lag_2d,
            LAG(y, 96 * 7) OVER (PARTITION BY METER_CODE ORDER BY ts) AS lag_7d,
            LAG(y, 96 * 14) OVER (PARTITION BY METER_CODE ORDER BY ts) AS lag_14d,
            LAG(y, 96 * 28) OVER (PARTITION BY METER_CODE ORDER BY ts) AS lag_28d
        FROM timeline
    )
    SELECT
        METER_CODE,
        ts AS INTERVAL_END_TIME,
        split,
        y,
        CAST(HASH(METER_CODE) % 100000 AS INT32) AS meter_hash,
        hour,
        minute,
        dow,
        month,
        is_weekend,
        lag_1d,
        lag_2d,
        lag_7d,
        lag_14d,
        lag_28d,
        (COALESCE(lag_1d, 0) + COALESCE(lag_7d, 0) + COALESCE(lag_28d, 0)) / 3.0 AS lag_mean_3
    FROM lagged
    """

    con.sql(f"COPY ({feature_sql} WHERE split = 'train' AND y IS NOT NULL AND ts >= TIMESTAMP '2025-11-01 00:00:00') TO '{train_feat}' (FORMAT PARQUET)")
    con.sql(f"COPY ({feature_sql} WHERE split = 'val' AND y IS NOT NULL) TO '{val_feat}' (FORMAT PARQUET)")
    con.sql(f"COPY ({feature_sql} WHERE split = 'test') TO '{test_feat}' (FORMAT PARQUET)")
    return train_feat, val_feat, test_feat


FEATURE_COLS = [
    "meter_hash", "hour", "minute", "dow", "month", "is_weekend",
    "lag_1d", "lag_2d", "lag_7d", "lag_14d", "lag_28d", "lag_mean_3",
]


def wape(y_true: np.ndarray, y_pred: np.ndarray) -> float:
    denom = np.sum(np.abs(y_true))
    return float(np.sum(np.abs(y_true - y_pred)) / denom) if denom > 0 else 0.0


def main() -> None:
    con = duckdb.connect()
    print("Building day-ahead features via DuckDB...")
    train_path, val_path, test_path = build_features_to_parquet(con)

    print("Loading train & val...")
    train_df = pd.read_parquet(train_path)
    val_df = pd.read_parquet(val_path)

    X_train, y_train = train_df[FEATURE_COLS], train_df["y"].values
    X_val, y_val = val_df[FEATURE_COLS], val_df["y"].values

    # Point forecast (L1/MAE objective aligns well with WAPE)
    model_p50 = lgb.LGBMRegressor(
        objective="regression_l1",
        n_estimators=600,
        learning_rate=0.05,
        num_leaves=63,
        subsample=0.8,
        colsample_bytree=0.8,
        n_jobs=-1,
        random_state=42,
    )
    model_p50.fit(
        X_train, y_train,
        eval_set=[(X_val, y_val)],
        callbacks=[lgb.early_stopping(50, verbose=True)],
    )

    val_pred = np.clip(model_p50.predict(X_val), 0.0, None)
    val_wape = wape(y_val, val_pred)
    val_mae = float(np.mean(np.abs(y_val - val_pred)))
    peak_mask = (val_df["hour"] >= 18) & (val_df["hour"] <= 22)
    peak_wape = wape(y_val[peak_mask], val_pred[peak_mask])
    print(f"[Val LightGBM] Overall WAPE={val_wape:.4f} | MAE={val_mae:.4f} | Peak (18-22h) WAPE={peak_wape:.4f}")

    # Quantile models for P10 / P90 uncertainty bands
    print("Training P10 & P90 quantile models...")
    q_models = {}
    for alpha in (0.10, 0.90):
        qm = lgb.LGBMRegressor(
            objective="quantile",
            alpha=alpha,
            n_estimators=300,
            learning_rate=0.06,
            num_leaves=47,
            n_jobs=-1,
            random_state=42,
        )
        qm.fit(X_train, y_train)
        q_models[alpha] = qm

    # Generate Test predictions (note: multi-day test horizon uses recursive or available lags)
    print("Generating Stage 2 test predictions...")
    test_df = pd.read_parquet(test_path)
    sub = pd.DataFrame({
        "METER_CODE": test_df["METER_CODE"],
        "INTERVAL_END_TIME": pd.to_datetime(test_df["INTERVAL_END_TIME"]).dt.strftime("%Y-%m-%d %H:%M:%S"),
        "pred_kwh_import": np.clip(model_p50.predict(test_df[FEATURE_COLS]), 0.0, None),
    })
    out_sub = OUT_DIR / f"{TEAM_ID}_S1_predictions.parquet"
    sub.to_parquet(out_sub, index=False)
    print(f"Saved {len(sub):,} rows to {out_sub}")


if __name__ == "__main__":
    main()
