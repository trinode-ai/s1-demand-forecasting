"""Flask Control-Room Dashboard for Problem 1: 11 kV Feeder Demand Forecasting."""

from datetime import datetime, timedelta
import math
import os
from pathlib import Path
import duckdb
from flask import Flask, jsonify, render_template, request

OUT_DIR = Path(os.getenv("S1_OUT_DIR", r"D:\OIE\local_outputs\P1"))
VAL_PARQUET = str(OUT_DIR / "dashboard_val_forecasts.parquet")
TEST_PARQUET = str(OUT_DIR / "Trinode-AI_S1_predictions.parquet")

app = Flask(__name__)


def has_real_data() -> bool:
    return Path(VAL_PARQUET).exists()


def get_con() -> duckdb.DuckDBPyConnection:
    return duckdb.connect(read_only=False)


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/kpis")
def api_kpis():
    if not has_real_data():
        return jsonify({
            "n_feeders": 1435,
            "n_rows": 6257729,
            "wape": 0.1640,
            "baseline_wape": 0.2810,
            "improvement_pct": 41.6,
            "mae": 0.1840,
            "total_actual_mwh": 7025.0,
            "total_pred_mwh": 7010.0,
            "n_flagged_feeders": 42,
            "mode": "synthetic_mock",
        })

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
    if not has_real_data():
        return jsonify([
            {"meter_code": f"MOCK_FDR_{i:03d}", "avg_kwh": 1.2 + i * 0.3, "peak_pred_kwh": 3.5 + i * 0.6, "zero_rate": 0.02 * i, "feeder_wape": 0.14 + 0.01 * i}
            for i in range(1, 16)
        ])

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

    if not has_real_data():
        start = datetime(2026, 10, 1 if split == "test" else 1) if split == "test" else datetime(2026, 8, 1)
        n = days * 96
        labels = [(start + timedelta(minutes=15 * i)).strftime("%Y-%m-%d %H:%M") for i in range(n)]
        p50 = [round(1.8 + 0.9 * math.sin(2 * math.pi * (i % 96) / 96 - 1.2), 3) for i in range(n)]
        p10 = [round(max(0.0, v * 0.82), 3) for v in p50]
        p90 = [round(v * 1.18, 3) for v in p50]
        actual = [None if split == "test" else round(max(0.0, v + 0.12 * math.cos(i)), 3) for i, v in enumerate(p50)]
        return jsonify({"meter": meter or "MOCK_FDR_001", "split": split, "labels": labels, "actual": actual, "p50": p50, "p10": p10, "p90": p90})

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
    if not has_real_data():
        return jsonify([
            {"meter_code": f"MOCK_FDR_{i:03d}", "zero_rate_pct": 22.0 + i * 3.5, "max_pred_kwh": 2.4 + i * 0.2, "feeder_wape": 0.19}
            for i in range(1, 8)
        ])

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
