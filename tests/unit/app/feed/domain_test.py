from datetime import UTC, datetime
from uuid import uuid4

import pytest

from app.feed.domain import ScoredJob, detect_country_lock, score_job
from app.jobs.domain import Job
from app.preferences.domain import Seniority, UserPreferences

NOW = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)


def make_job(
    *,
    title: str = "Engineer",
    tags: list[str] | None = None,
    remote_scope: str | None = "Remote - Worldwide",
    salary_max: int | None = None,
    salary_currency: str | None = None,
) -> Job:
    return Job(
        id=uuid4(),
        source="remotive",
        external_id="1",
        url="https://example.com/job/1",
        title=title,
        company="Acme",
        fetched_at=NOW,
        dedup_key="acme|engineer",
        remote_scope=remote_scope,
        salary_min=None,
        salary_max=salary_max,
        salary_currency=salary_currency,
        tags=tags or [],
    )


def make_prefs(
    *,
    stack: tuple[str, ...] = (),
    seniority: tuple[Seniority, ...] = (),
    min_salary: int | None = None,
    min_salary_currency: str | None = None,
    country: str | None = None,
) -> UserPreferences:
    return UserPreferences(
        user_id=uuid4(),
        seniority=seniority,
        stack=stack,
        time_zone=None,
        min_salary=min_salary,
        min_salary_currency=min_salary_currency,
        languages=(),
        country=country,
        updated_at=None,
    )


def points_for(scored: ScoredJob | None, rule: str) -> int:
    assert scored is not None
    return sum(reason.points for reason in scored.reasons if reason.rule == rule)


def test_stack_rule_awards_proportional_points_for_matched_terms():
    job = make_job(tags=["python", "django"])
    prefs = make_prefs(stack=("python", "go"))

    scored = score_job(job, prefs)

    assert points_for(scored, "stack") == 20


def test_stack_rule_awards_full_points_when_all_terms_match():
    job = make_job(tags=["Golang", "Python"])
    prefs = make_prefs(stack=("go", "python"))

    scored = score_job(job, prefs)

    assert points_for(scored, "stack") == 40


def test_stack_rule_is_skipped_when_preferences_have_no_stack():
    scored = score_job(make_job(tags=["python"]), make_prefs())

    assert scored is not None
    assert all(reason.rule != "stack" for reason in scored.reasons)


def test_seniority_rule_matches_title_keywords():
    job = make_job(title="Senior Backend Engineer")
    prefs = make_prefs(seniority=(Seniority.SENIOR,))

    assert points_for(score_job(job, prefs), "seniority") == 20


def test_seniority_rule_scores_zero_on_mismatch():
    job = make_job(title="Junior Developer")
    prefs = make_prefs(seniority=(Seniority.SENIOR,))

    scored = score_job(job, prefs)

    assert scored is not None
    assert points_for(scored, "seniority") == 0
    assert any(reason.rule == "seniority" for reason in scored.reasons)


def test_seniority_rule_is_skipped_when_title_has_no_level():
    job = make_job(title="Engineer")
    prefs = make_prefs(seniority=(Seniority.SENIOR,))

    scored = score_job(job, prefs)

    assert scored is not None
    assert all(reason.rule != "seniority" for reason in scored.reasons)


def test_salary_rule_awards_points_when_max_meets_minimum_in_same_currency():
    job = make_job(salary_max=60000, salary_currency="USD")
    prefs = make_prefs(min_salary=50000, min_salary_currency="USD")

    assert points_for(score_job(job, prefs), "salary") == 15


def test_salary_rule_scores_zero_when_below_minimum():
    job = make_job(salary_max=40000, salary_currency="USD")
    prefs = make_prefs(min_salary=50000, min_salary_currency="USD")

    assert points_for(score_job(job, prefs), "salary") == 0


def test_salary_rule_is_skipped_on_currency_mismatch():
    job = make_job(salary_max=60000, salary_currency="EUR")
    prefs = make_prefs(min_salary=50000, min_salary_currency="USD")

    scored = score_job(job, prefs)

    assert scored is not None
    assert all(reason.rule != "salary" for reason in scored.reasons)


def test_clear_remote_location_awards_points():
    scored = score_job(make_job(remote_scope="Remote - Worldwide"), make_prefs())

    assert points_for(scored, "remote_location") == 25


def test_ambiguous_location_is_penalized_and_kept():
    scored = score_job(make_job(remote_scope=None), make_prefs())

    assert scored is not None
    assert points_for(scored, "remote_location") == -25
    assert any("ubicación" in reason.detail for reason in scored.reasons)


def test_blank_location_counts_as_ambiguous():
    scored = score_job(make_job(remote_scope="   "), make_prefs())

    assert points_for(scored, "remote_location") == -25


def test_matching_country_lock_awards_points_and_names_country():
    scored = score_job(make_job(remote_scope="Remote - Germany"), make_prefs(country="DE"))

    assert scored is not None
    assert points_for(scored, "remote_location") == 25
    location_reason = next(r for r in scored.reasons if r.rule == "remote_location")
    assert "Germany" in location_reason.detail


def test_non_matching_country_lock_excludes_job():
    scored = score_job(make_job(remote_scope="remote: United States"), make_prefs(country="AR"))

    assert scored is None


@pytest.mark.parametrize("regional_scope", ["Americas only", "Americas / Europe", "EMEA"])
def test_regional_lock_is_penalized_and_kept(regional_scope: str):
    scored = score_job(make_job(remote_scope=regional_scope), make_prefs(country="AR"))

    assert scored is not None
    assert points_for(scored, "remote_location") == -25


def test_null_user_country_penalizes_locked_job_without_excluding():
    scored = score_job(make_job(remote_scope="remote: United States"), make_prefs(country=None))

    assert scored is not None
    assert points_for(scored, "remote_location") == -25


@pytest.mark.parametrize("unknown_scope", ["Wakanda only", "Remote - Atlantis"])
def test_unknown_country_name_is_not_a_lock(unknown_scope: str):
    scored = score_job(make_job(remote_scope=unknown_scope), make_prefs(country="AR"))

    assert scored is not None
    assert points_for(scored, "remote_location") == 25


def test_remote_alone_is_not_a_lock():
    scored = score_job(make_job(remote_scope="Remote"), make_prefs(country="AR"))

    assert scored is not None
    assert points_for(scored, "remote_location") == 25


def test_perfect_match_scores_one_hundred():
    job = make_job(
        title="Senior Engineer",
        tags=["python"],
        remote_scope="Remote - Worldwide",
        salary_max=60000,
        salary_currency="USD",
    )
    prefs = make_prefs(
        stack=("python",),
        seniority=(Seniority.SENIOR,),
        min_salary=50000,
        min_salary_currency="USD",
    )

    scored = score_job(job, prefs)
    assert scored is not None
    assert scored.score == 100


def test_score_is_clamped_to_zero_when_penalty_exceeds_points():
    scored = score_job(make_job(title="Engineer", remote_scope=None), make_prefs())

    assert scored is not None
    assert scored.score == 0


def test_score_is_clamped_to_one_hundred_maximum():
    job = make_job(title="Senior Engineer", tags=["python"], remote_scope="Remote")
    prefs = make_prefs(stack=("python",), seniority=(Seniority.SENIOR,))

    scored = score_job(job, prefs)
    assert scored is not None
    assert 0 <= scored.score <= 100


@pytest.mark.parametrize(
    ("remote_scope", "expected"),
    [
        ("remote: United States", "US"),
        ("USA only", "US"),
        ("US only", "US"),
        ("United States only", "US"),
        ("Remote - Germany", "DE"),
        ("Germany only", "DE"),
        ("Remote: Argentina", "AR"),
        ("US, Remote", "US"),
        ("Germany (Remote)", "DE"),
        ("United States", "US"),
        ("Remote (UK only)", "GB"),
    ],
)
def test_detect_country_lock_recognizes_single_country_locks(
    remote_scope: str, expected: str
) -> None:
    assert detect_country_lock(remote_scope) == expected


@pytest.mark.parametrize(
    "remote_scope",
    [
        None,
        "",
        "   ",
        "Remote",
        "remote",
        "Remote - Worldwide",
        "Worldwide",
        "Anywhere",
        "Americas only",
        "Americas / Europe",
        "EMEA",
        "Remote, Americas",
        "US / Canada",
        "US & UK",
        "Wakanda only",
        "Remote - Atlantis",
        "Remote - Anywhere in the world",
    ],
)
def test_detect_country_lock_returns_none_for_non_locks_regions_and_unknown_names(
    remote_scope: str | None,
) -> None:
    assert detect_country_lock(remote_scope) is None
