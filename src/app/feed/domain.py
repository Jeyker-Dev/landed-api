import re
from dataclasses import dataclass

from app.jobs.domain import Job
from app.preferences.catalog import normalize_stack_term
from app.preferences.countries import resolve_country_name
from app.preferences.domain import Seniority, UserPreferences

STACK_POINTS = 40
SENIORITY_POINTS = 20
SALARY_POINTS = 15
REMOTE_LOCATION_POINTS = 25
AMBIGUOUS_LOCATION_PENALTY = -25

_SENIORITY_PATTERNS: tuple[tuple[Seniority, re.Pattern[str]], ...] = (
    (Seniority.JUNIOR, re.compile(r"\b(junior|jr)\b", re.IGNORECASE)),
    (Seniority.SENIOR, re.compile(r"\b(senior|sr)\b", re.IGNORECASE)),
    (Seniority.STAFF, re.compile(r"\bstaff\b", re.IGNORECASE)),
    (Seniority.LEAD, re.compile(r"\b(lead|principal|head)\b", re.IGNORECASE)),
    (Seniority.MID, re.compile(r"\bmid(-level)?\b", re.IGNORECASE)),
)
_REMOTE_ONLY_RE = re.compile(r"^remote$", re.IGNORECASE)
_REMOTE_PREFIX_RE = re.compile(r"^remote\s*[:\-–—,/]\s*", re.IGNORECASE)
_REMOTE_SUFFIX_RE = re.compile(r"\s*[:\-–—,/]\s*remote$", re.IGNORECASE)
_REMOTE_WRAPPED_PREFIX_RE = re.compile(r"^remote\s*\((.+)\)$", re.IGNORECASE)
_REMOTE_WRAPPED_SUFFIX_RE = re.compile(r"\s*\(\s*remote\s*\)$", re.IGNORECASE)
_ONLY_SUFFIX_RE = re.compile(r"\s+only$", re.IGNORECASE)


def detect_country_lock(remote_scope: str | None) -> str | None:
    """Return the ISO 3166-1 alpha-2 code for a single-country lock, or None."""
    if remote_scope is None:
        return None
    candidate = " ".join(remote_scope.strip().split())
    if not candidate or _REMOTE_ONLY_RE.fullmatch(candidate):
        return None

    wrapped_prefix = _REMOTE_WRAPPED_PREFIX_RE.fullmatch(candidate)
    if wrapped_prefix is not None:
        candidate = wrapped_prefix.group(1).strip()
    else:
        candidate = _REMOTE_PREFIX_RE.sub("", candidate, count=1).strip()
        candidate = _REMOTE_WRAPPED_SUFFIX_RE.sub("", candidate).strip()
        candidate = _REMOTE_SUFFIX_RE.sub("", candidate).strip()

    if candidate.startswith("(") and candidate.endswith(")"):
        candidate = candidate[1:-1].strip()

    candidate = _ONLY_SUFFIX_RE.sub("", candidate).strip()
    return resolve_country_name(candidate)


@dataclass(frozen=True, slots=True)
class ScoreReason:
    """One scoring rule outcome, shown to the user next to the offer."""

    rule: str
    points: int
    detail: str


@dataclass(frozen=True, slots=True)
class ScoredJob:
    """A job with its 0-100 compatibility score and the reasons behind it."""

    job: Job
    score: int
    reasons: tuple[ScoreReason, ...]


def score_job(job: Job, prefs: UserPreferences) -> ScoredJob:
    """Score one job against one user's preferences. Pure: no I/O."""
    reasons: list[ScoreReason] = []
    for rule_reason in (
        _stack_reason(job, prefs),
        _seniority_reason(job, prefs),
        _salary_reason(job, prefs),
        _location_reason(job),
    ):
        if rule_reason is not None:
            reasons.append(rule_reason)
    total = sum(reason.points for reason in reasons)
    return ScoredJob(job=job, score=max(0, min(100, total)), reasons=tuple(reasons))


def _stack_reason(job: Job, prefs: UserPreferences) -> ScoreReason | None:
    if not prefs.stack:
        return None
    job_terms = {
        canonical for tag in job.tags if (canonical := normalize_stack_term(tag)) is not None
    }
    matched = [term for term in prefs.stack if term in job_terms]
    points = round(STACK_POINTS * len(matched) / len(prefs.stack))
    detail = f"stack coincidente: {', '.join(matched)}" if matched else "sin coincidencias de stack"
    return ScoreReason(rule="stack", points=points, detail=detail)


def _seniority_reason(job: Job, prefs: UserPreferences) -> ScoreReason | None:
    if not prefs.seniority:
        return None
    level = _infer_seniority(job.title)
    if level is None:
        return None
    if level in prefs.seniority:
        return ScoreReason(
            rule="seniority",
            points=SENIORITY_POINTS,
            detail=f"seniority coincidente: {level.value}",
        )
    return ScoreReason(
        rule="seniority",
        points=0,
        detail=f"seniority distinta: {level.value}",
    )


def _salary_reason(job: Job, prefs: UserPreferences) -> ScoreReason | None:
    if prefs.min_salary is None or prefs.min_salary_currency is None:
        return None
    if job.salary_currency != prefs.min_salary_currency:
        return None
    offered = job.salary_max if job.salary_max is not None else job.salary_min
    if offered is None:
        return None
    if offered >= prefs.min_salary:
        return ScoreReason(
            rule="salary",
            points=SALARY_POINTS,
            detail=f"salario por encima del mínimo ({prefs.min_salary_currency})",
        )
    return ScoreReason(
        rule="salary",
        points=0,
        detail=f"salario por debajo del mínimo ({prefs.min_salary_currency})",
    )


def _location_reason(job: Job) -> ScoreReason:
    scope = (job.remote_scope or "").strip()
    if scope:
        return ScoreReason(
            rule="remote_location",
            points=REMOTE_LOCATION_POINTS,
            detail=f"ubicación remota declarada: {scope}",
        )
    return ScoreReason(
        rule="remote_location",
        points=AMBIGUOUS_LOCATION_PENALTY,
        detail="ubicación no clara: verificar antes de postular",
    )


def _infer_seniority(title: str) -> Seniority | None:
    for level, pattern in _SENIORITY_PATTERNS:
        if pattern.search(title):
            return level
    return None
