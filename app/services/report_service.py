"""Report and export service supporting CSV, Excel (.xlsx), and PDF (.pdf).

Uses openpyxl / reportlab when installed and provides clean zero-dependency valid
OOXML (.xlsx) and PDF 1.4 generators as built-in fallbacks so exports always succeed.
"""

from __future__ import annotations

import csv
import io
import zipfile
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple
from xml.sax.saxutils import escape as xml_escape

from app.services.analytics_service import AnalyticsService
from app.services.anomaly_service import AnomalyService
from app.services.data_store import ForecastDataStore
from app.services.feeder_service import FeederService
from app.services.forecast_service import ForecastService
from app.services.model_eval_service import ModelEvalService
from app.services.validation_service import ValidationError


def _pdf_escape(text: str) -> str:
    # Keep printable ASCII for built-in PDF Helvetica font
    safe = text.encode("latin-1", errors="replace").decode("latin-1")
    return safe.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _build_minimal_pdf(title: str, metadata_lines: List[str], headers: List[str], rows: List[List[str]], footer_notes: List[str]) -> bytes:
    """Build a valid multi-page PDF 1.4 document with zero external dependencies."""
    lines_per_page = 46
    all_lines: List[Tuple[str, bool]] = []
    all_lines.append((title, True))
    all_lines.append(("=" * min(92, max(40, len(title) + 4)), False))
    for m in metadata_lines:
        all_lines.append((m, False))
    all_lines.append(("", False))

    if headers:
        col_w = max(10, min(22, int(88 / max(1, len(headers)))))
        hdr_line = " | ".join(str(h)[:col_w].ljust(col_w) for h in headers)
        all_lines.append((hdr_line, True))
        all_lines.append(("-" * min(96, len(hdr_line)), False))
        for r in rows[:200]:
            line = " | ".join(str(c)[:col_w].ljust(col_w) for c in r)
            all_lines.append((line, False))
        if len(rows) > 200:
            all_lines.append((f"... ({len(rows) - 200} additional rows truncated in PDF; use CSV/Excel for full table)", False))

    all_lines.append(("", False))
    all_lines.append(("DATA QUALITY WARNINGS & MODEL LIMITATIONS", True))
    for note in footer_notes:
        # Wrap long notes to ~90 chars
        words = note.split()
        cur = ""
        for w in words:
            if len(cur) + len(w) + 1 > 90:
                all_lines.append((cur, False))
                cur = w
            else:
                cur = f"{cur} {w}".strip()
        if cur:
            all_lines.append((cur, False))

    pages = [all_lines[i : i + lines_per_page] for i in range(0, len(all_lines), lines_per_page)] or [[(title, True)]]

    objects: List[bytes] = []
    # 1: Catalog, 2: Pages, 3: Font Regular (Courier), 4: Font Bold (Courier-Bold)
    objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    page_obj_nums: List[int] = []
    next_id = 5
    page_entries: List[Tuple[int, int, bytes]] = []

    for page_lines in pages:
        content_id = next_id
        page_id = next_id + 1
        next_id += 2
        page_obj_nums.append(page_id)

        stream_cmds = ["BT", "36 792 Td", "13 TL"]
        for text, is_bold in page_lines:
            font = "/F2 9 Tf" if is_bold else "/F1 8.5 Tf"
            stream_cmds.append(font)
            stream_cmds.append(f"({_pdf_escape(text)}) Tj T*")
        stream_cmds.append("ET")
        stream_bytes = "\n".join(stream_cmds).encode("latin-1", errors="replace")
        page_entries.append((content_id, page_id, stream_bytes))

    kids_str = " ".join(f"{pid} 0 R" for pid in page_obj_nums)
    objects.append(f"<< /Type /Pages /Kids [{kids_str}] /Count {len(page_obj_nums)} >>".encode("ascii"))
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier >>")
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier-Bold >>")

    for content_id, page_id, stream_bytes in page_entries:
        objects.append(
            f"<< /Length {len(stream_bytes)} >>\nstream\n".encode("ascii")
            + stream_bytes
            + b"\nendstream"
        )
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 842] "
            f"/Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> /Contents {content_id} 0 R >>".encode("ascii")
        )

    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets: List[int] = [0]
    for idx, obj in enumerate(objects, start=1):
        offsets.append(out.tell())
        out.write(f"{idx} 0 obj\n".encode("ascii"))
        out.write(obj)
        out.write(b"\nendobj\n")

    xref_pos = out.tell()
    out.write(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    out.write(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        out.write(f"{off:010d} 00000 n \n".encode("ascii"))
    out.write(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii")
    )
    return out.getvalue()


def _build_minimal_xlsx(sheet_name: str, metadata_rows: List[List[str]], headers: List[str], rows: List[List[Any]]) -> bytes:
    """Build a valid OOXML .xlsx workbook with zero external dependencies."""
    all_rows: List[List[Any]] = []
    all_rows.extend(metadata_rows)
    all_rows.append([])
    if headers:
        all_rows.append(headers)
    all_rows.extend(rows)

    def _col_letter(n: int) -> str:
        s = ""
        while n > 0:
            n, r = divmod(n - 1, 26)
            s = chr(65 + r) + s
        return s

    row_xml_parts: List[str] = []
    for r_idx, row in enumerate(all_rows, start=1):
        cells_xml: List[str] = []
        for c_idx, val in enumerate(row, start=1):
            ref = f"{_col_letter(c_idx)}{r_idx}"
            if val is None or val == "":
                continue
            if isinstance(val, (int, float)) and not isinstance(val, bool):
                cells_xml.append(f'<c r="{ref}"><v>{val}</v></c>')
            else:
                text = xml_escape(str(val))
                cells_xml.append(f'<c r="{ref}" t="inlineStr"><is><t>{text}</t></is></c>')
        row_xml_parts.append(f'<row r="{r_idx}">{"".join(cells_xml)}</row>')

    sheet_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f'<sheetData>{"".join(row_xml_parts)}</sheetData>'
        "</worksheet>"
    )
    safe_sheet = xml_escape(sheet_name[:31] or "Report")
    workbook_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        f'<sheets><sheet name="{safe_sheet}" sheetId="1" r:id="rId1"/></sheets>'
        "</workbook>"
    )
    rels_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
        "</Relationships>"
    )
    wb_rels_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
        "</Relationships>"
    )
    content_types_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        "</Types>"
    )

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types_xml)
        zf.writestr("_rels/.rels", rels_xml)
        zf.writestr("xl/workbook.xml", workbook_xml)
        zf.writestr("xl/_rels/workbook.xml.rels", wb_rels_xml)
        zf.writestr("xl/worksheets/sheet1.xml", sheet_xml)
    return buf.getvalue()


class ReportService:
    """Generates structured CSV, Excel, and PDF reports for all 8 operational report types."""

    REPORT_TYPES = {
        "daily": "Daily Demand Forecast Report",
        "monthly": "Monthly Recursive Demand Forecast Report",
        "feeder": "Feeder-Wise Forecast Report",
        "peak": "Peak Demand Analysis Report",
        "substation": "Substation Demand Aggregation Report",
        "division": "Division Demand Aggregation Report",
        "anomalies": "Abnormal Feeder & Data Quality Report",
        "model_performance": "Model Performance & Validation Report",
    }

    def __init__(
        self,
        store: ForecastDataStore,
        forecast_service: ForecastService,
        feeder_service: FeederService,
        analytics_service: AnalyticsService,
        anomaly_service: AnomalyService,
        model_eval_service: ModelEvalService,
    ) -> None:
        self.store = store
        self.forecast_service = forecast_service
        self.feeder_service = feeder_service
        self.analytics_service = analytics_service
        self.anomaly_service = anomaly_service
        self.model_eval_service = model_eval_service

    def _collect_report_data(
        self,
        report_type: str,
        meter_code: Optional[str] = None,
        forecast_type: str = "auto",
        date_str: Optional[str] = None,
    ) -> Tuple[str, List[str], List[str], List[List[Any]], List[str]]:
        if report_type not in self.REPORT_TYPES:
            raise ValidationError(
                f"Invalid report_type '{report_type}'. Choose from: {', '.join(sorted(self.REPORT_TYPES))}.",
                field="report_type",
            )

        generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
        title = self.REPORT_TYPES[report_type]
        methodology = (
            "50% LightGBM (regression_l1) + 50% CatBoost GPU (MAE) ensemble at 15-min resolution "
            "(96 intervals/day); P10/P90 quantile bounds on validation; calibrated/recursive intervals on Oct 2026."
        )
        limitations = [
            "Model predicts 15-minute active energy import (Int-kWh-I) only; does not predict export energy, reactive power, or voltage.",
            "October 2026 monthly forecasts are generated recursively day-by-day; forecast uncertainty widens over multi-week horizons.",
            "Abnormality flags are rule-based and statistical (zero-rate, missing intervals, IQR/residual); verify against planned shutdowns or meter replacement.",
            "Power purchase and hierarchy summaries are planning estimates, not automated SLDC dispatch instructions.",
        ]

        meta = [
            f"Generated At: {generated_at}",
            f"Report Type: {title}",
            f"Forecast Mode: {forecast_type}",
            f"Methodology: {methodology}",
        ]

        if report_type == "daily":
            res = self.forecast_service.get_forecast(
                meter_code=meter_code,
                forecast_horizon="15min",
                forecast_type=forecast_type,
                days=1,
                page=1,
                page_size=500,
            )
            meta.append(f"Selected Feeder: {res['meter_code']}")
            meta.append(f"Interval Method: {res['interval_method']} — {res['interval_note']}")
            meta.append(f"Peak 15-min Demand: {res['summary'].get('peak_predicted_kwh', 0)} kWh at {res['summary'].get('peak_timestamp')}")
            headers = ["Meter Code", "Timestamp", "Predicted kWh", "Avg Power kW", "Actual kWh", "Lower Bound", "Upper Bound", "Status"]
            rows = [
                [
                    r["meter_code"], r["timestamp"], r["predicted_kwh"], r["avg_power_kw"],
                    "" if r["actual_kwh"] is None else r["actual_kwh"],
                    r["lower_bound"], r["upper_bound"], r["forecast_status"],
                ]
                for r in res["rows"]
            ]
            return title, meta, headers, rows, limitations

        if report_type == "monthly":
            res = self.forecast_service.get_monthly_summary(meter_code=meter_code)
            meta.append(f"Selected Feeder: {res['meter_code']}")
            meta.append(f"Total Monthly Energy: {res['summary']['total_energy_mwh']} MWh")
            meta.append(f"Highest Demand Date: {res['summary']['highest_demand_date']} ({res['summary']['highest_daily_kwh']} kWh)")
            meta.append(f"Interval Note: {res['interval_note']}")
            headers = ["Date", "Total kWh", "Avg 15m kWh", "Max 15m kWh", "Max Power kW", "Lower Total kWh", "Upper Total kWh", "Intervals"]
            rows = [
                [
                    r["date"], r["total_kwh"], r["avg_interval_kwh"], r["max_interval_kwh"],
                    r["max_power_kw"], r["lower_total_kwh"], r["upper_total_kwh"], r["intervals"],
                ]
                for r in res["daily_series"]
            ]
            return title, meta, headers, rows, limitations

        if report_type == "feeder":
            res = self.feeder_service.list_feeders(page=1, page_size=500)
            meta.append(f"Total Feeders Exported: {len(res['items'])} of {res['pagination']['total_rows']}")
            headers = ["Meter Code", "Circle", "Division", "Substation", "Daily Avg kWh", "Peak 15m kWh", "Peak Power kW", "Zero Rate %", "WAPE"]
            rows = [
                [
                    r["meter_code"], r["circle"], r["division"], r["substation"],
                    r["daily_avg_kwh"], r["peak_pred_kwh"], r["peak_power_kw"],
                    r["zero_rate_pct"], "" if r["feeder_wape"] is None else r["feeder_wape"],
                ]
                for r in res["items"]
            ]
            return title, meta, headers, rows, limitations

        if report_type == "peak":
            res = self.analytics_service.get_peak_analysis(forecast_type=forecast_type, date_str=date_str)
            meta.append(f"Coincident System Peak: {res['summary']['coincident_peak_15min_kwh']} kWh ({res['summary']['coincident_peak_power_mw']} MW) at {res['summary']['coincident_peak_time']}")
            meta.append(f"Non-Coincident Sum of Feeder Peaks: {res['summary']['non_coincident_peak_sum_kwh']} kWh (Diversity Factor: {res['summary']['diversity_factor']})")
            headers = ["Date", "Peak Time", "Coincident Peak kWh", "Coincident Peak MW", "Weekend"]
            rows = [
                [r["date"], r["peak_time"], r["coincident_peak_kwh"], r["coincident_peak_mw"], "Yes" if r["is_weekend"] else "No"]
                for r in res["daily_peak_trend"]
            ]
            return title, meta, headers, rows, limitations

        if report_type in {"substation", "division"}:
            res = self.analytics_service.get_hierarchy_aggregation(level=report_type, forecast_type=forecast_type, date_str=date_str)
            rec = res.get("reconciliation", {})
            meta.append(f"Mapping Available: {res['mapping_available']}")
            if rec:
                meta.append(f"Mapped Feeders: {rec.get('mapped_feeders', 0)} | Unmapped: {rec.get('unmapped_feeders', 0)} | Reconciled: {rec.get('reconciled')}")
            headers = [report_type.title(), "Feeders", "Total MWh", "Share %", "Coincident Peak kWh", "Coincident Peak MW"]
            rows = [
                [g["name"], g["feeder_count"], g["total_mwh"], g["share_pct"], g["coincident_peak_15min_kwh"], g["coincident_peak_mw"]]
                for g in res["groups"]
            ]
            return title, meta, headers, rows, limitations

        if report_type == "anomalies":
            res = self.anomaly_service.get_anomalies(page=1, page_size=500)
            meta.append(f"Total Flags: {res['summary']['total_flags']} across {res['summary']['affected_feeders']} feeders")
            headers = ["Meter Code", "Substation", "Category", "Severity", "Detection Date", "Zero Rate %", "Missing Slots", "Method", "Evidence"]
            rows = [
                [
                    e["meter_code"], e["substation"], e["category"], e["severity"],
                    e["detection_date"], e["zero_reading_rate"], e["missing_intervals"],
                    e["detection_method"], e["supporting_evidence"],
                ]
                for e in res["items"]
            ]
            return title, meta, headers, rows, limitations

        # model_performance
        res = self.model_eval_service.get_performance()
        m = res["metrics"]
        meta.append(f"Validation Period: {res['period']['start']} to {res['period']['end']}")
        meta.append(f"Overall WAPE: {m['wape']} | MAE: {m['mae']} | Peak-Hour WAPE: {m['peak_hour_wape']} | Baseline WAPE: {m['baseline_wape']}")
        headers = ["Regime", "Rows Evaluated", "WAPE", "MAE"]
        rows = [
            [r["regime"], r["rows"], "" if r["wape"] is None else r["wape"], "" if r["mae"] is None else r["mae"]]
            for r in res["regime_breakdown"]
        ]
        return title, meta, headers, rows, limitations

    def generate(
        self,
        report_type: str,
        fmt: str,
        meter_code: Optional[str] = None,
        forecast_type: str = "auto",
        date_str: Optional[str] = None,
    ) -> Tuple[bytes, str, str]:
        """Generate (payload_bytes, mimetype, filename)."""
        fmt = fmt.lower()
        if fmt not in {"csv", "excel", "xlsx", "pdf"}:
            raise ValidationError("Format must be csv, excel, or pdf.", field="format")

        title, meta, headers, rows, limitations = self._collect_report_data(
            report_type=report_type,
            meter_code=meter_code,
            forecast_type=forecast_type,
            date_str=date_str,
        )
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M")
        base_name = f"trinode_{report_type}_report_{stamp}"

        if fmt == "csv":
            sio = io.StringIO()
            writer = csv.writer(sio)
            for line in meta:
                writer.writerow([f"# {line}"])
            writer.writerow([])
            writer.writerow(headers)
            writer.writerows(rows)
            writer.writerow([])
            for note in limitations:
                writer.writerow([f"# NOTE: {note}"])
            return sio.getvalue().encode("utf-8"), "text/csv; charset=utf-8", f"{base_name}.csv"

        if fmt in {"excel", "xlsx"}:
            meta_rows = [[line] for line in meta]
            footer_rows = [[""], ["Data Quality Warnings & Model Limitations"]] + [[n] for n in limitations]
            try:
                import openpyxl  # type: ignore

                wb = openpyxl.Workbook()
                ws = wb.active
                ws.title = report_type[:31]
                for mr in meta_rows:
                    ws.append(mr)
                ws.append([])
                ws.append(headers)
                for r in rows:
                    ws.append(r)
                for fr in footer_rows:
                    ws.append(fr)
                bio = io.BytesIO()
                wb.save(bio)
                payload = bio.getvalue()
            except ImportError:
                payload = _build_minimal_xlsx(report_type, meta_rows, headers, rows + footer_rows)
            return (
                payload,
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                f"{base_name}.xlsx",
            )

        # PDF
        str_rows = [[str(c) for c in r] for r in rows]
        payload = _build_minimal_pdf(title, meta, headers, str_rows, limitations)
        return payload, "application/pdf", f"{base_name}.pdf"
