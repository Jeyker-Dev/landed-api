import hashlib
import hmac
from dataclasses import FrozenInstanceError
from datetime import UTC, datetime
from email.message import EmailMessage
from pathlib import Path
from uuid import uuid4

import pytest

import app.inbound.domain as domain_module
from app.errors import BusinessRuleError
from app.inbound.domain import (
    InboundEmail,
    WebhookHeaders,
    parse_inbound_email,
    verify_webhook_signature,
)
from app.inbound.errors import InvalidEmailPayload, InvalidWebhookSignature

SECRET = "test-inbound-webhook-secret-32-chars"


def _sign(
    *,
    secret: str = SECRET,
    timestamp: str,
    recipient: str,
    raw_body: bytes,
) -> str:
    payload = f"{timestamp}.{recipient}.".encode() + raw_body
    return hmac.new(secret.encode("utf-8"), payload, hashlib.sha256).hexdigest()


def test_inbound_domain_does_not_import_framework_libraries() -> None:
    assert domain_module.__file__ is not None
    source_text = Path(domain_module.__file__).read_text(encoding="utf-8")
    for forbidden in ("fastapi", "pydantic", "sqlalchemy"):
        assert forbidden not in source_text


def test_inbound_email_dataclass_is_frozen() -> None:
    now = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)
    record = InboundEmail(
        id=uuid4(),
        user_id=uuid4(),
        message_id="<abc@example.com>",
        from_address="recruiter@example.com",
        subject="Hello",
        body_text="Body",
        body_html=None,
        sent_at=now,
        received_at=now,
        raw_size=128,
    )

    with pytest.raises(FrozenInstanceError):
        record.subject = "Changed"  # type: ignore[misc]


def test_verify_webhook_signature_accepts_valid_signature_and_boundary_drift() -> None:
    now = datetime(2026, 11, 30, 12, 0, 0, tzinfo=UTC)
    raw_body = b"From: a@b.com\r\n\r\nHello"
    recipient = "alice.1234567890@in.landed.local"

    for offset in (0, -300, 300):
        ts = str(int(now.timestamp()) + offset)
        headers = WebhookHeaders(
            recipient=recipient,
            timestamp=ts,
            signature=_sign(timestamp=ts, recipient=recipient, raw_body=raw_body),
        )
        verify_webhook_signature(SECRET, headers, raw_body, now)


def test_verify_webhook_signature_matches_worker_contract_vector() -> None:
    # Shared contract vector mirrored in worker/test/index.test.ts.
    raw_body = (
        b'From: "Acme Recruiting" <jobs@acme.com>\r\n'
        b"To: alice.8f3k2q1234@in.landed.local\r\n"
        b"Subject: Oferta: Caf\xe9\r\n"
        b"Message-ID: <contract-1@acme.com>\r\n"
        b"Content-Type: text/plain; charset=iso-8859-1\r\n"
        b"\r\n"
        b"Hola caf\xe9"
    )
    headers = WebhookHeaders(
        recipient="alice.8f3k2q1234@in.landed.local",
        timestamp="1796050800",
        signature="d220aa871bfec0e8798a3b874af7cef6da8aba54414cde2735568dc6e7092809",
    )
    now = datetime.fromtimestamp(1796050800, tz=UTC)

    verify_webhook_signature(SECRET, headers, raw_body, now)


@pytest.mark.parametrize("offset", [-301, 301])
def test_verify_webhook_signature_rejects_stale_and_future_timestamps(offset: int) -> None:
    now = datetime(2026, 11, 30, 12, 0, 0, tzinfo=UTC)
    raw_body = b"From: a@b.com\r\n\r\nHello"
    recipient = "alice.1234567890@in.landed.local"
    ts = str(int(now.timestamp()) + offset)
    headers = WebhookHeaders(
        recipient=recipient,
        timestamp=ts,
        signature=_sign(timestamp=ts, recipient=recipient, raw_body=raw_body),
    )

    with pytest.raises(InvalidWebhookSignature) as exc_info:
        verify_webhook_signature(SECRET, headers, raw_body, now)

    assert isinstance(exc_info.value, BusinessRuleError)


def test_verify_webhook_signature_rejects_tampering_wrong_secret_and_missing_headers() -> None:
    now = datetime(2026, 11, 30, 12, 0, 0, tzinfo=UTC)
    raw_body = b"From: a@b.com\r\n\r\nHello"
    recipient = "alice.1234567890@in.landed.local"
    ts = str(int(now.timestamp()))
    valid_sig = _sign(timestamp=ts, recipient=recipient, raw_body=raw_body)

    bad_cases = [
        WebhookHeaders(recipient=recipient, timestamp=ts, signature=valid_sig.upper()),
        WebhookHeaders(
            recipient=recipient,
            timestamp=ts,
            signature=_sign(
                secret="wrong-secret-key-with-at-least-32-chars",
                timestamp=ts,
                recipient=recipient,
                raw_body=raw_body,
            ),
        ),
        WebhookHeaders(
            recipient="bob.1234567890@in.landed.local", timestamp=ts, signature=valid_sig
        ),
        WebhookHeaders(recipient="", timestamp=ts, signature=valid_sig),
        WebhookHeaders(recipient=recipient, timestamp="", signature=valid_sig),
        WebhookHeaders(recipient=recipient, timestamp="not-a-number", signature=valid_sig),
        WebhookHeaders(recipient=recipient, timestamp=ts, signature=""),
    ]

    for headers in bad_cases:
        with pytest.raises(InvalidWebhookSignature):
            verify_webhook_signature(SECRET, headers, raw_body, now)

    with pytest.raises(InvalidWebhookSignature):
        verify_webhook_signature(
            SECRET,
            WebhookHeaders(recipient=recipient, timestamp=ts, signature=valid_sig),
            b"From: a@b.com\r\n\r\nTampered",
            now,
        )


def test_parse_inbound_email_plain_text() -> None:
    raw = (
        b'From: "Jane Recruiter" <Jane.Recruiter@Company.COM>\r\n'
        b"To: alice.1234567890@in.landed.local\r\n"
        b"Subject: Senior Python Role\r\n"
        b"Message-ID: <msg-001@company.com>\r\n"
        b"Date: Mon, 30 Nov 2026 10:30:00 -0400\r\n"
        b"Content-Type: text/plain; charset=utf-8\r\n"
        b"\r\n"
        b"Hello Alice,\r\nWe liked your profile."
    )

    parsed = parse_inbound_email(raw)

    assert parsed.message_id == "<msg-001@company.com>"
    assert parsed.from_address == "jane.recruiter@company.com"
    assert parsed.subject == "Senior Python Role"
    assert parsed.body_text == "Hello Alice,\nWe liked your profile."
    assert parsed.body_html is None
    assert parsed.sent_at == datetime(2026, 11, 30, 14, 30, tzinfo=UTC)


def test_parse_inbound_email_html_only_strips_tags_for_body_text() -> None:
    raw = (
        b"From: jobs@acme.io\r\n"
        b"Subject: HTML Update\r\n"
        b"Message-ID: <html-1@acme.io>\r\n"
        b"Content-Type: text/html; charset=utf-8\r\n"
        b"\r\n"
        b"<html><head><style>p { color: red; }</style></head>"
        b"<body><h1>Interview</h1><p>Hello &amp; welcome!</p>"
        b"<p>See you <b>Tuesday</b>.</p><script>alert(1)</script></body></html>"
    )

    parsed = parse_inbound_email(raw)

    assert parsed.body_html is not None
    assert "<p>Hello &amp; welcome!</p>" in parsed.body_html
    assert "<" not in parsed.body_text
    assert "color: red" not in parsed.body_text
    assert "alert(1)" not in parsed.body_text
    assert "Interview" in parsed.body_text
    assert "Hello & welcome!" in parsed.body_text
    assert "See you Tuesday." in parsed.body_text


def test_parse_inbound_email_multipart_alternative_prefers_plain_and_ignores_attachments() -> None:
    msg = EmailMessage()
    msg["From"] = "recruiter@example.com"
    msg["Subject"] = "Multipart Offer"
    msg["Message-ID"] = "<multi-1@example.com>"
    msg["Date"] = "Mon, 30 Nov 2026 12:00:00 +0000"
    msg.set_content("Plain text version of the offer.")
    msg.add_alternative("<p>HTML version of the offer.</p>", subtype="html")
    msg.add_attachment(
        b"Attachment text that must be ignored",
        maintype="text",
        subtype="plain",
        filename="notes.txt",
    )
    msg.add_attachment(
        b"%PDF-1.4 fake pdf",
        maintype="application",
        subtype="pdf",
        filename="offer.pdf",
    )

    parsed = parse_inbound_email(msg.as_bytes())

    assert parsed.body_text == "Plain text version of the offer.\n"
    assert parsed.body_html == "<p>HTML version of the offer.</p>\n"
    assert "Attachment text" not in parsed.body_text


def test_parse_inbound_email_decodes_rfc2047_encoded_subject_and_non_utf8_charset() -> None:
    raw = (
        b'From: "=?UTF-8?B?Sm9zw6k=?=" <jose@example.com>\r\n'
        b"Subject: =?UTF-8?Q?Oferta:_Caf=C3=A9_y_c=C3=B3digo?=\r\n"
        b"Message-ID: <latin1@example.com>\r\n"
        b"Content-Type: text/plain; charset=iso-8859-1\r\n"
        b"Content-Transfer-Encoding: quoted-printable\r\n"
        b"\r\n"
        b"Espa=F1a y caf=E9"
    )

    parsed = parse_inbound_email(raw)

    assert parsed.from_address == "jose@example.com"
    assert parsed.subject == "Oferta: Café y código"
    assert parsed.body_text == "España y café"


def test_parse_inbound_email_missing_date_and_missing_message_id() -> None:
    raw = (
        b"From: sender@example.com\r\n"
        b"Content-Type: text/plain; charset=utf-8\r\n"
        b"\r\n"
        b"No date and no message-id."
    )

    parsed = parse_inbound_email(raw)

    assert parsed.message_id == hashlib.sha256(raw).hexdigest()
    assert parsed.subject is None
    assert parsed.sent_at is None
    assert parsed.body_text == "No date and no message-id."


def test_parse_inbound_email_handles_invalid_and_naive_dates() -> None:
    invalid_date_raw = b"From: sender@example.com\r\nDate: not-a-real-date\r\n\r\nBody"
    assert parse_inbound_email(invalid_date_raw).sent_at is None

    naive_date_raw = (
        b"From: sender@example.com\r\nDate: Mon, 30 Nov 2026 12:00:00 -0000\r\n\r\nBody"
    )
    parsed = parse_inbound_email(naive_date_raw)
    assert parsed.sent_at == datetime(2026, 11, 30, 12, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    "garbage",
    [
        b"",
        b"   \r\n  ",
        b"just plain garbage without headers",
        b"\x00\x01\x02\xff\xfe\xfd",
        b'{"not": "an email"}',
    ],
)
def test_parse_inbound_email_rejects_unparseable_garbage(garbage: bytes) -> None:
    with pytest.raises(InvalidEmailPayload) as exc_info:
        parse_inbound_email(garbage)

    assert isinstance(exc_info.value, BusinessRuleError)
