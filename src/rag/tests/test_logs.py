"""logs.setup: every logger goes to stdout, as JSON lines on Cloud Run and plain text elsewhere."""
import json
import logging
import sys

import pytest

from rag import logs


@pytest.mark.parametrize("fmt, use_json", [("json", True), ("text", False)])
def test_setup_sends_the_root_logger_to_stdout_in_the_chosen_format(monkeypatch, capsys, fmt, use_json):
    monkeypatch.setenv("FOMO_LOG_FORMAT", fmt)
    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    try:
        assert logs.setup() is use_json
        (handler,) = root.handlers
        assert handler.stream is sys.stdout and root.level == logging.INFO
        assert isinstance(handler.formatter, logs.JsonFormatter) is use_json
        logging.getLogger("rag.test").info("hello", extra={"fields": {"event": "probe"}})
    finally:
        root.handlers[:] = handlers
        root.setLevel(level)

    line = capsys.readouterr().out.strip()
    if use_json:
        assert json.loads(line) == {"severity": "INFO", "message": "hello", "logger": "rag.test", "event": "probe"}
    else:
        assert line.endswith("rag.test hello")
