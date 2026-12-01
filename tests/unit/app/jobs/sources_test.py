import importlib.metadata
import json
import logging
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from app.jobs.domain import JobIn, JobSource
from app.jobs.sources import RemoteOkSource, RemotiveSource, parse_remotive_salary

FIXTURES_DIR = Path(__file__).resolve().parents[3] / "fixtures" / "jobs"


class _FixedClock:
    def __init__(self, current: datetime) -> None:
        self._current = current

    def now(self) -> datetime:
        return self._current


def _expected_user_agent() -> str:
    version = importlib.metadata.version("landed-api")
    return f"landed-api/{version} (+https://landed-api.duckdns.org)"


async def test_remotive_source_maps_fields_strips_html_and_skips_invalid(
    caplog: pytest.LogCaptureFixture,
) -> None:
    payload = json.loads((FIXTURES_DIR / "remotive.json").read_text(encoding="utf-8"))
    captured_requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured_requests.append(request)
        return httpx.Response(200, json=payload)

    fixed_now = datetime(2026, 12, 1, 15, 0, tzinfo=UTC)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        source = RemotiveSource(client=client, clock=_FixedClock(fixed_now))
        assert isinstance(source, JobSource)
        assert source.name == "remotive"

        with caplog.at_level(logging.WARNING, logger="app.jobs"):
            jobs = await source.fetch()

    assert len(captured_requests) == 1
    assert str(captured_requests[0].url) == "https://remotive.com/api/remote-jobs"
    assert captured_requests[0].headers["user-agent"] == _expected_user_agent()
    assert captured_requests[0].extensions["timeout"] == {
        "connect": 20.0,
        "read": 20.0,
        "write": 20.0,
        "pool": 20.0,
    }
    assert source.timeout_seconds == 20.0

    assert len(jobs) == 2
    first, second = jobs

    assert first == JobIn(
        source="remotive",
        external_id="1928374",
        url="https://remotive.com/remote-jobs/software-dev/senior-python-engineer-1928374",
        title="Senior Python Engineer",
        company="Acme Labs, Inc.",
        description="About the Role\nBuild reliable APIs & pipelines.\nPython 3.13",
        location=None,
        remote_scope="Worldwide",
        salary_min=90000,
        salary_max=120000,
        salary_currency="USD",
        tags=["python", "fastapi"],
        posted_at=datetime(2026, 11, 30, 14, 30, tzinfo=UTC),
        fetched_at=fixed_now,
    )
    assert "<" not in (first.description or "")
    assert "evil()" not in (first.description or "")

    assert second == JobIn(
        source="remotive",
        external_id="1928375",
        url="https://remotive.com/remote-jobs/devops/platform-engineer-1928375",
        title="Platform Engineer",
        company="Northstar Cloud",
        description=None,
        location=None,
        remote_scope=None,
        salary_min=None,
        salary_max=None,
        salary_currency=None,
        tags=["terraform", "aws"],
        posted_at=datetime(2026, 11, 29, 7, 0, tzinfo=UTC),
        fetched_at=fixed_now,
    )

    warnings = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert len(warnings) == 1
    assert "9999999" in warnings[0].message


async def test_remoteok_source_maps_fields_skips_legal_notice_and_zero_salaries(
    caplog: pytest.LogCaptureFixture,
) -> None:
    payload = json.loads((FIXTURES_DIR / "remoteok.json").read_text(encoding="utf-8"))
    captured_requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured_requests.append(request)
        return httpx.Response(200, json=payload)

    fixed_now = datetime(2026, 12, 1, 15, 0, tzinfo=UTC)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        source = RemoteOkSource(client=client, clock=_FixedClock(fixed_now))
        assert isinstance(source, JobSource)
        assert source.name == "remoteok"

        with caplog.at_level(logging.WARNING, logger="app.jobs"):
            jobs = await source.fetch()

    assert len(captured_requests) == 1
    assert str(captured_requests[0].url) == "https://remoteok.com/api"
    assert captured_requests[0].headers["user-agent"] == _expected_user_agent()
    assert captured_requests[0].extensions["timeout"] == {
        "connect": 20.0,
        "read": 20.0,
        "write": 20.0,
        "pool": 20.0,
    }
    assert source.timeout_seconds == 20.0

    assert len(jobs) == 2
    first, second = jobs

    assert first == JobIn(
        source="remoteok",
        external_id="1048592",
        url="https://remoteok.com/remote-jobs/1048592-staff-platform-engineer",
        title="Staff Platform Engineer",
        company="CloudScale Labs",
        description="Lead our cloud platform & infra.",
        location=None,
        remote_scope="Americas / Europe",
        salary_min=130000,
        salary_max=165000,
        salary_currency="USD",
        tags=["golang", "kubernetes"],
        posted_at=datetime(2026, 11, 30, 12, 0, tzinfo=UTC),
        fetched_at=fixed_now,
    )
    assert ".x" not in (first.description or "")

    assert second == JobIn(
        source="remoteok",
        external_id="1048593",
        url="https://remoteok.com/remote-jobs/1048593-backend-developer",
        title="Backend Developer",
        company="Minimal Remote Co",
        description="Remote role & async team.",
        location=None,
        remote_scope=None,
        salary_min=None,
        salary_max=None,
        salary_currency=None,
        tags=[],
        posted_at=datetime.fromtimestamp(1764417600, tz=UTC),
        fetched_at=fixed_now,
    )

    warnings = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert len(warnings) == 1
    assert "1048599" in warnings[0].message


@pytest.mark.parametrize(
    ("raw_salary", "expected"),
    [
        ("$90,000 - $120,000", (90000, 120000, "USD")),
        ("$90k - $120k", (90000, 120000, "USD")),
        ("$90K–$120K", (90000, 120000, "USD")),
        ("€60,000 - €80,000", (60000, 80000, "EUR")),
        ("£50k - £70k", (50000, 70000, "GBP")),
        ("90,000 - 120,000 USD", (90000, 120000, "USD")),
        ("USD 90,000 - 120,000", (90000, 120000, "USD")),
        ("CAD 100,000 - 130,000", (100000, 130000, "CAD")),
        ("CA$100k - CA$130k", (100000, 130000, "CAD")),
        ("$120,000 / year", (120000, 120000, "USD")),
        ("$120,000", (120000, 120000, "USD")),
        ("$90k - $120k USD", (90000, 120000, "USD")),
        ("", (None, None, None)),
        (None, (None, None, None)),
        ("Competitive + equity", (None, None, None)),
        ("DOE", (None, None, None)),
        ("$50/hr", (None, None, None)),
        ("$50 - $70 / hour", (None, None, None)),
        ("$100k+", (None, None, None)),
        ("Up to $120k", (None, None, None)),
        ("90,000 - 120,000", (None, None, None)),
        ("$120k - $90k", (None, None, None)),
        ("$90k - €100k", (None, None, None)),
        ("$50 - $70", (None, None, None)),
    ],
)
def test_parse_remotive_salary(
    raw_salary: str | None,
    expected: tuple[int | None, int | None, str | None],
) -> None:
    assert parse_remotive_salary(raw_salary) == expected


async def test_sources_raise_on_http_error_or_bad_json() -> None:
    def error_handler(request: httpx.Request) -> httpx.Response:
        _ = request
        return httpx.Response(503, text="Service Unavailable")

    def bad_json_handler(request: httpx.Request) -> httpx.Response:
        _ = request
        return httpx.Response(200, content=b"{not-json")

    def wrong_shape_handler(request: httpx.Request) -> httpx.Response:
        _ = request
        return httpx.Response(200, json={"unexpected": True})

    async with httpx.AsyncClient(transport=httpx.MockTransport(error_handler)) as err_client:
        with pytest.raises(httpx.HTTPStatusError):
            await RemotiveSource(client=err_client).fetch()
        with pytest.raises(httpx.HTTPStatusError):
            await RemoteOkSource(client=err_client).fetch()

    async with httpx.AsyncClient(transport=httpx.MockTransport(bad_json_handler)) as json_client:
        with pytest.raises(ValueError):
            await RemotiveSource(client=json_client).fetch()
        with pytest.raises(ValueError):
            await RemoteOkSource(client=json_client).fetch()

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(wrong_shape_handler)
    ) as shape_client:
        with pytest.raises(ValueError):
            await RemotiveSource(client=shape_client).fetch()
        with pytest.raises(ValueError):
            await RemoteOkSource(client=shape_client).fetch()


async def test_remoteok_partial_salary_keeps_usd_and_nulls_zero_bound() -> None:
    payload = [
        {"legal": "Notice"},
        {
            "id": "555",
            "url": "https://remoteok.com/remote-jobs/555",
            "position": "Data Engineer",
            "company": "DataCo",
            "salary_min": 110000,
            "salary_max": 0,
        },
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        _ = request
        return httpx.Response(200, json=payload)

    fixed_now = datetime(2026, 12, 1, 15, 0, tzinfo=UTC)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        jobs = await RemoteOkSource(client=client, clock=_FixedClock(fixed_now)).fetch()

    assert len(jobs) == 1
    assert jobs[0].salary_min == 110000
    assert jobs[0].salary_max is None
    assert jobs[0].salary_currency == "USD"
