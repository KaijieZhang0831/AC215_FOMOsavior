"""Log setup for `rag serve`: one JSON object per line on Cloud Run, plain text elsewhere.

Cloud Run sends a container's stdout to Cloud Logging and parses each JSON line into
`jsonPayload`; the `severity` field sets the log level and `message` the summary line. The
format is the one agent-api uses (src/agent/agent/logs.py), so both services' entries look
alike in the Logs Explorer and can be filtered the same way.

  FOMO_LOG_FORMAT=json   JSON lines (the default when K_SERVICE is set, i.e. on Cloud Run)
  FOMO_LOG_FORMAT=text   "time logger message" lines (the default everywhere else)

Fields for one request come from `extra={"fields": {...}}` on the log call (see api.py).
"""
from __future__ import annotations

import json
import logging
import os
import sys


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry = {"severity": record.levelname, "message": record.getMessage(), "logger": record.name}
        entry.update(getattr(record, "fields", None) or {})
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        return json.dumps(entry, default=str)


def json_enabled() -> bool:
    fmt = os.environ.get("FOMO_LOG_FORMAT", "").lower()
    return fmt == "json" or (not fmt and bool(os.environ.get("K_SERVICE")))


def setup() -> bool:
    """Send every logger (uvicorn's too) to stdout in the chosen format. Returns True for JSON."""
    use_json = json_enabled()
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter() if use_json else logging.Formatter("%(asctime)s %(name)s %(message)s"))
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(logging.INFO)
    return use_json
