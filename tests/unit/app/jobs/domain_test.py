from dataclasses import FrozenInstanceError
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest

import app.jobs.domain as domain_module
from app.jobs.domain import Job, JobIn, build_dedup_key


def test_jobs_domain_does_not_import_framework_libraries() -> None:
    assert domain_module.__file__ is not None
    source_text = Path(domain_module.__file__).read_text(encoding="utf-8")
    for forbidden in ("fastapi", "pydantic", "sqlalchemy"):
        assert forbidden not in source_text


def test_job_dataclass_is_frozen_with_default_empty_tags() -> None:
    now = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
    job = Job(
        id=uuid4(),
        source="remotive",
        external_id="123",
        url="https://example.com/jobs/123",
        title="Backend Engineer",
        company="Acme",
        fetched_at=now,
        dedup_key="acme::backend engineer",
    )
    job_in = JobIn(
        source="remotive",
        external_id="123",
        url="https://example.com/jobs/123",
        title="Backend Engineer",
        company="Acme",
        fetched_at=now,
    )

    assert job.tags == []
    assert job_in.tags == []
    with pytest.raises(FrozenInstanceError):
        job.title = "Other"  # type: ignore[misc]


@pytest.mark.parametrize(
    ("company_a", "title_a", "company_b", "title_b"),
    [
        ("Café Labs", "Senior Python Developer", "Cafe Labs", "senior python developer"),
        ("ACME, Inc.", "Backend Engineer", "acme", "Backend Engineer"),
        ("Acme LLC", "Platform Engineer", "Acme L.L.C.", "Platform Engineer"),
        ("Acme Ltd.", "Data Engineer", "Acme", "Data Engineer"),
        (
            "Berlin Tech GmbH",
            "Site Reliability Engineer",
            "Berlin Tech",
            "Site Reliability Engineer",
        ),
        ("Mercado Tech S.A.", "Full Stack Developer", "Mercado Tech SA", "Full Stack Developer"),
        ("Cloud Corp.", "DevOps Engineer", "Cloud Corp", "DevOps Engineer"),
        (
            "  Foo   Bar,  Inc. ",
            "Backend / API — Engineer (Remote)!",
            "foo bar",
            "backend api engineer remote",
        ),
        (
            "São Paulo Soft",
            "Ingeniero de Datos — Español",
            "Sao Paulo Soft",
            "Ingeniero de Datos Espanol",
        ),
    ],
)
def test_build_dedup_key_normalizes_equal_offers_across_sources(
    company_a: str,
    title_a: str,
    company_b: str,
    title_b: str,
) -> None:
    assert build_dedup_key(company_a, title_a) == build_dedup_key(company_b, title_b)


def test_build_dedup_key_preserves_seniority_and_distinguishes_different_jobs() -> None:
    senior = build_dedup_key("Acme Inc.", "Senior Python Engineer")
    junior = build_dedup_key("Acme", "Junior Python Engineer")
    plain = build_dedup_key("Acme", "Python Engineer")
    other_company = build_dedup_key("Beta Corp", "Senior Python Engineer")

    assert senior != junior
    assert senior != plain
    assert junior != plain
    assert senior != other_company


def test_build_dedup_key_does_not_strip_suffix_substrings_inside_words() -> None:
    assert build_dedup_key("Incubator Labs", "Engineer") != build_dedup_key("Labs", "Engineer")
    assert build_dedup_key("CorpWatch", "Engineer") != build_dedup_key("Watch", "Engineer")
