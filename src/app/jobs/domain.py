import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol, runtime_checkable
from uuid import UUID

_COMPANY_SUFFIXES = frozenset({"inc", "llc", "ltd", "gmbh", "sa", "corp"})
_DOTTED_INITIALISM_RE = re.compile(r"\b(?:[a-z]\.){2,}[a-z]?\b|\b[a-z]\.[a-z]\b")
_PUNCTUATION_RE = re.compile(r"[\W_]+")


def _strip_accents(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", value)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def _normalize_tokens(value: str) -> list[str]:
    cleaned = _strip_accents(value).lower()
    cleaned = _DOTTED_INITIALISM_RE.sub(lambda match: match.group(0).replace(".", ""), cleaned)
    cleaned = _PUNCTUATION_RE.sub(" ", cleaned)
    return cleaned.split()


def build_dedup_key(company: str, title: str) -> str:
    """Build a normalized cross-source deduplication key from company and title.

    Lowercases, strips accents, collapses punctuation and whitespace, and drops
    trailing common corporate suffixes while keeping seniority terms intact.
    """
    company_tokens = _normalize_tokens(company)
    stripped_company = list(company_tokens)
    while stripped_company and stripped_company[-1] in _COMPANY_SUFFIXES:
        stripped_company.pop()
    final_company_tokens = stripped_company or company_tokens
    title_tokens = _normalize_tokens(title)
    return f"{' '.join(final_company_tokens)}::{' '.join(title_tokens)}"


@dataclass(frozen=True, slots=True)
class JobIn:
    """Normalized job offer input prior to persistence and deduplication."""

    source: str
    external_id: str
    url: str
    title: str
    company: str
    fetched_at: datetime
    description: str | None = None
    location: str | None = None
    remote_scope: str | None = None
    salary_min: int | None = None
    salary_max: int | None = None
    salary_currency: str | None = None
    tags: list[str] = field(default_factory=list)
    posted_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class Job:
    """Domain entity representing a normalized, persisted job offer."""

    id: UUID
    source: str
    external_id: str
    url: str
    title: str
    company: str
    fetched_at: datetime
    dedup_key: str
    description: str | None = None
    location: str | None = None
    remote_scope: str | None = None
    salary_min: int | None = None
    salary_max: int | None = None
    salary_currency: str | None = None
    tags: list[str] = field(default_factory=list)
    posted_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class UpsertResult:
    """Counts produced by a batch job upsert."""

    inserted: int = 0
    updated: int = 0
    skipped_duplicates: int = 0


@dataclass(frozen=True, slots=True)
class JobPage:
    """Paginated slice of job offers together with the total row count."""

    items: list[Job]
    total: int


class JobRepository(Protocol):
    """Persistence port for normalized job offers."""

    async def upsert_many(self, jobs: Sequence[JobIn]) -> UpsertResult: ...

    async def list_jobs(self, limit: int = 20, offset: int = 0) -> JobPage: ...

    async def list_all(self) -> list[Job]: ...


@runtime_checkable
class JobSource(Protocol):
    """External job source port returning normalized job offers."""

    name: str

    async def fetch(self) -> list[JobIn]: ...


@dataclass(frozen=True, slots=True)
class SourceIngestResult:
    """Outcome summary produced by ingesting a single job source."""

    source: str
    fetched: int = 0
    inserted: int = 0
    updated: int = 0
    skipped_duplicates: int = 0
    error: str | None = None
