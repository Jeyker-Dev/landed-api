from dataclasses import FrozenInstanceError
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest

import app.preferences.domain as domain_module
from app.preferences.domain import (
    NormalizedPreferences,
    PreferencesInput,
    Seniority,
    UserPreferences,
    default_user_preferences,
    normalize_country,
    normalize_languages_list,
    normalize_salary_filter,
    normalize_seniority_list,
    normalize_stack_list,
    normalize_time_zone,
    validate_and_normalize_preferences,
)
from app.preferences.errors import InvalidPreferences


def test_seniority_enum_values() -> None:
    assert [member.value for member in Seniority] == [
        "junior",
        "mid",
        "senior",
        "staff",
        "lead",
    ]


def test_normalize_seniority_list_trims_lowercases_and_dedupes() -> None:
    assert normalize_seniority_list([]) == []
    assert normalize_seniority_list([" Senior ", "MID", "senior", "lead"]) == [
        Seniority.SENIOR,
        Seniority.MID,
        Seniority.LEAD,
    ]


@pytest.mark.parametrize("bad_value", ["", "  ", "principal", "intern", "executive"])
def test_normalize_seniority_list_rejects_invalid_values(bad_value: str) -> None:
    with pytest.raises(InvalidPreferences):
        normalize_seniority_list([bad_value])


def test_normalize_stack_list_maps_aliases_and_dedupes() -> None:
    assert normalize_stack_list([]) == []
    assert normalize_stack_list(["  Py ", "python", "k8s", "KUBERNETES", "Node.JS"]) == [
        "python",
        "kubernetes",
        "node",
    ]


@pytest.mark.parametrize("bad_value", ["", "   ", "cobol", "nonexistent-stack"])
def test_normalize_stack_list_rejects_unknown_values(bad_value: str) -> None:
    with pytest.raises(InvalidPreferences):
        normalize_stack_list(["python", bad_value])


def test_normalize_time_zone_accepts_none_and_valid_iana_names() -> None:
    assert normalize_time_zone(None) is None
    assert normalize_time_zone("UTC") == "UTC"
    assert normalize_time_zone("  America/Argentina/Buenos_Aires ") == (
        "America/Argentina/Buenos_Aires"
    )
    assert normalize_time_zone("Europe/Madrid") == "Europe/Madrid"


@pytest.mark.parametrize(
    "bad_tz",
    ["", "   ", "Mars/Olympus", "america/new_york", "NotATimezone", "UTC+3"],
)
def test_normalize_time_zone_rejects_invalid_iana_names(bad_tz: str) -> None:
    with pytest.raises(InvalidPreferences):
        normalize_time_zone(bad_tz)


def test_normalize_salary_filter_accepts_paired_values_and_both_null() -> None:
    assert normalize_salary_filter(None, None) == (None, None)
    assert normalize_salary_filter(0, " usd ") == (0, "USD")
    assert normalize_salary_filter(120000, "eur") == (120000, "EUR")


def test_normalize_salary_filter_rejects_unpaired_values() -> None:
    with pytest.raises(InvalidPreferences):
        normalize_salary_filter(50000, None)
    with pytest.raises(InvalidPreferences):
        normalize_salary_filter(None, "USD")


def test_normalize_salary_filter_rejects_negative_or_bool_salary() -> None:
    with pytest.raises(InvalidPreferences):
        normalize_salary_filter(-1, "USD")
    with pytest.raises(InvalidPreferences):
        normalize_salary_filter(True, "USD")


@pytest.mark.parametrize("bad_currency", ["", "  ", "US", "USDD", "US1", "123", "€€€"])
def test_normalize_salary_filter_rejects_invalid_currency(bad_currency: str) -> None:
    with pytest.raises(InvalidPreferences):
        normalize_salary_filter(50000, bad_currency)


def test_normalize_languages_list_trims_lowercases_and_dedupes() -> None:
    assert normalize_languages_list([]) == []
    assert normalize_languages_list([" ES ", "en", "es", "PT", "pt "]) == ["es", "en", "pt"]


@pytest.mark.parametrize("bad_lang", ["", "  ", "e", "eng", "12", "e1", "áé"])
def test_normalize_languages_list_rejects_non_iso639_1_codes(bad_lang: str) -> None:
    with pytest.raises(InvalidPreferences):
        normalize_languages_list(["en", bad_lang])


def test_normalize_country_accepts_none_and_uppercases_valid_iso_codes() -> None:
    assert normalize_country(None) is None
    assert normalize_country("AR") == "AR"
    assert normalize_country(" ar ") == "AR"
    assert normalize_country("de") == "DE"
    assert normalize_country("Us") == "US"


@pytest.mark.parametrize("bad_country", ["", "   ", "XX", "ZZ", "USA", "Argentina", "12", "A1"])
def test_normalize_country_rejects_invalid_or_unknown_codes(bad_country: str) -> None:
    with pytest.raises(InvalidPreferences):
        normalize_country(bad_country)


def test_validate_and_normalize_preferences_produces_clean_input() -> None:
    normalized = validate_and_normalize_preferences(
        PreferencesInput(
            seniority=[" Senior ", "mid", "SENIOR"],
            stack=["py", "PostgreSQL", "postgres"],
            time_zone=" America/New_York ",
            min_salary=100000,
            min_salary_currency=" usd ",
            languages=[" EN ", "es", "en"],
            country=" ar ",
        )
    )
    assert normalized == NormalizedPreferences(
        seniority=(Seniority.SENIOR, Seniority.MID),
        stack=("python", "postgresql"),
        time_zone="America/New_York",
        min_salary=100000,
        min_salary_currency="USD",
        languages=("en", "es"),
        country="AR",
    )


def test_user_preferences_dataclass_is_frozen_and_defaults_are_empty() -> None:
    user_id = uuid4()
    defaults = default_user_preferences(user_id)
    assert defaults == UserPreferences(
        user_id=user_id,
        seniority=(),
        stack=(),
        time_zone=None,
        min_salary=None,
        min_salary_currency=None,
        languages=(),
        country=None,
        updated_at=None,
    )

    prefs = UserPreferences(
        user_id=user_id,
        seniority=(Seniority.SENIOR,),
        stack=("python",),
        time_zone="UTC",
        min_salary=90000,
        min_salary_currency="USD",
        languages=("en",),
        country="AR",
        updated_at=datetime(2026, 12, 9, 12, 0, tzinfo=UTC),
    )
    with pytest.raises(FrozenInstanceError):
        prefs.time_zone = "Europe/London"  # type: ignore[misc]


def test_preferences_domain_does_not_import_framework_libraries() -> None:
    assert domain_module.__file__ is not None
    source_text = Path(domain_module.__file__).read_text(encoding="utf-8")
    for forbidden in ("fastapi", "pydantic", "sqlalchemy", "random"):
        assert forbidden not in source_text
