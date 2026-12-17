"""Flask application for the AI-Powered Electricity Demand Forecasting & Grid Planning Platform.

Serves the enterprise web UI and REST APIs backed by precomputed 15-minute Parquet forecasts
from the existing LightGBM + CatBoost ensemble (ml/03_train_v2.py, ml/04_train_v3.py).
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path
from typing import Any, Dict, Optional

from flask import Flask, Response, jsonify, render_template, request
from flask.json.provider import DefaultJSONProvider
import json
import math


def _sanitize_json_value(obj: Any) -> Any:
    if isinstance(obj, float):
        return None if (math.isnan(obj) or math.isinf(obj)) else obj
    if isinstance(obj, dict):
        return {k: _sanitize_json_value(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_sanitize_json_value(v) for v in obj]
    return obj


class StrictJSONProvider(DefaultJSONProvider):
    """RFC 8259 compliant JSON provider that converts NaN/Infinity to null."""

    sort_keys = False

    def dumps(self, obj: Any, **kwargs: Any) -> str:
        kwargs.setdefault("allow_nan", False)
        return json.dumps(_sanitize_json_value(obj), **kwargs)

# Ensure project root is importable when run as `python app/server.py`
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from app.config import AppConfig
from app.services.analytics_service import AnalyticsService
from app.services.anomaly_service import AnomalyService
from app.services.data_store import ForecastDataStore
from app.services.feeder_service import FeederService
from app.services.forecast_service import ForecastService
from app.services.model_eval_service import ModelEvalService
from app.services.model_loader import ModelRegistry
from app.services.report_service import ReportService
from app.services.validation_service import (
    DataUnavailableError,
    ValidationError,
    parse_choice,
    parse_float,
    parse_iso_datetime,
    parse_pagination,
    parse_positive_int,
)


def create_app(
    out_dir: Optional[Path] = None,
    data_dir: Optional[Path] = None,
    models_dir: Optional[Path] = None,
) -> Flask:
    """Create and configure the Flask application with startup-loaded services."""
    logging.basicConfig(
        level=getattr(logging, AppConfig.LOG_LEVEL, logging.INFO),
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    logger = logging.getLogger("trinode.server")

    app = Flask(__name__, template_folder="templates", static_folder="static")
    app.json = StrictJSONProvider(app)
    app.config["JSON_SORT_KEYS"] = False

    store = ForecastDataStore(
        out_dir=out_dir or AppConfig.OUT_DIR,
        data_dir=data_dir or AppConfig.DATA_DIR,
        team_id=AppConfig.TEAM_ID,
        cache_ttl=AppConfig.CACHE_TTL_SECONDS,
    )
    model_registry = ModelRegistry(
        models_dir=models_dir or AppConfig.MODELS_DIR,
        out_dir=store.out_dir,
    )
    model_registry.load_at_startup()

    forecast_svc = ForecastService(store)
    feeder_svc = FeederService(store)
    analytics_svc = AnalyticsService(store, feeder_svc)
    anomaly_svc = AnomalyService(store, feeder_svc)
    model_eval_svc = ModelEvalService(store)
    report_svc = ReportService(
        store, forecast_svc, feeder_svc, analytics_svc, anomaly_svc, model_eval_svc
    )

    # Expose services on app extensions for testability
    app.extensions["trinode"] = {
        "store": store,
        "models": model_registry,
        "forecast": forecast_svc,
        "feeder": feeder_svc,
        "analytics": analytics_svc,
        "anomaly": anomaly_svc,
        "model_eval": model_eval_svc,
        "report": report_svc,
    }

    # ------------------------------------------------------------------
    # Error handlers
    # ------------------------------------------------------------------
    @app.errorhandler(ValidationError)
    def handle_validation_error(err: ValidationError):
        return jsonify(err.to_dict()), err.status_code

    @app.errorhandler(DataUnavailableError)
    def handle_data_unavailable(err: DataUnavailableError):
        return jsonify(err.to_dict()), err.status_code

    @app.errorhandler(404)
    def handle_not_found(_err):
        if request.path.startswith("/api/"):
            return jsonify({"error": "not_found", "message": f"Endpoint '{request.path}' does not exist."}), 404
        return render_template("index.html"), 200

    @app.errorhandler(Exception)
    def handle_unexpected(err: Exception):
        logger.exception("Unhandled error on %s: %s", request.path, err)
        return jsonify({"error": "internal_server_error", "message": "An unexpected error occurred while processing the request."}), 500

    # ------------------------------------------------------------------
    # Frontend shell & health check
    # ------------------------------------------------------------------
    @app.route("/")
    def index():
        return render_template("index.html")

    @app.route("/api/health")
    def api_health():
        return jsonify({"status": "ok", "service": "trinode-gridtwin-s1"})

    # ------------------------------------------------------------------
    # 1. Dashboard Overview (& legacy /api/kpis)
    # ------------------------------------------------------------------
    @app.route("/api/dashboard/overview")
    def api_dashboard_overview():
        forecast_type = parse_choice(
            request.args.get("forecast_type"),
            "forecast_type",
            {"auto", "day_ahead", "monthly_recursive", "val", "test"},
            default="auto",
        )
        return jsonify(analytics_svc.get_dashboard_overview(forecast_type=forecast_type))

    @app.route("/api/kpis")
    def api_kpis_legacy():
        overview = analytics_svc.get_dashboard_overview(forecast_type="auto")
        return jsonify({
            "n_feeders": overview["n_feeders"],
            "n_rows": overview["n_rows"],
            "wape": overview["wape"],
            "mae": overview["mae"],
            "total_actual_mwh": overview["total_actual_mwh"],
            "total_pred_mwh": overview["total_forecast_mwh"],
            "n_flagged_feeders": overview["n_abnormal_feeders"],
            "forecast_generation_status": overview["forecast_generation_status"],
        })

    # ------------------------------------------------------------------
    # 2. Feeder List & 3. Individual Feeder Detail & Comparison
    # ------------------------------------------------------------------
    @app.route("/api/feeders")
    def api_feeders():
        page, page_size = parse_pagination(
            request.args.get("page"),
            request.args.get("page_size"),
            default_size=50,
            max_size=AppConfig.MAX_PAGE_SIZE,
        )
        sort_by = parse_choice(
            request.args.get("sort_by"),
            "sort_by",
            {
                "meter_code",
                "avg_kwh",
                "daily_avg_kwh",
                "peak_pred_kwh",
                "zero_rate",
                "feeder_wape",
                "variability_cv",
                "circle",
                "division",
                "substation",
            },
            default="peak_pred_kwh",
        )
        sort_dir = parse_choice(
            request.args.get("sort_dir"), "sort_dir", {"asc", "desc"}, default="desc"
        )
        return jsonify(
            feeder_svc.list_feeders(
                search=request.args.get("search"),
                circle=request.args.get("circle"),
                division=request.args.get("division"),
                substation=request.args.get("substation"),
                sort_by=sort_by,
                sort_dir=sort_dir,
                page=page,
                page_size=page_size,
            )
        )

    @app.route("/api/feeders/compare")
    def api_feeders_compare():
        raw_meters = request.args.get("meters", "")
        meters = [m.strip() for m in raw_meters.split(",") if m.strip()]
        forecast_type = parse_choice(
            request.args.get("forecast_type"),
            "forecast_type",
            {"day_ahead", "monthly_recursive", "val", "test"},
            default="day_ahead",
        )
        return jsonify(feeder_svc.compare_feeders(meters, forecast_type=forecast_type))

    @app.route("/api/feeders/<path:meter_code>")
    def api_feeder_detail(meter_code: str):
        return jsonify(feeder_svc.get_feeder_detail(meter_code.strip()))

    # ------------------------------------------------------------------
    # 4. Demand Forecast (15-min / hourly / daily), Monthly, Uncertainty
    # ------------------------------------------------------------------
    @app.route("/api/forecast")
    def api_forecast():
        meter_code = request.args.get("meter_code") or request.args.get("meter")
        start_time = parse_iso_datetime(request.args.get("start_time"), "start_time")
        end_time = parse_iso_datetime(request.args.get("end_time"), "end_time")
        if start_time and end_time and end_time < start_time:
            raise ValidationError("end_time must be >= start_time.", field="end_time")

        forecast_horizon = parse_choice(
            request.args.get("forecast_horizon"),
            "forecast_horizon",
            {"15min", "hourly", "daily"},
            default="15min",
        )
        forecast_type = parse_choice(
            request.args.get("forecast_type"),
            "forecast_type",
            {"auto", "day_ahead", "monthly_recursive", "monthly", "val", "test"},
            default="auto",
        )
        days_raw = request.args.get("days")
        days = parse_positive_int(days_raw, "days", default=7, min_val=1, max_val=90) if days_raw else (None if (start_time or end_time) else 7)
        page, page_size = parse_pagination(
            request.args.get("page"),
            request.args.get("page_size"),
            default_size=96,
            max_size=AppConfig.MAX_PAGE_SIZE,
        )
        sort_by = parse_choice(
            request.args.get("sort_by"),
            "sort_by",
            {"timestamp", "meter_code", "predicted_kwh", "lower_bound", "upper_bound"},
            default="timestamp",
        )
        sort_dir = parse_choice(
            request.args.get("sort_dir"), "sort_dir", {"asc", "desc"}, default="asc"
        )
        return jsonify(
            forecast_svc.get_forecast(
                meter_code=meter_code,
                start_time=start_time,
                end_time=end_time,
                forecast_horizon=forecast_horizon,
                forecast_type=forecast_type,
                days=days,
                page=page,
                page_size=page_size,
                search=request.args.get("search"),
                sort_by=sort_by,
                sort_dir=sort_dir,
            )
        )

    @app.route("/api/series")
    def api_series_legacy():
        meter = request.args.get("meter")
        split = parse_choice(request.args.get("split"), "split", {"val", "test"}, default="val")
        days = parse_positive_int(request.args.get("days"), "days", default=7, min_val=1, max_val=31)
        res = forecast_svc.get_forecast(
            meter_code=meter or "ALL",
            forecast_horizon="15min",
            forecast_type="monthly_recursive" if split == "test" else "day_ahead",
            days=days,
            page=1,
            page_size=1,
        )
        return jsonify({
            "meter": res["meter_code"],
            "split": split,
            "labels": res["series"]["labels"],
            "actual": res["series"]["actual"],
            "p50": res["series"]["predicted"],
            "p10": res["series"]["lower_bound"],
            "p90": res["series"]["upper_bound"],
            "interval_method": res["interval_method"],
        })

    @app.route("/api/forecast/monthly")
    def api_forecast_monthly():
        meter_code = request.args.get("meter_code") or "ALL"
        return jsonify(forecast_svc.get_monthly_summary(meter_code=meter_code))

    @app.route("/api/forecast/uncertainty")
    def api_forecast_uncertainty():
        forecast_type = parse_choice(
            request.args.get("forecast_type"),
            "forecast_type",
            {"auto", "day_ahead", "monthly_recursive", "val", "test"},
            default="auto",
        )
        return jsonify(forecast_svc.get_uncertainty_summary(forecast_type=forecast_type))

    @app.route("/api/test/lookup", methods=["GET", "POST"])
    def api_test_lookup():
        if request.method == "GET":
            meter_code = request.args.get("meter_code") or ""
            date_str = request.args.get("date")
            time_str = request.args.get("time")
            if date_str:
                parse_iso_datetime(date_str, "date")
            return jsonify(
                forecast_svc.lookup_test_single(
                    meter_code=meter_code, date_str=date_str, time_str=time_str
                )
            )

        # POST: supports multipart CSV upload, JSON csv_text, JSON queries list, or single JSON lookup
        import csv
        import io

        csv_text = None
        if "file" in request.files and request.files["file"].filename:
            csv_text = request.files["file"].read().decode("utf-8", errors="replace")
        else:
            payload: Dict[str, Any] = request.get_json(silent=True) or {}
            if "csv_text" in payload and str(payload["csv_text"]).strip():
                csv_text = str(payload["csv_text"])
            elif "queries" in payload and isinstance(payload["queries"], list):
                return jsonify(forecast_svc.lookup_test_batch(payload["queries"]))
            elif "meter_code" in payload:
                date_str = payload.get("date")
                if date_str:
                    parse_iso_datetime(str(date_str), "date")
                return jsonify(
                    forecast_svc.lookup_test_single(
                        meter_code=str(payload.get("meter_code") or ""),
                        date_str=str(date_str) if date_str else None,
                        time_str=str(payload.get("time")) if payload.get("time") else None,
                    )
                )
            else:
                raise ValidationError(
                    "Provide 'meter_code' (+ optional 'date', 'time'), 'queries', 'csv_text', or upload a CSV 'file'."
                )

        # Parse CSV lines (supports with or without header: METER_CODE, INTERVAL_END_TIME)
        queries = []
        reader = csv.reader(io.StringIO(csv_text))
        for row in reader:
            cols = [c.strip() for c in row if c.strip() != ""]
            if len(cols) < 2:
                continue
            if cols[0].lower() in {"meter_code", "feeder_code", "meter"}:
                continue
            queries.append({"meter_code": cols[0], "timestamp": cols[1]})
        return jsonify(forecast_svc.lookup_test_batch(queries))

    # ------------------------------------------------------------------
    # 5. Peak Demand Analysis & 6. Hierarchy Aggregation & Planning
    # ------------------------------------------------------------------
    @app.route("/api/analytics/peak")
    def api_analytics_peak():
        forecast_type = parse_choice(
            request.args.get("forecast_type"),
            "forecast_type",
            {"auto", "day_ahead", "monthly_recursive", "val", "test"},
            default="auto",
        )
        date_str = request.args.get("date")
        if date_str:
            parse_iso_datetime(date_str, "date")
        return jsonify(
            analytics_svc.get_peak_analysis(
                forecast_type=forecast_type,
                date_str=date_str,
                meter_code=request.args.get("meter_code"),
                circle=request.args.get("circle"),
                division=request.args.get("division"),
                substation=request.args.get("substation"),
            )
        )

    @app.route("/api/analytics/aggregation")
    def api_analytics_aggregation():
        level = parse_choice(
            request.args.get("level"),
            "level",
            {"substation", "division", "circle"},
            default="substation",
        )
        forecast_type = parse_choice(
            request.args.get("forecast_type"),
            "forecast_type",
            {"auto", "day_ahead", "monthly_recursive", "val", "test"},
            default="auto",
        )
        date_str = request.args.get("date")
        if date_str:
            parse_iso_datetime(date_str, "date")
        return jsonify(
            analytics_svc.get_hierarchy_aggregation(
                level=level, forecast_type=forecast_type, date_str=date_str
            )
        )

    @app.route("/api/analytics/planning", methods=["GET", "POST"])
    def api_analytics_planning():
        payload: Dict[str, Any] = request.get_json(silent=True) or {}
        supply_raw = payload.get("available_supply_mw", request.args.get("available_supply_mw"))
        supply_mw = parse_float(supply_raw, "available_supply_mw", default=10.0, min_val=0.0, max_val=100000.0)
        forecast_type = parse_choice(
            str(payload.get("forecast_type") or request.args.get("forecast_type") or "auto"),
            "forecast_type",
            {"auto", "day_ahead", "monthly_recursive", "val", "test"},
            default="auto",
        )
        date_str = payload.get("date") or request.args.get("date")
        if date_str:
            parse_iso_datetime(str(date_str), "date")
        return jsonify(
            analytics_svc.simulate_power_purchase(
                available_supply_mw=supply_mw,
                forecast_type=forecast_type,
                date_str=str(date_str) if date_str else None,
            )
        )

    # ------------------------------------------------------------------
    # 7. Abnormal Feeder Monitoring (& legacy /api/alerts)
    # ------------------------------------------------------------------
    @app.route("/api/anomalies")
    def api_anomalies():
        category = parse_choice(
            request.args.get("category"),
            "category",
            {
                "all",
                "historical_zero_rate",
                "suspected_outage",
                "missing_meter_readings",
                "unusual_demand_drop",
                "sudden_demand_spike",
            },
            default="all",
        )
        severity = parse_choice(
            request.args.get("severity"),
            "severity",
            {"all", "critical", "elevated", "warning"},
            default="all",
        )
        page, page_size = parse_pagination(
            request.args.get("page"),
            request.args.get("page_size"),
            default_size=50,
            max_size=AppConfig.MAX_PAGE_SIZE,
        )
        return jsonify(
            anomaly_svc.get_anomalies(
                category=category,
                severity=severity,
                search=request.args.get("search"),
                page=page,
                page_size=page_size,
            )
        )

    @app.route("/api/alerts")
    def api_alerts_legacy():
        res = anomaly_svc.get_anomalies(page=1, page_size=15)
        return jsonify(res["items"])

    # ------------------------------------------------------------------
    # 8. Model Performance, Explainability & Live Local Inference
    # ------------------------------------------------------------------
    @app.route("/api/model/performance")
    def api_model_performance():
        return jsonify(model_eval_svc.get_performance())

    @app.route("/api/model/predict", methods=["POST"])
    def api_model_predict():
        payload: Dict[str, Any] = request.get_json(silent=True) or {}
        return jsonify(model_registry.predict_live(payload))

    # ------------------------------------------------------------------
    # 9. Reports & Exports (CSV, Excel, PDF)
    # ------------------------------------------------------------------
    @app.route("/api/reports/types")
    def api_report_types():
        return jsonify({
            "report_types": [
                {"id": k, "label": v} for k, v in ReportService.REPORT_TYPES.items()
            ],
            "formats": ["csv", "excel", "pdf"],
        })

    def _serve_report(fmt: str) -> Response:
        report_type = parse_choice(
            request.args.get("report_type"),
            "report_type",
            set(ReportService.REPORT_TYPES.keys()),
            default="daily",
        )
        forecast_type = parse_choice(
            request.args.get("forecast_type"),
            "forecast_type",
            {"auto", "day_ahead", "monthly_recursive", "val", "test"},
            default="auto",
        )
        date_str = request.args.get("date")
        if date_str:
            parse_iso_datetime(date_str, "date")
        payload, mimetype, filename = report_svc.generate(
            report_type=report_type,
            fmt=fmt,
            meter_code=request.args.get("meter_code"),
            forecast_type=forecast_type,
            date_str=date_str,
        )
        return Response(
            payload,
            mimetype=mimetype,
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    @app.route("/api/reports/csv")
    def api_report_csv():
        return _serve_report("csv")

    @app.route("/api/reports/excel")
    def api_report_excel():
        return _serve_report("excel")

    @app.route("/api/reports/pdf")
    def api_report_pdf():
        return _serve_report("pdf")

    # ------------------------------------------------------------------
    # 10. Forecast Generation Status & Settings
    # ------------------------------------------------------------------
    @app.route("/api/forecast/status")
    def api_forecast_status():
        data_status = store.status()
        model_status = model_registry.status()
        return jsonify({
            "pipeline_status": data_status["pipeline_status"],
            "query_engine": data_status["query_engine"],
            "latest_forecast_generated_at": data_status["latest_forecast_generated_at"],
            "available_periods": data_status["available_periods"],
            "missing_files": data_status["missing_files"],
            "missing_optional_files": data_status["missing_optional_files"],
            "files": data_status["files"],
            "weather_enabled": data_status["weather_enabled"],
            "feeder_master_enabled": data_status["feeder_master_enabled"],
            "model_availability": model_status,
            "cache": data_status["cache"],
        })

    @app.route("/api/settings")
    def api_settings():
        return jsonify({
            "config": AppConfig.as_safe_dict(),
            "status": store.status(),
            "models": model_registry.status(),
        })

    @app.route("/api/cache/clear", methods=["POST"])
    def api_cache_clear():
        store.cache.clear()
        return jsonify({"cleared": True, "message": "In-memory query cache cleared."})

    return app


app = create_app()

if __name__ == "__main__":
    app.run(host=AppConfig.HOST, port=AppConfig.PORT, debug=AppConfig.DEBUG)
