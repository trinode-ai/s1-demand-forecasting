"""Flask Control-Room Dashboard for Problem 1: 11 kV Feeder Demand Forecasting."""

import os
from pathlib import Path
import duckdb
from flask import Flask, jsonify, render_template, request

OUT_DIR = Path(os.getenv("S1_OUT_DIR", r"D:\OIE\local_outputs\P1"))
VAL_PARQUET = str(OUT_DIR / "dashboard_val_forecasts.parquet")
TEST_PARQUET = str(OUT_DIR / "Trinode-AI_S1_predictions.parquet")

app = Flask(__name__)


def get_con() -> duckdb.DuckDBPyConnection:
    return duckdb.connect(read_only=False)


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/kpis")
def api_kpis():
    con = get_con()
    row = con.sql(f"""
        SELECT
            COUNT(DISTINCT METER_CODE) AS n_feeders,
            COUNT(*) AS n_rows,
            SUM(ABS(actual_kwh - pred_p50)) / NULLIF(SUM(ABS(actual_kwh)), 0) AS wape,
            AVG(ABS(actual_kwh - pred_p50)) AS mae,
            SUM(actual_kwh) / 1000.0 AS total_actual_mwh,
            SUM(pred_p50) / 1000.0 AS total_pred_mwh
        FROM read_parquet('{VAL_PARQUET}')
    """).fetchall()[0]

    n_flagged = con.sql(f"""
        SELECT COUNT(DISTINCT METER_CODE)
        FROM read_parquet('{VAL_PARQUET}')
        WHERE zero_rate > 0.25
    """).fetchall()[0][0]

    baseline_wape = 0.2810
    wape_val = float(row[2] or 0.0)
    improvement_pct = ((baseline_wape - wape_val) / baseline_wape) * 100.0

    return jsonify({
        "n_feeders": int(row[0]),
        "n_rows": int(row[1]),
        "wape": round(wape_val, 4),
        "baseline_wape": baseline_wape,
        "improvement_pct": round(improvement_pct, 1),
        "mae": round(float(row[3] or 0.0), 4),
        "total_actual_mwh": round(float(row[4] or 0.0), 1),
        "total_pred_mwh": round(float(row[5] or 0.0), 1),
        "n_flagged_feeders": int(n_flagged),
    })


@app.route("/api/feeders")
def api_feeders():
    con = get_con()
    rows = con.sql(f"""
        SELECT
            METER_CODE,
            AVG(actual_kwh) AS avg_kwh,
            MAX(pred_p50) AS peak_pred_kwh,
            MAX(zero_rate) AS zero_rate,
            SUM(ABS(actual_kwh - pred_p50)) / NULLIF(SUM(ABS(actual_kwh)), 0) AS feeder_wape
        FROM read_parquet('{VAL_PARQUET}')
        GROUP BY METER_CODE
        ORDER BY peak_pred_kwh DESC
        LIMIT 100
    """).fetchall()
    return jsonify([
        {
            "meter_code": r[0],
            "avg_kwh": round(float(r[1] or 0), 3),
            "peak_pred_kwh": round(float(r[2] or 0), 3),
            "zero_rate": round(float(r[3] or 0), 3),
            "feeder_wape": round(float(r[4] or 0), 4) if r[4] is not None else None,
        }
        for r in rows
    ])


@app.route("/api/series")
def api_series():
    meter = request.args.get("meter", "")
    split = request.args.get("split", "val")
    days = int(request.args.get("days", 7))
    con = get_con()

    if not meter:
        meter = con.sql(f"SELECT METER_CODE FROM read_parquet('{VAL_PARQUET}') LIMIT 1").fetchall()[0][0]

    if split == "test" and Path(TEST_PARQUET).exists():
        rows = con.sql(f"""
            SELECT
                CAST(INTERVAL_END_TIME AS VARCHAR) AS ts,
                NULL::DOUBLE AS actual,
                pred_kwh_import AS p50,
                pred_kwh_import * 0.85 AS p10,
                pred_kwh_import * 1.15 AS p90
            FROM read_parquet('{TEST_PARQUET}')
            WHERE METER_CODE = ?
            ORDER BY INTERVAL_END_TIME
            LIMIT {days * 96}
        """, [meter]).fetchall()
    else:
        rows = con.sql(f"""
            SELECT
                STRFTIME(CAST(INTERVAL_END_TIME AS TIMESTAMP), '%Y-%m-%d %H:%M') AS ts,
                actual_kwh AS actual,
                pred_p50 AS p50,
                pred_p10 AS p10,
                pred_p90 AS p90
            FROM read_parquet('{VAL_PARQUET}')
            WHERE METER_CODE = ?
            ORDER BY INTERVAL_END_TIME
            LIMIT {days * 96}
        """, [meter]).fetchall()

    return jsonify({
        "meter": meter,
        "split": split,
        "labels": [r[0] for r in rows],
        "actual": [round(float(r[1]), 4) if r[1] is not None else None for r in rows],
        "p50": [round(float(r[2]), 4) for r in rows],
        "p10": [round(float(r[3]), 4) for r in rows],
        "p90": [round(float(r[4]), 4) for r in rows],
    })


@app.route("/api/alerts")
def api_alerts():
    con = get_con()
    rows = con.sql(f"""
        SELECT
            METER_CODE,
            MAX(zero_rate) AS zero_rate,
            MAX(pred_p50) AS max_pred,
            SUM(ABS(actual_kwh - pred_p50)) / NULLIF(SUM(ABS(actual_kwh)), 0) AS feeder_wape
        FROM read_parquet('{VAL_PARQUET}')
        GROUP BY METER_CODE
        HAVING MAX(zero_rate) > 0.20
        ORDER BY zero_rate DESC
        LIMIT 15
    """).fetchall()
    return jsonify([
        {
            "meter_code": r[0],
            "zero_rate_pct": round(float(r[1]) * 100, 1),
            "max_pred_kwh": round(float(r[2] or 0), 2),
            "feeder_wape": round(float(r[3] or 0), 3) if r[3] is not None else None,
        }
        for r in rows
    ])


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5001, debug=False)
