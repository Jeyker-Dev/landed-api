import importlib.util
import logging
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType

import pytest

SCRIPT_PATH = Path("scripts/heartbeat.py")


def _load_heartbeat() -> ModuleType:
    spec = importlib.util.spec_from_file_location("script_heartbeat", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _FixedClock:
    def __init__(self, now: datetime) -> None:
        self._now = now

    def now(self) -> datetime:
        return self._now


def test_record_heartbeat_logs_expected_utc_iso_message(caplog: pytest.LogCaptureFixture) -> None:
    heartbeat = _load_heartbeat()
    fixed_now = datetime(2026, 12, 1, 14, 30, 0, tzinfo=UTC)

    with caplog.at_level(logging.INFO, logger="app"):
        recorded = heartbeat.record_heartbeat(clock=_FixedClock(fixed_now))

    assert recorded == fixed_now
    info_records = [r for r in caplog.records if r.levelno == logging.INFO]
    assert len(info_records) == 1
    assert info_records[0].message == "scheduler heartbeat ok at 2026-12-01T14:30:00+00:00"


def test_main_returns_zero_and_logs_utc_iso_timestamp(caplog: pytest.LogCaptureFixture) -> None:
    heartbeat = _load_heartbeat()

    with caplog.at_level(logging.INFO, logger="app"):
        exit_code = heartbeat.main()

    assert exit_code == 0
    info_records = [r for r in caplog.records if r.levelno == logging.INFO]
    assert len(info_records) == 1
    prefix = "scheduler heartbeat ok at "
    assert info_records[0].message.startswith(prefix)
    parsed = datetime.fromisoformat(info_records[0].message.removeprefix(prefix))
    assert parsed.tzinfo is UTC
