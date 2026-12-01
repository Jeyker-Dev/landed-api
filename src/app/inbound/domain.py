import hashlib
import hmac
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from email import message_from_bytes, policy
from email.errors import (
    FirstHeaderLineIsContinuationDefect,
    MessageError,
    MissingHeaderBodySeparatorDefect,
)
from email.message import EmailMessage, MIMEPart
from html.parser import HTMLParser
from typing import Protocol
from uuid import UUID

from app.inbound.errors import InvalidEmailPayload, InvalidWebhookSignature

MAX_WEBHOOK_TIMESTAMP_DRIFT_SECONDS = 300

_HEADER_NAME_RE = re.compile(r"^[A-Za-z0-9_-]+$")
_STANDARD_EMAIL_HEADERS = frozenset(
    {
        "from",
        "to",
        "cc",
        "bcc",
        "subject",
        "date",
        "message-id",
        "content-type",
        "mime-version",
        "received",
        "return-path",
        "sender",
        "reply-to",
        "delivered-to",
    }
)
_BLOCK_HTML_TAGS = frozenset(
    {
        "p",
        "div",
        "br",
        "li",
        "tr",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "blockquote",
        "section",
        "article",
        "header",
        "footer",
    }
)
_IGNORED_HTML_TAGS = frozenset({"script", "style"})


class _HTMLTextExtractor(HTMLParser):
    """Extract readable plain text from an HTML fragment without script/style noise."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._ignore_depth = 0
        self._parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        _ = attrs
        lowered = tag.lower()
        if lowered in _IGNORED_HTML_TAGS:
            self._ignore_depth += 1
        elif lowered in _BLOCK_HTML_TAGS and self._ignore_depth == 0:
            self._parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        lowered = tag.lower()
        if lowered in _IGNORED_HTML_TAGS and self._ignore_depth > 0:
            self._ignore_depth -= 1
        elif lowered in _BLOCK_HTML_TAGS and self._ignore_depth == 0:
            self._parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._ignore_depth == 0:
            self._parts.append(data)

    def extract_text(self) -> str:
        raw_lines = "".join(self._parts).splitlines()
        cleaned: list[str] = []
        for line in raw_lines:
            normalized = re.sub(r"[ \t]+", " ", line).strip()
            if normalized:
                cleaned.append(normalized)
        return "\n".join(cleaned)


def _strip_html_tags(html_content: str) -> str:
    extractor = _HTMLTextExtractor()
    extractor.feed(html_content)
    extractor.close()
    return extractor.extract_text()


@dataclass(frozen=True, slots=True)
class WebhookHeaders:
    """Signed headers sent by the Cloudflare inbound email worker."""

    recipient: str
    timestamp: str
    signature: str


@dataclass(frozen=True, slots=True)
class ParsedEmail:
    """Normalized fields extracted from a raw RFC 822 / MIME email."""

    message_id: str
    from_address: str
    subject: str | None
    body_text: str
    body_html: str | None
    sent_at: datetime | None


@dataclass(frozen=True, slots=True)
class InboundEmail:
    """Domain entity representing a stored inbound email scoped to a user."""

    id: UUID
    user_id: UUID
    message_id: str
    from_address: str
    subject: str | None
    body_text: str
    body_html: str | None
    sent_at: datetime | None
    received_at: datetime
    raw_size: int


class InboundEmailRepository(Protocol):
    """Persistence port for inbound email entities."""

    async def add_if_absent(self, email: InboundEmail) -> bool: ...


def verify_webhook_signature(
    secret: str,
    headers: WebhookHeaders,
    raw_body: bytes,
    now: datetime,
) -> None:
    """Verify HMAC-SHA256 webhook signature and 300-second timestamp freshness window."""
    if (
        not headers.recipient.strip()
        or not headers.timestamp.strip()
        or not headers.signature.strip()
    ):
        raise InvalidWebhookSignature("Invalid webhook signature")

    try:
        timestamp_seconds = int(headers.timestamp)
    except ValueError as exc:
        raise InvalidWebhookSignature("Invalid webhook signature") from exc

    now_seconds = int(now.timestamp())
    if abs(now_seconds - timestamp_seconds) > MAX_WEBHOOK_TIMESTAMP_DRIFT_SECONDS:
        raise InvalidWebhookSignature("Invalid webhook signature")

    signed_payload = f"{headers.timestamp}.{headers.recipient}.".encode() + raw_body
    expected_signature = hmac.new(
        secret.encode("utf-8"),
        signed_payload,
        hashlib.sha256,
    ).hexdigest()

    if not hmac.compare_digest(expected_signature, headers.signature):
        raise InvalidWebhookSignature("Invalid webhook signature")


def _validate_email_structure(raw_body: bytes, msg: EmailMessage) -> None:
    if not raw_body.strip():
        raise InvalidEmailPayload("Invalid email payload")

    keys = msg.keys()
    if not keys:
        raise InvalidEmailPayload("Invalid email payload")

    structural_defects = (MissingHeaderBodySeparatorDefect, FirstHeaderLineIsContinuationDefect)
    if any(isinstance(defect, structural_defects) for defect in msg.defects):
        raise InvalidEmailPayload("Invalid email payload")

    if not all(_HEADER_NAME_RE.match(name) for name in keys):
        raise InvalidEmailPayload("Invalid email payload")

    if not any(name.lower() in _STANDARD_EMAIL_HEADERS for name in keys):
        raise InvalidEmailPayload("Invalid email payload")


def _extract_from_address(msg: EmailMessage) -> str:
    from_header = msg["From"]
    if from_header is None:
        return ""
    addresses = getattr(from_header, "addresses", ())
    if addresses and getattr(addresses[0], "addr_spec", ""):
        return str(addresses[0].addr_spec).strip().lower()
    return str(from_header).strip()


def _extract_subject(msg: EmailMessage) -> str | None:
    subject_header = msg["Subject"]
    if subject_header is None:
        return None
    return str(subject_header)


def _extract_message_id(msg: EmailMessage, raw_body: bytes) -> str:
    raw_id = msg["Message-ID"]
    if raw_id is not None:
        cleaned = str(raw_id).strip()
        if cleaned:
            return cleaned
    return hashlib.sha256(raw_body).hexdigest()


def _extract_sent_at(msg: EmailMessage) -> datetime | None:
    date_header = msg["Date"]
    if date_header is None:
        return None
    dt = getattr(date_header, "datetime", None)
    if not isinstance(dt, datetime):
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _read_text_part(part: MIMEPart) -> str:
    try:
        content = part.get_content()
    except (LookupError, UnicodeDecodeError, ValueError):
        payload = part.get_payload(decode=True)
        if isinstance(payload, bytes):
            return payload.decode("utf-8", errors="replace").replace("\r\n", "\n")
        return ""
    if isinstance(content, str):
        return content.replace("\r\n", "\n")
    return ""


def parse_inbound_email(raw_body: bytes) -> ParsedEmail:
    """Parse raw RFC 822 / MIME bytes into normalized fields without storing attachments."""
    try:
        parsed_message = message_from_bytes(raw_body, policy=policy.default)
    except (MessageError, ValueError, TypeError) as exc:
        raise InvalidEmailPayload("Invalid email payload") from exc

    if not isinstance(parsed_message, EmailMessage):
        raise InvalidEmailPayload("Invalid email payload")

    _validate_email_structure(raw_body, parsed_message)

    try:
        from_address = _extract_from_address(parsed_message)
        subject = _extract_subject(parsed_message)
        message_id = _extract_message_id(parsed_message, raw_body)
        sent_at = _extract_sent_at(parsed_message)
        plain_part = parsed_message.get_body(preferencelist=("plain",))
        html_part = parsed_message.get_body(preferencelist=("html",))
    except (MessageError, ValueError, TypeError, KeyError, IndexError) as exc:
        raise InvalidEmailPayload("Invalid email payload") from exc

    body_html = _read_text_part(html_part) if isinstance(html_part, MIMEPart) else None
    if isinstance(plain_part, MIMEPart):
        body_text = _read_text_part(plain_part)
    elif body_html is not None:
        body_text = _strip_html_tags(body_html)
    else:
        body_text = ""

    return ParsedEmail(
        message_id=message_id,
        from_address=from_address,
        subject=subject,
        body_text=body_text,
        body_html=body_html,
        sent_at=sent_at,
    )
