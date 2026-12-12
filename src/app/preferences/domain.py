import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Protocol
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.preferences.catalog import normalize_stack_term
from app.preferences.countries import lookup_country_code
from app.preferences.errors import InvalidPreferences

_CURRENCY_CODE_RE = re.compile(r"^[A-Z]{3}$")
_LANGUAGE_CODE_RE = re.compile(r"^[a-z]{2}$")


class Seniority(StrEnum):
    """Allowed seniority levels for user job-search preferences."""

    JUNIOR = "junior"
    MID = "mid"
    SENIOR = "senior"
    STAFF = "staff"
    LEAD = "lead"


@dataclass(frozen=True, slots=True)
class PreferencesInput:
    """Raw preferences input prior to domain validation and normalization."""

    seniority: Sequence[str] = ()
    stack: Sequence[str] = ()
    time_zone: str | None = None
    min_salary: int | None = None
    min_salary_currency: str | None = None
    languages: Sequence[str] = ()
    country: str | None = None


@dataclass(frozen=True, slots=True)
class NormalizedPreferences:
    """Validated and normalized preferences input ready to persist."""

    seniority: tuple[Seniority, ...]
    stack: tuple[str, ...]
    time_zone: str | None
    min_salary: int | None
    min_salary_currency: str | None
    languages: tuple[str, ...]
    country: str | None = None


@dataclass(frozen=True, slots=True)
class UserPreferences:
    """Domain entity representing a user's stored or default job-search preferences."""

    user_id: UUID
    seniority: tuple[Seniority, ...]
    stack: tuple[str, ...]
    time_zone: str | None
    min_salary: int | None
    min_salary_currency: str | None
    languages: tuple[str, ...]
    updated_at: datetime | None
    country: str | None = None


def default_user_preferences(user_id: UUID) -> UserPreferences:
    """Return empty default preferences for a user without stored preferences."""
    return UserPreferences(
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


def normalize_seniority_list(values: Sequence[str]) -> list[Seniority]:
    """Validate, lowercase, trim, and deduplicate seniority values preserving order."""
    seen: set[Seniority] = set()
    normalized: list[Seniority] = []
    for raw in values:
        cleaned = raw.strip().lower()
        try:
            level = Seniority(cleaned)
        except ValueError as exc:
            allowed = ", ".join(member.value for member in Seniority)
            raise InvalidPreferences(
                f"Unknown seniority {raw!r}; expected one of: {allowed}."
            ) from exc
        if level not in seen:
            seen.add(level)
            normalized.append(level)
    return normalized


def normalize_stack_list(values: Sequence[str]) -> list[str]:
    """Resolve stack items against the closed catalog and deduplicate preserving order."""
    seen: set[str] = set()
    normalized: list[str] = []
    for raw in values:
        slug = normalize_stack_term(raw)
        if slug is None:
            raise InvalidPreferences(f"Unknown stack technology {raw!r}.")
        if slug not in seen:
            seen.add(slug)
            normalized.append(slug)
    return normalized


def normalize_time_zone(value: str | None) -> str | None:
    """Trim and validate an IANA time zone name using zoneinfo.ZoneInfo."""
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        raise InvalidPreferences("Time zone must be a valid IANA time zone name or null.")
    try:
        ZoneInfo(cleaned)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise InvalidPreferences(f"Invalid IANA time zone {value!r}.") from exc
    return cleaned


def normalize_salary_filter(
    min_salary: int | None,
    currency: str | None,
) -> tuple[int | None, str | None]:
    """Validate and normalize the paired minimum salary and ISO 4217 currency code."""
    if min_salary is None and currency is None:
        return None, None
    if min_salary is None or currency is None:
        raise InvalidPreferences(
            "min_salary and min_salary_currency must both be set or both be null."
        )
    if isinstance(min_salary, bool) or min_salary < 0:
        raise InvalidPreferences("min_salary must be an integer greater than or equal to 0.")

    cleaned_currency = currency.strip().upper()
    if not _CURRENCY_CODE_RE.fullmatch(cleaned_currency):
        raise InvalidPreferences(
            f"Invalid min_salary_currency {currency!r}; expected a 3-letter ISO 4217 code."
        )
    return min_salary, cleaned_currency


def normalize_languages_list(values: Sequence[str]) -> list[str]:
    """Validate, trim, lowercase, and deduplicate ISO 639-1 two-letter language codes."""
    seen: set[str] = set()
    normalized: list[str] = []
    for raw in values:
        cleaned = raw.strip().lower()
        if not _LANGUAGE_CODE_RE.fullmatch(cleaned):
            raise InvalidPreferences(
                f"Invalid language code {raw!r}; expected a 2-letter ISO 639-1 code."
            )
        if cleaned not in seen:
            seen.add(cleaned)
            normalized.append(cleaned)
    return normalized


def normalize_country(value: str | None) -> str | None:
    """Trim, uppercase, and validate an ISO 3166-1 alpha-2 country code."""
    if value is None:
        return None
    code = lookup_country_code(value)
    if code is None:
        raise InvalidPreferences(
            f"Invalid country code {value!r}; expected a valid ISO 3166-1 alpha-2 code."
        )
    return code


def validate_and_normalize_preferences(raw: PreferencesInput) -> NormalizedPreferences:
    """Validate and normalize a full user preferences payload."""
    normalized_salary, normalized_currency = normalize_salary_filter(
        raw.min_salary, raw.min_salary_currency
    )
    return NormalizedPreferences(
        seniority=tuple(normalize_seniority_list(raw.seniority)),
        stack=tuple(normalize_stack_list(raw.stack)),
        time_zone=normalize_time_zone(raw.time_zone),
        min_salary=normalized_salary,
        min_salary_currency=normalized_currency,
        languages=tuple(normalize_languages_list(raw.languages)),
        country=normalize_country(raw.country),
    )


class UserPreferencesRepository(Protocol):
    """Persistence port for user job-search preferences."""

    async def get_by_user_id(self, user_id: UUID) -> UserPreferences | None: ...

    async def upsert(
        self,
        user_id: UUID,
        preferences: NormalizedPreferences,
        updated_at: datetime,
    ) -> UserPreferences: ...
