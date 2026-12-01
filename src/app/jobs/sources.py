import importlib.metadata
import logging
import re
from collections.abc import Mapping
from datetime import UTC, datetime

import httpx

from app.clock import Clock, SystemClock
from app.html import strip_html_tags
from app.jobs.domain import JobIn

logger = logging.getLogger(__name__)

REMOTIVE_API_URL = "https://remotive.com/api/remote-jobs"
REMOTEOK_API_URL = "https://remoteok.com/api"
DEFAULT_HTTP_TIMEOUT_SECONDS = 20.0
PROJECT_URL = "https://landed-api.duckdns.org"
MIN_ANNUAL_SALARY = 1000
_THOUSAND_MULTIPLIER = 1000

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
