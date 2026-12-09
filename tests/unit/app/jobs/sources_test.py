import importlib.metadata
import json
import logging
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from app.jobs.domain import JobIn, JobSource
from app.jobs.sources import (
    GreenhouseBoardConfig,
    GreenhouseSource,
    JobBoardsConfig,
    JobBoardsConfigError,
    LeverBoardConfig,
    LeverSource,
    RemoteOkSource,
    RemotiveSource,
    load_job_boards_config,
    parse_remotive_salary,
)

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
        with pytest.raises(httpx.HTTPStatusError):
            await GreenhouseSource("gitlab", "GitLab", client=err_client).fetch()
        with pytest.raises(httpx.HTTPStatusError):
            await LeverSource("spotify", "Spotify", client=err_client).fetch()

    async with httpx.AsyncClient(transport=httpx.MockTransport(bad_json_handler)) as json_client:
        with pytest.raises(ValueError):
            await RemotiveSource(client=json_client).fetch()
        with pytest.raises(ValueError):
            await RemoteOkSource(client=json_client).fetch()
        with pytest.raises(ValueError):
            await GreenhouseSource("gitlab", "GitLab", client=json_client).fetch()
        with pytest.raises(ValueError):
            await LeverSource("spotify", "Spotify", client=json_client).fetch()

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(wrong_shape_handler)
    ) as shape_client:
        with pytest.raises(ValueError):
            await RemotiveSource(client=shape_client).fetch()
        with pytest.raises(ValueError):
            await RemoteOkSource(client=shape_client).fetch()
        with pytest.raises(ValueError):
            await GreenhouseSource("gitlab", "GitLab", client=shape_client).fetch()
        with pytest.raises(ValueError):
            await LeverSource("spotify", "Spotify", client=shape_client).fetch()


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


async def test_greenhouse_source_maps_fields_unescapes_html_and_filters_non_remote(
    caplog: pytest.LogCaptureFixture,
) -> None:
    payload = json.loads((FIXTURES_DIR / "greenhouse.json").read_text(encoding="utf-8"))
    captured_requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured_requests.append(request)
        return httpx.Response(200, json=payload)

    fixed_now = datetime(2026, 12, 1, 15, 0, tzinfo=UTC)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        source = GreenhouseSource("gitlab", "GitLab", client=client, clock=_FixedClock(fixed_now))
        assert isinstance(source, JobSource)
        assert source.name == "greenhouse:gitlab"

        with caplog.at_level(logging.INFO, logger="app.jobs"):
            jobs = await source.fetch()

    assert len(captured_requests) == 1
    assert (
        str(captured_requests[0].url)
        == "https://boards-api.greenhouse.io/v1/boards/gitlab/jobs?content=true"
    )
    assert captured_requests[0].headers["user-agent"] == _expected_user_agent()
    assert captured_requests[0].extensions["timeout"] == {
        "connect": 20.0,
        "read": 20.0,
        "write": 20.0,
        "pool": 20.0,
    }
    assert source.timeout_seconds == 20.0
    assert source.last_skipped_non_remote == 1

    assert len(jobs) == 2
    first, second = jobs

    assert first == JobIn(
        source="greenhouse",
        external_id="8771512002",
        url="https://job-boards.greenhouse.io/gitlab/jobs/8771512002",
        title="Senior Backend Engineer",
        company="GitLab",
        description="Build scalable systems & APIs.\nPython & PostgreSQL",
        location="Remote, Americas",
        remote_scope="Remote, Americas",
        salary_min=None,
        salary_max=None,
        salary_currency=None,
        tags=["Engineering", "Platform"],
        posted_at=datetime(2026, 11, 30, 16, 30, tzinfo=UTC),
        fetched_at=fixed_now,
    )
    assert "<" not in (first.description or "")
    assert "evil()" not in (first.description or "")

    assert second == JobIn(
        source="greenhouse",
        external_id="8771512003",
        url="https://job-boards.greenhouse.io/gitlab/jobs/8771512003",
        title="Staff Security Engineer (Remote)",
        company="GitLab",
        description=None,
        location=None,
        remote_scope=None,
        salary_min=None,
        salary_max=None,
        salary_currency=None,
        tags=[],
        posted_at=None,
        fetched_at=fixed_now,
    )

    records = [r for r in caplog.records if r.levelno >= logging.INFO]
    assert len(records) == 1
    assert records[0].levelno == logging.WARNING
    assert "999004" in records[0].message
    assert "8771512004" not in records[0].message


async def test_lever_source_maps_fields_falls_back_to_html_and_filters_non_remote(
    caplog: pytest.LogCaptureFixture,
) -> None:
    payload = json.loads((FIXTURES_DIR / "lever.json").read_text(encoding="utf-8"))
    captured_requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured_requests.append(request)
        return httpx.Response(200, json=payload)

    fixed_now = datetime(2026, 12, 1, 15, 0, tzinfo=UTC)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        source = LeverSource("spotify", "Spotify", client=client, clock=_FixedClock(fixed_now))
        assert isinstance(source, JobSource)
        assert source.name == "lever:spotify"

        with caplog.at_level(logging.INFO, logger="app.jobs"):
            jobs = await source.fetch()

    assert len(captured_requests) == 1
    assert str(captured_requests[0].url) == "https://api.lever.co/v0/postings/spotify?mode=json"
    assert captured_requests[0].headers["user-agent"] == _expected_user_agent()
    assert captured_requests[0].extensions["timeout"] == {
        "connect": 20.0,
        "read": 20.0,
        "write": 20.0,
        "pool": 20.0,
    }
    assert source.timeout_seconds == 20.0
    assert source.last_skipped_non_remote == 1

    assert len(jobs) == 2
    first, second = jobs

    assert first == JobIn(
        source="lever",
        external_id="35cbe2ef-d92b-40cf-84c2-c51d8647782c",
        url="https://jobs.lever.co/spotify/35cbe2ef-d92b-40cf-84c2-c51d8647782c",
        title="Senior Product Engineer",
        company="Spotify",
        description="Lead backend architecture & developer tooling.",
        location="United States",
        remote_scope="remote: United States",
        salary_min=140000,
        salary_max=180000,
        salary_currency="USD",
        tags=["Engineering", "Full-time"],
        posted_at=datetime.fromtimestamp(1764504000.0, tz=UTC),
        fetched_at=fixed_now,
    )

    assert second == JobIn(
        source="lever",
        external_id="a1b2c3d4-1111-2222-3333-444455556666",
        url="https://jobs.lever.co/spotify/a1b2c3d4-1111-2222-3333-444455556666",
        title="Data Infrastructure Engineer",
        company="Spotify",
        description="Own streaming pipelines & storage.",
        location=None,
        remote_scope="remote",
        salary_min=None,
        salary_max=None,
        salary_currency=None,
        tags=["Data"],
        posted_at=datetime.fromtimestamp(1764417600.5, tz=UTC),
        fetched_at=fixed_now,
    )
    assert ".hidden" not in (second.description or "")

    records = [r for r in caplog.records if r.levelno >= logging.INFO]
    assert len(records) == 1
    assert records[0].levelno == logging.WARNING
    assert "bad-lever-1" in records[0].message
    assert "77778888" not in records[0].message


def test_load_job_boards_config_loads_versioned_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("JOB_BOARDS_FILE", raising=False)
    config = load_job_boards_config()

    assert isinstance(config, JobBoardsConfig)
    assert len(config.greenhouse) >= 2
    assert len(config.lever) >= 2
    assert GreenhouseBoardConfig(board_token="gitlab", company="GitLab") in config.greenhouse


def test_load_job_boards_config_overrides_via_env(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    custom = tmp_path / "custom_boards.toml"
    custom.write_text(
        '[[greenhouse]]\nboard_token = "acme"\ncompany = "Acme Corp"\n\n'
        '[[lever]]\nsite = "beta"\ncompany = "Beta Labs"\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("JOB_BOARDS_FILE", str(custom))

    config = load_job_boards_config()

    assert config == JobBoardsConfig(
        greenhouse=(GreenhouseBoardConfig(board_token="acme", company="Acme Corp"),),
        lever=(LeverBoardConfig(site="beta", company="Beta Labs"),),
    )


@pytest.mark.parametrize(
    "content",
    [
        "not = [valid toml",
        "[greenhouse]\nboard_token = 'a'\ncompany = 'A'\n",
        '[[greenhouse]]\nboard_token = ""\ncompany = "Acme"\n',
        '[[greenhouse]]\nsite = "acme"\ncompany = "Acme"\n',
        '[[lever]]\nsite = "beta"\n',
        '[[unknown]]\nfoo = "bar"\n',
    ],
)
def test_load_job_boards_config_raises_on_invalid_content(
    tmp_path: Path,
    content: str,
) -> None:
    bad_file = tmp_path / "bad.toml"
    bad_file.write_text(content, encoding="utf-8")

    with pytest.raises(JobBoardsConfigError):
        load_job_boards_config(bad_file)


def test_load_job_boards_config_raises_on_missing_file(tmp_path: Path) -> None:
    missing = tmp_path / "does_not_exist.toml"

    with pytest.raises(JobBoardsConfigError, match="does_not_exist.toml"):
        load_job_boards_config(missing)


@pytest.mark.asyncio
async def test_greenhouse_remote_filter_rejects_onsite_titles_containing_remote() -> None:
    def _job(job_id: int, title: str, location: str | None) -> dict[str, object]:
        return {
            "id": job_id,
            "title": title,
            "absolute_url": f"https://job-boards.greenhouse.io/gitlab/jobs/{job_id}",
            "location": None if location is None else {"name": location},
        }

    payload = {
        "jobs": [
            _job(1, "Remote Sensing Scientist", "Boston, MA"),
            _job(2, "Remote Sensing Scientist", "Remote - Germany"),
            _job(3, "Engineer", "Americas (Remote)"),
            _job(4, "Engineer", "US, Remote"),
            _job(5, "Engineer (Remote)", None),
            _job(6, "Engineer", "Berlin, Germany"),
            _job(7, "Engineer", "Remote Sensing Lab, Berlin"),
        ]
    }

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=payload)

    fixed_now = datetime(2026, 12, 1, 15, 0, tzinfo=UTC)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        source = GreenhouseSource("gitlab", "GitLab", client=client, clock=_FixedClock(fixed_now))
        jobs = await source.fetch()

    assert [job.external_id for job in jobs] == ["2", "3", "4", "5"]
    assert source.last_skipped_non_remote == 3
