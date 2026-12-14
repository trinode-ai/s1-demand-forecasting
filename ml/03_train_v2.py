"""P1 v2: Meter-slot profiles, Odisha weather/festivals, LightGBM + CatBoost GPU, and recursive Oct 2026 inference."""

from datetime import date
import duckdb
import lightgbm as lgb
import numpy as np
import pandas as pd

from config import FEEDER_MASTER_PATH, OUT_DIR, TEAM_ID, TEST_GLOB, TRAIN_GLOB, VAL_GLOB

try:
    from catboost import CatBoostRegressor
    HAS_CATBOOST = True
except ImportError:
    HAS_CATBOOST = False


# Major Odisha & Indian festivals/holidays (Oct 2025 - Oct 2026)
ODISHA_HOLIDAYS = {
    "2025-10-02", "2025-10-20", "2025-10-21", "2025-11-05", "2025-12-25",
    "2026-01-01", "2026-01-14", "2026-01-26", "2026-02-15", "2026-03-04",
    "2026-03-27", "2026-04-01", "2026-04-14", "2026-05-01", "2026-06-15",
    "2026-07-16", "2026-08-15", "2026-09-04", "2026-09-14", "2026-09-15",
    "2026-10-02", "2026-10-19", "2026-10-20", "2026-10-21",
}


FEATURE_COLS = [
    "meter_hash", "hour", "minute", "dow", "month", "is_weekend", "is_holiday",
    "sin_hour", "cos_hour", "sin_dow", "cos_dow",
    "meter_slot_mean", "meter_dow_hour_mean", "meter_std", "meter_zero_rate",
    "lag_1d", "lag_2d", "lag_7d", "lag_14d", "lag_28d", "lag_mean_3",
    "temp_c", "humidity", "apparent_temp_c", "precip_mm",
]


def wape(y_true: np.ndarray, y_pred: np.ndarray) -> float:
    denom = np.sum(np.abs(y_true))
    return float(np.sum(np.abs(y_true - y_pred)) / denom) if denom > 0 else 0.0


def build_base_tables(con: duckdb.DuckDBPyConnection) -> tuple[str, str, str, str]:
    """Build train-only meter profiles + feature tables in OUT_DIR."""
    weather_path = OUT_DIR / "odisha_weather_hourly.parquet"
    has_weather = weather_path.exists()

    con.sql(f"""
    CREATE OR REPLACE TEMP VIEW raw_train AS
    SELECT METER_CODE, CAST(INTERVAL_END_TIME AS TIMESTAMP) AS ts, CAST("Int-kWh-I" AS FLOAT) AS y
    FROM read_parquet('{TRAIN_GLOB}')
    WHERE "Int-kWh-I" IS NOT NULL;

    CREATE OR REPLACE TEMP VIEW meter_slot_stats AS
    SELECT
        METER_CODE,
        EXTRACT(hour FROM ts) AS hour,
        EXTRACT(minute FROM ts) AS minute,
        AVG(y)::FLOAT AS meter_slot_mean
    FROM raw_train
    GROUP BY 1, 2, 3;

    CREATE OR REPLACE TEMP VIEW meter_dow_stats AS
    SELECT
        METER_CODE,
        EXTRACT(dayofweek FROM ts) AS dow,
        EXTRACT(hour FROM ts) AS hour,
        AVG(y)::FLOAT AS meter_dow_hour_mean
    FROM raw_train
    GROUP BY 1, 2, 3;

    CREATE OR REPLACE TEMP VIEW meter_global_stats AS
    SELECT
        METER_CODE,
        COALESCE(STDDEV_SAMP(y), 0.0)::FLOAT AS meter_std,
        AVG(CASE WHEN y <= 0.0001 THEN 1.0 ELSE 0.0 END)::FLOAT AS meter_zero_rate
    FROM raw_train
    GROUP BY 1;
    """)

    if has_weather:
        con.sql(f"""
        CREATE OR REPLACE TEMP VIEW weather_hourly AS
        SELECT
            CAST(weather_ts AS TIMESTAMP) AS wts,
            temperature_2m AS temp_c,
            relative_humidity_2m AS humidity,
            apparent_temperature AS apparent_temp_c,
            precipitation AS precip_mm
        FROM read_parquet('{str(weather_path)}');
        """)
    else:
        con.sql("""
        CREATE OR REPLACE TEMP VIEW weather_hourly AS
        SELECT TIMESTAMP '2025-01-01 00:00:00' AS wts,
               NULL::FLOAT AS temp_c, NULL::FLOAT AS humidity,
               NULL::FLOAT AS apparent_temp_c, NULL::FLOAT AS precip_mm
        WHERE FALSE;
        """)

    holidays_sql = ", ".join(f"DATE '{d}'" for d in sorted(ODISHA_HOLIDAYS))

    con.sql(f"""
    CREATE OR REPLACE TEMP VIEW timeline AS
    SELECT METER_CODE, CAST(INTERVAL_END_TIME AS TIMESTAMP) AS ts, CAST("Int-kWh-I" AS FLOAT) AS y, 'train' AS split
    FROM read_parquet('{TRAIN_GLOB}')
    UNION ALL
    SELECT METER_CODE, CAST(INTERVAL_END_TIME AS TIMESTAMP) AS ts, CAST("Int-kWh-I" AS FLOAT) AS y, 'val' AS split
    FROM read_parquet('{VAL_GLOB}')
    UNION ALL
    SELECT METER_CODE, CAST(INTERVAL_END_TIME AS TIMESTAMP) AS ts, NULL::FLOAT AS y, 'test' AS split
    FROM read_parquet('{TEST_GLOB}');
    """)

    feature_sql = f"""
    WITH lagged AS (
        SELECT
            METER_CODE,
            ts,
            split,
            y,
            EXTRACT(hour FROM ts)::INT AS hour,
            EXTRACT(minute FROM ts)::INT AS minute,
            EXTRACT(dayofweek FROM ts)::INT AS dow,
            EXTRACT(month FROM ts)::INT AS month,
            CASE WHEN EXTRACT(dayofweek FROM ts) IN (0, 6) THEN 1 ELSE 0 END AS is_weekend,
            CASE WHEN CAST(ts AS DATE) IN ({holidays_sql}) THEN 1 ELSE 0 END AS is_holiday,
            LAG(y, 96) OVER (PARTITION BY METER_CODE ORDER BY ts)::FLOAT AS lag_1d,
            LAG(y, 96 * 2) OVER (PARTITION BY METER_CODE ORDER BY ts)::FLOAT AS lag_2d,
            LAG(y, 96 * 7) OVER (PARTITION BY METER_CODE ORDER BY ts)::FLOAT AS lag_7d,
            LAG(y, 96 * 14) OVER (PARTITION BY METER_CODE ORDER BY ts)::FLOAT AS lag_14d,
            LAG(y, 96 * 28) OVER (PARTITION BY METER_CODE ORDER BY ts)::FLOAT AS lag_28d
        FROM timeline
    )
    SELECT
        l.METER_CODE,
        l.ts AS INTERVAL_END_TIME,
        l.split,
        l.y,
        CAST(HASH(l.METER_CODE) % 100000 AS INT32) AS meter_hash,
        l.hour,
        l.minute,
        l.dow,
        l.month,
        l.is_weekend,
        l.is_holiday,
        SIN(2 * PI() * (l.hour + l.minute / 60.0) / 24.0)::FLOAT AS sin_hour,
        COS(2 * PI() * (l.hour + l.minute / 60.0) / 24.0)::FLOAT AS cos_hour,
        SIN(2 * PI() * l.dow / 7.0)::FLOAT AS sin_dow,
        COS(2 * PI() * l.dow / 7.0)::FLOAT AS cos_dow,
        ms.meter_slot_mean,
        md.meter_dow_hour_mean,
        mg.meter_std,
        mg.meter_zero_rate,
        l.lag_1d,
        l.lag_2d,
        l.lag_7d,
        l.lag_14d,
        l.lag_28d,
        ((COALESCE(l.lag_1d, ms.meter_slot_mean, 0) + COALESCE(l.lag_7d, ms.meter_slot_mean, 0) + COALESCE(l.lag_28d, ms.meter_slot_mean, 0)) / 3.0)::FLOAT AS lag_mean_3,
        w.temp_c,
        w.humidity,
        w.apparent_temp_c,
        w.precip_mm
    FROM lagged l
    LEFT JOIN meter_slot_stats ms ON l.METER_CODE = ms.METER_CODE AND l.hour = ms.hour AND l.minute = ms.minute
    LEFT JOIN meter_dow_stats md ON l.METER_CODE = md.METER_CODE AND l.dow = md.dow AND l.hour = md.hour
    LEFT JOIN meter_global_stats mg ON l.METER_CODE = mg.METER_CODE
    LEFT JOIN weather_hourly w ON DATE_TRUNC('hour', l.ts) = w.wts
    """

    train_p = str(OUT_DIR / "v2_train.parquet")
    val_p = str(OUT_DIR / "v2_val.parquet")
    sep_end_p = str(OUT_DIR / "v2_sep_history.parquet")
    test_p = str(OUT_DIR / "v2_test.parquet")

    con.sql(f"COPY ({feature_sql} WHERE split = 'train' AND y IS NOT NULL AND ts >= TIMESTAMP '2025-11-01 00:00:00') TO '{train_p}' (FORMAT PARQUET)")
    con.sql(f"COPY ({feature_sql} WHERE split = 'val' AND y IS NOT NULL) TO '{val_p}' (FORMAT PARQUET)")
    con.sql(f"COPY (SELECT METER_CODE, ts AS INTERVAL_END_TIME, y FROM timeline WHERE ts >= TIMESTAMP '2026-09-01 00:00:00' AND ts < TIMESTAMP '2026-10-01 00:00:00' AND y IS NOT NULL) TO '{sep_end_p}' (FORMAT PARQUET)")
    con.sql(f"COPY ({feature_sql} WHERE split = 'test') TO '{test_p}' (FORMAT PARQUET)")
    return train_p, val_p, sep_end_p, test_p


def recursive_month_predict(
    df_month: pd.DataFrame,
    history_df: pd.DataFrame,
    predict_fn,
) -> np.ndarray:
    """Predict a full month day-by-day, updating lag_1d/lag_2d/lag_7d/lag_14d/lag_28d recursively."""
    df_month = df_month.copy()
    df_month["ts"] = pd.to_datetime(df_month["INTERVAL_END_TIME"])
    df_month["date"] = df_month["ts"].dt.date

    # Map (METER_CODE, ts) -> known/predicted y
    hist_map = pd.Series(
        history_df["y"].values,
        index=pd.MultiIndex.from_arrays([history_df["METER_CODE"], pd.to_datetime(history_df["INTERVAL_END_TIME"])]),
    ).to_dict()

    preds = np.zeros(len(df_month), dtype="float32")
    for day in sorted(df_month["date"].unique()):
        mask = df_month["date"] == day
        chunk = df_month.loc[mask].copy()
        meters = chunk["METER_CODE"].values
        tss = chunk["ts"].values

        for lag_name, d_days in [("lag_1d", 1), ("lag_2d", 2), ("lag_7d", 7), ("lag_14d", 14), ("lag_28d", 28)]:
            shifted = pd.to_datetime(tss) - pd.Timedelta(days=d_days)
            vals = np.array([hist_map.get((m, t), np.nan) for m, t in zip(meters, shifted)], dtype="float32")
            # Keep already-known values if non-null, otherwise fill from recursive history
            cur = chunk[lag_name].values.astype("float32")
            chunk[lag_name] = np.where(np.isnan(cur), vals, cur)

        chunk["lag_mean_3"] = (
            np.nan_to_num(chunk["lag_1d"].values, nan=chunk["meter_slot_mean"].fillna(0).values)
            + np.nan_to_num(chunk["lag_7d"].values, nan=chunk["meter_slot_mean"].fillna(0).values)
            + np.nan_to_num(chunk["lag_28d"].values, nan=chunk["meter_slot_mean"].fillna(0).values)
        ) / 3.0

        day_pred = np.clip(predict_fn(chunk[FEATURE_COLS]), 0.0, None).astype("float32")
        preds[mask.values] = day_pred

        for m, t, p in zip(meters, pd.to_datetime(tss), day_pred):
            hist_map[(m, t)] = float(p)

    return preds


def main() -> None:
    con = duckdb.connect()
    print("Building v2 features (profiles + Odisha weather + festivals)...")
    train_p, val_p, sep_end_p, test_p = build_base_tables(con)

    train_df = pd.read_parquet(train_p)
    val_df = pd.read_parquet(val_p)

    X_train, y_train = train_df[FEATURE_COLS], train_df["y"].values
    X_val, y_val = val_df[FEATURE_COLS], val_df["y"].values

    print("Training LightGBM v2 (CPU)...")
    lgb_model = lgb.LGBMRegressor(
        objective="regression_l1",
        n_estimators=900,
        learning_rate=0.05,
        num_leaves=95,
        subsample=0.8,
        colsample_bytree=0.8,
        n_jobs=-1,
        random_state=42,
    )
    lgb_model.fit(
        X_train, y_train,
        eval_set=[(X_val, y_val)],
        callbacks=[lgb.early_stopping(60, verbose=True)],
    )
    lgb_val_pred = np.clip(lgb_model.predict(X_val), 0.0, None)
    print(f"[Val LightGBM v2] WAPE={wape(y_val, lgb_val_pred):.4f} | MAE={np.mean(np.abs(y_val - lgb_val_pred)):.4f}")

    cb_model = None
    if HAS_CATBOOST:
        print("Training CatBoost v2 on RTX 3050 GPU...")
        cb_model = CatBoostRegressor(
            loss_function="MAE",
            iterations=1200,
            learning_rate=0.06,
            depth=7,
            task_type="GPU",
            random_seed=42,
            verbose=200,
        )
        cb_model.fit(X_train, y_train, eval_set=(X_val, y_val), early_stopping_rounds=80)
        cb_val_pred = np.clip(cb_model.predict(X_val), 0.0, None)
        ens_val_pred = 0.5 * lgb_val_pred + 0.5 * cb_val_pred
        print(f"[Val CatBoost GPU] WAPE={wape(y_val, cb_val_pred):.4f}")
        print(f"[Val Ensemble 50/50] WAPE={wape(y_val, ens_val_pred):.4f} | MAE={np.mean(np.abs(y_val - ens_val_pred)):.4f}")

    def predict_fn(X: pd.DataFrame) -> np.ndarray:
        p = np.clip(lgb_model.predict(X), 0.0, None)
        if cb_model is not None:
            p = 0.5 * p + 0.5 * np.clip(cb_model.predict(X), 0.0, None)
        return p

    # Quantile bounds for dashboard (P10 / P90)
    print("Training P10 & P90 quantile models...")
    q10 = lgb.LGBMRegressor(objective="quantile", alpha=0.10, n_estimators=350, learning_rate=0.06, num_leaves=63, n_jobs=-1, random_state=42)
    q90 = lgb.LGBMRegressor(objective="quantile", alpha=0.90, n_estimators=350, learning_rate=0.06, num_leaves=63, n_jobs=-1, random_state=42)
    q10.fit(X_train, y_train)
    q90.fit(X_train, y_train)

    # Recursive Test Prediction for Oct 2026 (no NaN lags on Oct 2..31!)
    print("Running recursive day-by-day prediction for Oct 2026...")
    sep_hist = pd.read_parquet(sep_end_p)
    test_df = pd.read_parquet(test_p)
    test_preds = recursive_month_predict(test_df, sep_hist, predict_fn)

    sub = pd.DataFrame({
        "METER_CODE": test_df["METER_CODE"],
        "INTERVAL_END_TIME": pd.to_datetime(test_df["INTERVAL_END_TIME"]).dt.strftime("%Y-%m-%d %H:%M:%S"),
        "pred_kwh_import": test_preds,
    })
    out_sub = OUT_DIR / f"{TEAM_ID}_S1_predictions.parquet"
    sub.to_parquet(out_sub, index=False)
    print(f"Saved recursive Stage 2 predictions ({len(sub):,} rows) to {out_sub}")

    # Export lightweight UI summary for Satyabrata & Trupti's Flask dashboard
    val_out = pd.DataFrame({
        "METER_CODE": val_df["METER_CODE"],
        "INTERVAL_END_TIME": val_df["INTERVAL_END_TIME"],
        "actual_kwh": val_df["y"],
        "pred_p50": predict_fn(X_val),
        "pred_p10": np.clip(q10.predict(X_val), 0.0, None),
        "pred_p90": np.clip(q90.predict(X_val), 0.0, None),
        "zero_rate": val_df["meter_zero_rate"],
    })
    val_out.to_parquet(OUT_DIR / "dashboard_val_forecasts.parquet", index=False)
    print(f"Saved dashboard UI data to {OUT_DIR / 'dashboard_val_forecasts.parquet'}")


if __name__ == "__main__":
    main()
