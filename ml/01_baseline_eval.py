"""Evaluate 7-day and 28-day lag baselines on Val (Aug-Sep 2026) using DuckDB."""

import duckdb
from config import TEST_GLOB, TRAIN_GLOB, VAL_GLOB


def eval_lag_baseline(con: duckdb.DuckDBPyConnection, lag_days: int) -> None:
    """Compute WAPE, MAE, and RMSE for a simple same-slot lag baseline."""
    query = f"""
    WITH all_obs AS (
        SELECT METER_CODE, CAST(INTERVAL_END_TIME AS TIMESTAMP) AS ts, "Int-kWh-I" AS y
        FROM read_parquet('{TRAIN_GLOB}')
        WHERE CAST(INTERVAL_END_TIME AS TIMESTAMP) >= TIMESTAMP '2026-07-01 00:00:00'
        UNION ALL
        SELECT METER_CODE, CAST(INTERVAL_END_TIME AS TIMESTAMP) AS ts, "Int-kWh-I" AS y
        FROM read_parquet('{VAL_GLOB}')
    ),
    val_scored AS (
        SELECT
            v.METER_CODE,
            v.ts,
            v.y AS actual,
            COALESCE(p.y, 0.0) AS pred
        FROM all_obs v
        LEFT JOIN all_obs p
            ON v.METER_CODE = p.METER_CODE
            AND p.ts = v.ts - INTERVAL '{lag_days} days'
        WHERE v.ts >= TIMESTAMP '2026-08-01 00:00:00'
          AND v.y IS NOT NULL
    )
    SELECT
        COUNT(*) AS n_rows,
        SUM(ABS(actual - pred)) / NULLIF(SUM(ABS(actual)), 0) AS wape,
        AVG(ABS(actual - pred)) AS mae,
        SQRT(AVG(POWER(actual - pred, 2))) AS rmse
    FROM val_scored
    """
    row = con.sql(query).fetchall()[0]
    n_rows, wape, mae, rmse = row
    print(f"[Baseline lag={lag_days:2d}d] rows={n_rows:,} | WAPE={wape:.4f} | MAE={mae:.4f} | RMSE={rmse:.4f}")


def main() -> None:
    con = duckdb.connect()
    print("=== Problem 1 Baseline Evaluation (Val: Aug-Sep 2026) ===")
    eval_lag_baseline(con, 28)
    eval_lag_baseline(con, 7)

    test_count = con.sql(f"SELECT COUNT(*), COUNT(DISTINCT (METER_CODE, INTERVAL_END_TIME)) FROM read_parquet('{TEST_GLOB}')").fetchall()[0]
    print(f"[Test keys] total_rows={test_count[0]:,} | distinct_keys={test_count[1]:,}")


if __name__ == "__main__":
    main()
