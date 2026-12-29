"""ID-only structured logging (hazard H11-C6, design doc section 3).

Logs may hold ids, hashes, codes, counts and timings. They NEVER hold message, transcript, note or
free text, because other tenants' log shippers run on this machine (ADR 0002). Every field is
checked by its key suffix and value shape; anything else is replaced by "[dropped]".
"""

from __future__ import annotations

import json
import logging
import re
import uuid
from typing import Any

logger = logging.getLogger("clinic")

_CODE = re.compile(r"^[a-z0-9_.]{1,60}$")
_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_ROUTE = re.compile(r"^/[A-Za-z0-9_/{}.-]{0,120}$")
DROPPED = "[dropped]"


def _is_id(value: Any) -> bool:
    if isinstance(value, bool):
        return False
    if isinstance(value, int | uuid.UUID):
        return True
    if isinstance(value, str):
        try:
            uuid.UUID(value)
            return True
        except ValueError:
            return False
    return False


def _clean(key: str, value: Any) -> Any:
    if value is None:
        return None
    if key.endswith("_id"):
        return str(value) if _is_id(value) else DROPPED
    if key.endswith("_sha256"):
        return value if isinstance(value, str) and _HEX64.match(value) else DROPPED
    if key.endswith(("_count", "_ms", "_status")):
        return value if isinstance(value, int | float) and not isinstance(value, bool) else DROPPED
    if key.endswith(("_code", "_role", "_method")) or key in {"outcome"}:
        return value if isinstance(value, str) and _CODE.match(value.lower()) else DROPPED
    if key == "route":
        return value if isinstance(value, str) and _ROUTE.match(value) else DROPPED
    return DROPPED


# Third-party loggers that would write raw URLs (incl. query strings) or request lines.
_QUIET_LOGGERS = (
    "httpx",
    "httpx2",
    "httpcore",
    "httpcore2",
    "urllib3",
    "uvicorn.access",
)


def configure_logging() -> None:
    """Silence loggers that can carry URLs or text; our access log records route templates."""
    for name in _QUIET_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)
    logging.getLogger("uvicorn.access").disabled = True


def log_to_stderr() -> None:
    """Our own events (codes and numbers only) at INFO to the container log. Without a handler
    Python drops everything below WARNING, so e.g. `voice.asr_final` was never seen (ADR 0041)."""
    if not logger.handlers:
        logger.addHandler(logging.StreamHandler())
    logger.setLevel(logging.INFO)


def log_event(event: str, level: int = logging.INFO, **fields: Any) -> dict[str, Any]:
    """Log one event. Returns the sanitised record (for tests)."""
    if not _CODE.match(event):
        event = "invalid_event_name"
    record = {"event": event, **{k: _clean(k, v) for k, v in fields.items()}}
    logger.log(level, json.dumps(record, sort_keys=True))
    return record
