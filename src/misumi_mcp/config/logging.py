"""log 設定與 secret 遮蔽。"""

from __future__ import annotations

import logging
import sys
import threading
from typing import Any

from misumi_mcp.config.settings import Settings

_redacted_values: set[str] = set()
_redacted_lock = threading.Lock()
_REDACTED = "<redacted>"
_record_factory_installed = False


def register_redaction(*values: str | None) -> None:
    """登記之後要在所有 log 訊息中遮蔽的值（token、refresh hash、使用者代碼）。"""
    with _redacted_lock:
        for value in values:
            if value:
                _redacted_values.add(value)


def reset_redaction() -> None:
    """清空已登記的值（測試用）。"""
    with _redacted_lock:
        _redacted_values.clear()


def _redact(text: str) -> str:
    with _redacted_lock:
        values = sorted(_redacted_values, key=len, reverse=True)
    for value in values:
        if value in text:
            text = text.replace(value, _REDACTED)
    return text


def _redact_record(record: logging.LogRecord) -> None:
    try:
        message = record.getMessage()
    except Exception:
        return
    record.msg = _redact(message)
    record.args = None
    if record.exc_info and not record.exc_text:
        record.exc_text = logging.Formatter().formatException(record.exc_info)
    if record.exc_text:
        record.exc_text = _redact(record.exc_text)
    if record.stack_info:
        record.stack_info = _redact(record.stack_info)


class _RedactionFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        _redact_record(record)
        return True


def _install_record_factory() -> None:
    """在建立 LogRecord 時就遮蔽，這樣任何 handler（包括測試的 caplog）都看不到原值。"""
    global _record_factory_installed
    if _record_factory_installed:
        return
    previous = logging.getLogRecordFactory()

    def factory(*args: Any, **kwargs: Any) -> logging.LogRecord:
        record = previous(*args, **kwargs)
        _redact_record(record)
        return record

    logging.setLogRecordFactory(factory)
    _record_factory_installed = True


def configure_logging(settings: Settings) -> None:
    """log 一律寫到 stderr（stdout 保留給 MCP 的 stdio 傳輸），並安裝 redaction filter。"""
    root = logging.getLogger()
    for existing in list(root.handlers):
        root.removeHandler(existing)
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    handler.addFilter(_RedactionFilter())
    root.addHandler(handler)
    root.setLevel(settings.log_level)
    _install_record_factory()
