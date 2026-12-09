import html
import importlib.metadata
import logging
import math
import os
import re
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import httpx

from app.clock import Clock, SystemClock
from app.html import strip_html_tags
from app.jobs.domain import JobIn

logger = logging.getLogger(__name__)

REMOTIVE_API_URL = "https://remotive.com/api/remote-jobs"
REMOTEOK_API_URL = "https://remoteok.com/api"
GREENHOUSE_API_BASE_URL = "https://boards-api.greenhouse.io/v1/boards"
LEVER_API_BASE_URL = "https://api.lever.co/v0/postings"
DEFAULT_JOB_BOARDS_FILE = Path("config/job_boards.toml")
JOB_BOARDS_ENV_VAR = "JOB_BOARDS_FILE"
DEFAULT_HTTP_TIMEOUT_SECONDS = 20.0
PROJECT_URL = "https://landed-api.duckdns.org"
MIN_ANNUAL_SALARY = 1000
_THOUSAND_MULTIPLIER = 1000
_MS_PER_SECOND = 1000.0
_CURRENCY_CODE_LENGTH = 3

_CURRENCY_SYMBOL_MAP: dict[str, str] = {
    "$": "USD",
    "CA$": "CAD",
    "AU$": "AUD",
    "A$": "AUD",
    "NZ$": "NZD",
    "SG$": "SGD",
    "€": "EUR",
    "£": "GBP",
}

_KNOWN_CURRENCIES = frozenset(
    {
        "USD",
        "EUR",
        "GBP",
        "CAD",
        "AUD",
        "NZD",
        "CHF",
        "SEK",
        "NOK",
        "DKK",
        "PLN",
        "INR",
        "JPY",
        "BRL",
        "MXN",
        "SGD",
    }
)

_SALARY_REJECT_RE = re.compile(
    r"\b(?:hour|hourly|hr|day|daily|week|weekly|wk|month|monthly|mo|"
    r"doe|competitive|negotiable|equity|ote|bonus|up\s+to|from|starting)\b|\+",
    re.IGNORECASE,
)

_CURRENCY_PREFIX = r"(?:CA\$|AU\$|A\$|NZ\$|SG\$|[A-Z]{3}|[$€£])"
_AMOUNT_PATTERN = r"(?:\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?[kK]|\d+)"
_SALARY_RE = re.compile(
    rf"^(?:(?P<c1>{_CURRENCY_PREFIX})\s*)?(?P<n1>{_AMOUNT_PATTERN})"
    rf"(?:\s*(?:-|–|—|\bto\b)\s*(?:(?P<c2>{_CURRENCY_PREFIX})\s*)?(?P<n2>{_AMOUNT_PATTERN}))?"
    rf"(?:\s+(?P<c3>[A-Z]{{3}}))?"
    rf"(?:\s*(?:/|per)\s*(?:year|yr|annum)|\s+(?:annually|yearly|p\.?a\.?))?$",
    re.IGNORECASE,
)


def build_user_agent() -> str:
    """Build the User-Agent string identifying landed-api and its public URL."""
    try:
        version = importlib.metadata.version("landed-api")
    except importlib.metadata.PackageNotFoundError:
        version = "0.1.0"
    return f"landed-api/{version} (+{PROJECT_URL})"


def _resolve_currency_token(token: str | None) -> str | None:
    if not token:
        return None
    upper = token.strip().upper()
    if upper in _CURRENCY_SYMBOL_MAP:
        return _CURRENCY_SYMBOL_MAP[upper]
    if upper in _KNOWN_CURRENCIES:
        return upper
    return None


def _parse_amount(raw: str) -> int | None:
    cleaned = raw.strip().replace(",", "")
    if cleaned.lower().endswith("k"):
        try:
            value = float(cleaned[:-1]) * _THOUSAND_MULTIPLIER
        except ValueError:
            return None
        return round(value)
    if cleaned.isdigit():
        return int(cleaned)
    return None


def _resolve_salary_currency(
    c1: str | None,
    c2: str | None,
    c3: str | None,
) -> str | None:
    resolved: list[str] = []
    for raw in (c1, c2, c3):
        if raw is None:
            continue
        code = _resolve_currency_token(raw)
        if code is None:
            return None
        resolved.append(code)
    unique = set(resolved)
    if len(unique) != 1:
        return None
    return next(iter(unique))


def parse_remotive_salary(raw_salary: str | None) -> tuple[int | None, int | None, str | None]:
    """Parse an unambiguous annual Remotive salary string into (min, max, currency)."""
    if not isinstance(raw_salary, str):
        return None, None, None
    text = raw_salary.strip()
    if not text or _SALARY_REJECT_RE.search(text):
        return None, None, None

    match = _SALARY_RE.fullmatch(text)
    if match is None:
        return None, None, None

    currency = _resolve_salary_currency(match.group("c1"), match.group("c2"), match.group("c3"))
    if currency is None:
        return None, None, None

    min_val = _parse_amount(match.group("n1"))
    raw_n2 = match.group("n2")
    max_val = _parse_amount(raw_n2) if raw_n2 is not None else min_val
    if min_val is None or max_val is None:
        return None, None, None
    if min_val < MIN_ANNUAL_SALARY or min_val > max_val:
        return None, None, None
    return min_val, max_val, currency


def _clean_required_str(value: object) -> str | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        cleaned = str(value).strip()
        return cleaned or None
    if isinstance(value, str):
        cleaned = value.strip()
        return cleaned or None
    return None


def _clean_required_text(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    return cleaned or None


def _clean_optional_text(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    return cleaned or None


def _clean_description(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    stripped = strip_html_tags(value).strip()
    return stripped or None


def _clean_tags(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    return [tag.strip() for tag in value if isinstance(tag, str) and tag.strip()]


def _parse_iso_utc(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    try:
        parsed = datetime.fromisoformat(cleaned)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _parse_epoch_utc(value: object) -> datetime | None:
    if isinstance(value, bool) or value is None:
        return None
    timestamp: float | None = None
    if isinstance(value, (int, float)):
        timestamp = float(value)
    elif isinstance(value, str) and value.strip():
        try:
            timestamp = float(value.strip())
        except ValueError:
            return None
    if timestamp is None:
        return None
    try:
        return datetime.fromtimestamp(timestamp, tz=UTC)
    except (ValueError, OverflowError, OSError):
        return None


def _parse_positive_salary(value: object) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    parsed: int | None = None
    if isinstance(value, int):
        parsed = value
    elif isinstance(value, float):
        parsed = int(value)
    elif isinstance(value, str) and value.strip():
        try:
            parsed = int(value.strip())
        except ValueError:
            return None
    if parsed is None or parsed <= 0:
        return None
    return parsed


async def _fetch_json(
    url: str,
    *,
    client: httpx.AsyncClient | None,
    timeout_seconds: float,
    user_agent: str,
) -> object:
    headers = {"User-Agent": user_agent}
    if client is not None:
        response = await client.get(url, headers=headers, timeout=timeout_seconds)
        response.raise_for_status()
        return response.json()

    async with httpx.AsyncClient(timeout=timeout_seconds, headers=headers) as owned_client:
        response = await owned_client.get(url)
        response.raise_for_status()
        return response.json()


class RemotiveSource:
    """Adapter fetching and normalizing remote jobs from the Remotive public API."""

    name: str = "remotive"

    def __init__(
        self,
        *,
        client: httpx.AsyncClient | None = None,
        clock: Clock | None = None,
        url: str = REMOTIVE_API_URL,
        timeout_seconds: float = DEFAULT_HTTP_TIMEOUT_SECONDS,
        user_agent: str | None = None,
    ) -> None:
        self._client = client
        self._clock = clock or SystemClock()
        self._url = url
        self.timeout_seconds = timeout_seconds
        self._user_agent = user_agent or build_user_agent()

    def _map_item(self, item: Mapping[str, object], fetched_at: datetime) -> JobIn | None:
        external_id = _clean_required_str(item.get("id"))
        url = _clean_required_text(item.get("url"))
        title = _clean_required_text(item.get("title"))
        company = _clean_required_text(item.get("company_name"))
        if external_id is None or url is None or title is None or company is None:
            return None

        raw_salary = item.get("salary")
        salary_min, salary_max, salary_currency = parse_remotive_salary(
            raw_salary if isinstance(raw_salary, str) else None
        )
        return JobIn(
            source=self.name,
            external_id=external_id,
            url=url,
            title=title,
            company=company,
            description=_clean_description(item.get("description")),
            location=None,
            remote_scope=_clean_optional_text(item.get("candidate_required_location")),
            salary_min=salary_min,
            salary_max=salary_max,
            salary_currency=salary_currency,
            tags=_clean_tags(item.get("tags")),
            posted_at=_parse_iso_utc(item.get("publication_date")),
            fetched_at=fetched_at,
        )

    async def fetch(self) -> list[JobIn]:
        """Fetch and normalize all valid job offers from Remotive."""
        payload = await _fetch_json(
            self._url,
            client=self._client,
            timeout_seconds=self.timeout_seconds,
            user_agent=self._user_agent,
        )
        if not isinstance(payload, Mapping) or not isinstance(payload.get("jobs"), list):
            raise ValueError("Unexpected Remotive response payload")

        fetched_at = self._clock.now()
        jobs: list[JobIn] = []
        for raw_item in payload["jobs"]:
            if not isinstance(raw_item, Mapping):
                logger.warning("Skipping non-object Remotive job entry")
                continue
            mapped = self._map_item(raw_item, fetched_at)
            if mapped is None:
                logger.warning("Skipping invalid Remotive job id=%r", raw_item.get("id"))
                continue
            jobs.append(mapped)
        return jobs


class RemoteOkSource:
    """Adapter fetching and normalizing remote jobs from the Remote OK public API."""

    name: str = "remoteok"

    def __init__(
        self,
        *,
        client: httpx.AsyncClient | None = None,
        clock: Clock | None = None,
        url: str = REMOTEOK_API_URL,
        timeout_seconds: float = DEFAULT_HTTP_TIMEOUT_SECONDS,
        user_agent: str | None = None,
    ) -> None:
        self._client = client
        self._clock = clock or SystemClock()
        self._url = url
        self.timeout_seconds = timeout_seconds
        self._user_agent = user_agent or build_user_agent()

    def _map_item(self, item: Mapping[str, object], fetched_at: datetime) -> JobIn | None:
        external_id = _clean_required_str(item.get("id"))
        url = _clean_required_text(item.get("url"))
        title = _clean_required_text(item.get("position"))
        company = _clean_required_text(item.get("company"))
        if external_id is None or url is None or title is None or company is None:
            return None

        salary_min = _parse_positive_salary(item.get("salary_min"))
        salary_max = _parse_positive_salary(item.get("salary_max"))
        salary_currency = "USD" if (salary_min is not None or salary_max is not None) else None
        posted_at = _parse_iso_utc(item.get("date")) or _parse_epoch_utc(item.get("epoch"))

        return JobIn(
            source=self.name,
            external_id=external_id,
            url=url,
            title=title,
            company=company,
            description=_clean_description(item.get("description")),
            location=None,
            remote_scope=_clean_optional_text(item.get("location")),
            salary_min=salary_min,
            salary_max=salary_max,
            salary_currency=salary_currency,
            tags=_clean_tags(item.get("tags")),
            posted_at=posted_at,
            fetched_at=fetched_at,
        )

    async def fetch(self) -> list[JobIn]:
        """Fetch and normalize all valid job offers from Remote OK."""
        payload = await _fetch_json(
            self._url,
            client=self._client,
            timeout_seconds=self.timeout_seconds,
            user_agent=self._user_agent,
        )
        if not isinstance(payload, list):
            raise ValueError("Unexpected Remote OK response payload")

        fetched_at = self._clock.now()
        jobs: list[JobIn] = []
        for raw_item in payload:
            if not isinstance(raw_item, Mapping):
                logger.warning("Skipping non-object Remote OK entry")
                continue
            if "id" not in raw_item:
                continue
            mapped = self._map_item(raw_item, fetched_at)
            if mapped is None:
                logger.warning("Skipping invalid Remote OK job id=%r", raw_item.get("id"))
                continue
            jobs.append(mapped)
        return jobs


class JobBoardsConfigError(ValueError):
    """Raised when the job boards configuration file is missing or invalid."""


@dataclass(frozen=True, slots=True)
class GreenhouseBoardConfig:
    """Configured Greenhouse job board entry."""

    board_token: str
    company: str


@dataclass(frozen=True, slots=True)
class LeverBoardConfig:
    """Configured Lever job board entry."""

    site: str
    company: str


@dataclass(frozen=True, slots=True)
class JobBoardsConfig:
    """Validated company job board entries grouped by ATS provider."""

    greenhouse: tuple[GreenhouseBoardConfig, ...] = ()
    lever: tuple[LeverBoardConfig, ...] = ()


def _resolve_job_boards_path(boards_file: str | Path | None) -> Path:
    if boards_file is not None:
        if isinstance(boards_file, Path):
            return boards_file
        stripped = boards_file.strip()
        if not stripped:
            raise JobBoardsConfigError(f"{JOB_BOARDS_ENV_VAR} must not be empty")
        return Path(stripped)

    env_path = os.environ.get(JOB_BOARDS_ENV_VAR)
    if env_path is not None:
        stripped = env_path.strip()
        if not stripped:
            raise JobBoardsConfigError(f"{JOB_BOARDS_ENV_VAR} must not be empty")
        return Path(stripped)
    return DEFAULT_JOB_BOARDS_FILE


def _parse_single_board_entry(
    entry: object,
    *,
    section: str,
    index: int,
    key_field: str,
    path: Path,
) -> tuple[str, str]:
    if not isinstance(entry, Mapping):
        raise JobBoardsConfigError(
            f"Invalid job boards config '{path}': {section}[{index}] must be a table"
        )
    allowed_keys = {key_field, "company"}
    unknown_keys = set(entry.keys()) - allowed_keys
    if unknown_keys:
        joined = ", ".join(sorted(unknown_keys))
        raise JobBoardsConfigError(
            f"Invalid job boards config '{path}': {section}[{index}] unexpected key(s): {joined}"
        )
    identifier = _clean_optional_text(entry.get(key_field))
    company = _clean_optional_text(entry.get("company"))
    if identifier is None or company is None:
        raise JobBoardsConfigError(
            f"Invalid job boards config '{path}': {section}[{index}] requires non-empty "
            f"'{key_field}' and 'company'"
        )
    return identifier, company


def _parse_board_entries(
    raw_entries: object,
    *,
    section: str,
    key_field: str,
    path: Path,
) -> list[tuple[str, str]]:
    if raw_entries is None:
        return []
    if not isinstance(raw_entries, list):
        raise JobBoardsConfigError(
            f"Invalid job boards config '{path}': '{section}' must be an array of tables"
        )
    seen_keys: set[str] = set()
    parsed: list[tuple[str, str]] = []
    for index, entry in enumerate(raw_entries):
        identifier, company = _parse_single_board_entry(
            entry,
            section=section,
            index=index,
            key_field=key_field,
            path=path,
        )
        normalized = identifier.lower()
        if normalized in seen_keys:
            raise JobBoardsConfigError(
                f"Invalid job boards config '{path}': duplicate {section} {key_field} "
                f"'{identifier}'"
            )
        seen_keys.add(normalized)
        parsed.append((identifier, company))
    return parsed


def load_job_boards_config(boards_file: str | Path | None = None) -> JobBoardsConfig:
    """Load and validate Greenhouse and Lever company boards from a TOML file."""
    path = _resolve_job_boards_path(boards_file)
    if not path.is_file():
        raise JobBoardsConfigError(f"Job boards config file not found: {path}")

    try:
        raw_text = path.read_text(encoding="utf-8")
        payload = tomllib.loads(raw_text)
    except OSError as exc:
        raise JobBoardsConfigError(f"Could not read job boards config '{path}': {exc}") from exc
    except tomllib.TOMLDecodeError as exc:
        raise JobBoardsConfigError(f"Invalid TOML in job boards config '{path}': {exc}") from exc

    unknown_sections = set(payload.keys()) - {"greenhouse", "lever"}
    if unknown_sections:
        joined = ", ".join(sorted(unknown_sections))
        raise JobBoardsConfigError(
            f"Invalid job boards config '{path}': unexpected section(s): {joined}"
        )

    greenhouse_entries = _parse_board_entries(
        payload.get("greenhouse"),
        section="greenhouse",
        key_field="board_token",
        path=path,
    )
    lever_entries = _parse_board_entries(
        payload.get("lever"),
        section="lever",
        key_field="site",
        path=path,
    )
    return JobBoardsConfig(
        greenhouse=tuple(
            GreenhouseBoardConfig(board_token=token, company=company)
            for token, company in greenhouse_entries
        ),
        lever=tuple(
            LeverBoardConfig(site=site, company=company) for site, company in lever_entries
        ),
    )


def _clean_escaped_description(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    return _clean_description(html.unescape(value))


def _extract_greenhouse_location(value: object) -> str | None:
    if not isinstance(value, Mapping):
        return None
    return _clean_optional_text(value.get("name"))


def _extract_greenhouse_tags(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    tags: list[str] = []
    for dept in value:
        if not isinstance(dept, Mapping):
            continue
        dept_name = _clean_optional_text(dept.get("name"))
        if dept_name is not None and dept_name not in tags:
            tags.append(dept_name)
    return tags


# "Remote" as its own location token: "Remote", "Remote - Germany",
# "Americas (Remote)", "US, Remote". Rejects "Remote Sensing" in a city.
_GREENHOUSE_REMOTE_LOCATION = re.compile(
    r"(?:^|[(\-–,/])\s*remote\s*(?:$|[)\-–,/(])", re.IGNORECASE
)
# Title fallback only when no location is given: "Engineer (Remote)", "Engineer - Remote".
_GREENHOUSE_REMOTE_TITLE_SUFFIX = re.compile(r"[(\-–,]\s*remote\)?\s*$", re.IGNORECASE)


def _is_greenhouse_remote(title: str, location: str | None) -> bool:
    if location is not None:
        return _GREENHOUSE_REMOTE_LOCATION.search(location) is not None
    return _GREENHOUSE_REMOTE_TITLE_SUFFIX.search(title) is not None


def _parse_epoch_ms_utc(value: object) -> datetime | None:
    if isinstance(value, bool) or value is None:
        return None
    milliseconds: float | None = None
    if isinstance(value, (int, float)):
        milliseconds = float(value)
    elif isinstance(value, str) and value.strip():
        try:
            milliseconds = float(value.strip())
        except ValueError:
            return None
    if milliseconds is None or not math.isfinite(milliseconds):
        return None
    return _parse_epoch_utc(milliseconds / _MS_PER_SECOND)


def _extract_lever_tags(categories: Mapping[str, object]) -> list[str]:
    tags: list[str] = []
    for key in ("team", "commitment"):
        tag = _clean_optional_text(categories.get(key))
        if tag is not None and tag not in tags:
            tags.append(tag)
    return tags


def _extract_lever_salary(value: object) -> tuple[int | None, int | None, str | None]:
    if not isinstance(value, Mapping):
        return None, None, None
    salary_min = _parse_positive_salary(value.get("min"))
    salary_max = _parse_positive_salary(value.get("max"))
    if salary_min is None and salary_max is None:
        return None, None, None
    raw_currency = _clean_optional_text(value.get("currency"))
    currency = (
        raw_currency.upper()
        if raw_currency is not None
        and len(raw_currency) == _CURRENCY_CODE_LENGTH
        and raw_currency.isalpha()
        else None
    )
    return salary_min, salary_max, currency


class GreenhouseSource:
    """Adapter fetching and normalizing remote jobs from a Greenhouse board."""

    source_name: str = "greenhouse"

    def __init__(
        self,
        board_token: str,
        company: str,
        *,
        client: httpx.AsyncClient | None = None,
        clock: Clock | None = None,
        base_url: str = GREENHOUSE_API_BASE_URL,
    ) -> None:
        cleaned_token = board_token.strip()
        cleaned_company = company.strip()
        if not cleaned_token:
            raise ValueError("Greenhouse board_token must not be empty")
        if not cleaned_company:
            raise ValueError("Greenhouse company must not be empty")

        self._board_token = cleaned_token
        self._company = cleaned_company
        self.name = f"{self.source_name}:{cleaned_token}"
        self._client = client
        self._clock = clock or SystemClock()
        self._url = f"{base_url.rstrip('/')}/{cleaned_token}/jobs?content=true"
        self.timeout_seconds = DEFAULT_HTTP_TIMEOUT_SECONDS
        self._user_agent = build_user_agent()
        self.last_skipped_non_remote = 0

    def _map_item(self, item: Mapping[str, object], fetched_at: datetime) -> JobIn | None:
        external_id = _clean_required_str(item.get("id"))
        url = _clean_required_text(item.get("absolute_url"))
        title = _clean_required_text(item.get("title"))
        if external_id is None or url is None or title is None:
            return None

        location = _extract_greenhouse_location(item.get("location"))
        return JobIn(
            source=self.source_name,
            external_id=external_id,
            url=url,
            title=title,
            company=self._company,
            description=_clean_escaped_description(item.get("content")),
            location=location,
            remote_scope=location,
            salary_min=None,
            salary_max=None,
            salary_currency=None,
            tags=_extract_greenhouse_tags(item.get("departments")),
            posted_at=_parse_iso_utc(item.get("updated_at")),
            fetched_at=fetched_at,
        )

    async def fetch(self) -> list[JobIn]:
        """Fetch and normalize remote job offers from the configured Greenhouse board."""
        payload = await _fetch_json(
            self._url,
            client=self._client,
            timeout_seconds=self.timeout_seconds,
            user_agent=self._user_agent,
        )
        if not isinstance(payload, Mapping) or not isinstance(payload.get("jobs"), list):
            raise ValueError(
                f"Unexpected Greenhouse response payload for board={self._board_token}"
            )

        fetched_at = self._clock.now()
        jobs: list[JobIn] = []
        skipped_non_remote = 0
        for raw_item in payload["jobs"]:
            if not isinstance(raw_item, Mapping):
                logger.warning("Skipping non-object Greenhouse entry board=%s", self._board_token)
                continue
            mapped = self._map_item(raw_item, fetched_at)
            if mapped is None:
                logger.warning(
                    "Skipping invalid Greenhouse job board=%s id=%r",
                    self._board_token,
                    raw_item.get("id"),
                )
                continue
            if not _is_greenhouse_remote(mapped.title, mapped.location):
                skipped_non_remote += 1
                continue
            jobs.append(mapped)

        self.last_skipped_non_remote = skipped_non_remote
        if skipped_non_remote > 0:
            logger.debug(
                "Filtered %d non-remote jobs from %s",
                skipped_non_remote,
                self.name,
            )
        return jobs


class LeverSource:
    """Adapter fetching and normalizing remote jobs from a Lever postings site."""

    source_name: str = "lever"

    def __init__(
        self,
        site: str,
        company: str,
        *,
        client: httpx.AsyncClient | None = None,
        clock: Clock | None = None,
        base_url: str = LEVER_API_BASE_URL,
    ) -> None:
        cleaned_site = site.strip()
        cleaned_company = company.strip()
        if not cleaned_site:
            raise ValueError("Lever site must not be empty")
        if not cleaned_company:
            raise ValueError("Lever company must not be empty")

        self._site = cleaned_site
        self._company = cleaned_company
        self.name = f"{self.source_name}:{cleaned_site}"
        self._client = client
        self._clock = clock or SystemClock()
        self._url = f"{base_url.rstrip('/')}/{cleaned_site}?mode=json"
        self.timeout_seconds = DEFAULT_HTTP_TIMEOUT_SECONDS
        self._user_agent = build_user_agent()
        self.last_skipped_non_remote = 0

    def _map_item(self, item: Mapping[str, object], fetched_at: datetime) -> JobIn | None:
        external_id = _clean_required_str(item.get("id"))
        url = _clean_required_text(item.get("hostedUrl"))
        title = _clean_required_text(item.get("text"))
        if external_id is None or url is None or title is None:
            return None

        raw_categories = item.get("categories")
        categories: Mapping[str, object] = (
            raw_categories if isinstance(raw_categories, Mapping) else {}
        )
        location = _clean_optional_text(categories.get("location"))
        workplace_type = (_clean_optional_text(item.get("workplaceType")) or "").lower()
        remote_scope = f"{workplace_type}: {location}" if location is not None else workplace_type

        description = _clean_optional_text(item.get("descriptionPlain"))
        if description is None:
            description = _clean_description(item.get("description"))

        salary_min, salary_max, salary_currency = _extract_lever_salary(item.get("salaryRange"))
        return JobIn(
            source=self.source_name,
            external_id=external_id,
            url=url,
            title=title,
            company=self._company,
            description=description,
            location=location,
            remote_scope=remote_scope or None,
            salary_min=salary_min,
            salary_max=salary_max,
            salary_currency=salary_currency,
            tags=_extract_lever_tags(categories),
            posted_at=_parse_epoch_ms_utc(item.get("createdAt")),
            fetched_at=fetched_at,
        )

    async def fetch(self) -> list[JobIn]:
        """Fetch and normalize remote job offers from the configured Lever site."""
        payload = await _fetch_json(
            self._url,
            client=self._client,
            timeout_seconds=self.timeout_seconds,
            user_agent=self._user_agent,
        )
        if not isinstance(payload, list):
            raise ValueError(f"Unexpected Lever response payload for site={self._site}")

        fetched_at = self._clock.now()
        jobs: list[JobIn] = []
        skipped_non_remote = 0
        for raw_item in payload:
            if not isinstance(raw_item, Mapping):
                logger.warning("Skipping non-object Lever entry site=%s", self._site)
                continue
            mapped = self._map_item(raw_item, fetched_at)
            if mapped is None:
                logger.warning(
                    "Skipping invalid Lever job site=%s id=%r",
                    self._site,
                    raw_item.get("id"),
                )
                continue
            workplace_type = _clean_optional_text(raw_item.get("workplaceType"))
            if workplace_type is None or workplace_type.lower() != "remote":
                skipped_non_remote += 1
                continue
            jobs.append(mapped)

        self.last_skipped_non_remote = skipped_non_remote
        if skipped_non_remote > 0:
            logger.debug(
                "Filtered %d non-remote jobs from %s",
                skipped_non_remote,
                self.name,
            )
        return jobs
