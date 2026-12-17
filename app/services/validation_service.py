"""Input validation and standardized API error helpers."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, Iterable, Optional, Tuple


class ValidationError(ValueError):
    """Raised when an API request contains invalid query or body parameters."""

    def __init__(self, message: str, field: Optional[str] = None, status_code: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.field = field
        self.status_code = status_code

    def to_dict(self) -> Dict[str, Any]:
        payload: Dict[str, Any] = {"error": "validation_error", "message": self.message}
        if self.field:
            payload["field"] = self.field
        return payload


class DataUnavailableError(RuntimeError):
    """Raised when required prediction or dataset Parquet files are missing."""

    def __init__(
        self,
        message: str,
        missing_files: Optional[list[str]] = None,
        status_code: int = 503,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.missing_files = missing_files or []
        self.status_code = status_code

    def to_dict(self) -> Dict[str, Any]:
        return {
            "error": "data_unavailable",
            "message": self.message,
            "missing_files": self.missing_files,
            "hint": "Configure S1_OUT_DIR and S1_DATA_DIR in .env or environment variables to point to generated Parquet outputs.",
        }


def parse_positive_int(
    raw: Optional[str],
    field: str,
    default: int,
    min_val: int = 1,
    max_val: int = 10000,
) -> int:
    if raw is None or str(raw).strip() == "":
        return default
    try:
        val = int(str(raw).strip())
    except ValueError as exc:
        raise ValidationError(f"Parameter '{field}' must be an integer.", field=field) from exc
    if val < min_val or val > max_val:
        raise ValidationError(
            f"Parameter '{field}' must be between {min_val} and {max_val}.", field=field
        )
    return val


def parse_float(
    raw: Any,
    field: str,
    default: Optional[float] = None,
    min_val: Optional[float] = None,
    max_val: Optional[float] = None,
) -> float:
    if raw is None or str(raw).strip() == "":
        if default is not None:
            return default
        raise ValidationError(f"Parameter '{field}' is required.", field=field)
    try:
        val = float(raw)
    except (TypeError, ValueError) as exc:
        raise ValidationError(f"Parameter '{field}' must be a valid number.", field=field) from exc
    if min_val is not None and val < min_val:
        raise ValidationError(f"Parameter '{field}' must be >= {min_val}.", field=field)
    if max_val is not None and val > max_val:
        raise ValidationError(f"Parameter '{field}' must be <= {max_val}.", field=field)
    return val


def parse_choice(
    raw: Optional[str],
    field: str,
    allowed: Iterable[str],
    default: str,
) -> str:
    allowed_set = set(allowed)
    if raw is None or str(raw).strip() == "":
        return default
    val = str(raw).strip().lower()
    if val not in allowed_set:
        raise ValidationError(
            f"Parameter '{field}' must be one of: {', '.join(sorted(allowed_set))}.",
            field=field,
        )
    return val


def parse_iso_datetime(raw: Optional[str], field: str) -> Optional[datetime]:
    if raw is None or str(raw).strip() == "":
        return None
    text = str(raw).strip().replace("T", " ").replace("Z", "")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    raise ValidationError(
        f"Parameter '{field}' must be an ISO date or timestamp (YYYY-MM-DD or YYYY-MM-DD HH:MM:SS).",
        field=field,
    )


def parse_pagination(
    page_raw: Optional[str],
    page_size_raw: Optional[str],
    default_size: int = 50,
    max_size: int = 500,
) -> Tuple[int, int]:
    page = parse_positive_int(page_raw, "page", default=1, min_val=1, max_val=100000)
    page_size = parse_positive_int(
        page_size_raw, "page_size", default=default_size, min_val=1, max_val=max_size
    )
    return page, page_size
