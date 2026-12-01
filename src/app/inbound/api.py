from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status

from app.clock import Clock
from app.config import Settings
from app.inbound.dependencies import get_inbound_email_service
from app.inbound.domain import WebhookHeaders, verify_webhook_signature
from app.inbound.schemas import InboundEmailAcceptedResponse
from app.inbound.service import InboundEmailService

router = APIRouter(prefix="/inbound", tags=["inbound"])


async def _read_bounded_body(request: Request, max_bytes: int) -> bytes:
    """Read request body up to max_bytes, rejecting oversized payloads with HTTP 413."""
    content_length = request.headers.get("content-length")
    if content_length is not None:
        try:
            declared_size = int(content_length)
        except ValueError:
            declared_size = -1
        if declared_size > max_bytes:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail="Payload too large",
            )

    buffer = bytearray()
    async for chunk in request.stream():
        buffer.extend(chunk)
        if len(buffer) > max_bytes:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail="Payload too large",
            )
    return bytes(buffer)


@router.post(
    "/email",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=InboundEmailAcceptedResponse,
)
async def receive_inbound_email(
    request: Request,
    inbound_service: Annotated[InboundEmailService, Depends(get_inbound_email_service)],
) -> InboundEmailAcceptedResponse:
    """Receive a signed raw RFC 822 / MIME email from the Cloudflare Email Worker."""
    settings: Settings = request.app.state.settings
    clock: Clock = request.app.state.clock

    raw_body = await _read_bounded_body(request, settings.inbound_max_bytes)

    headers = WebhookHeaders(
        recipient=request.headers.get("x-landed-recipient", ""),
        timestamp=request.headers.get("x-landed-timestamp", ""),
        signature=request.headers.get("x-landed-signature", ""),
    )
    verify_webhook_signature(
        settings.inbound_webhook_secret.get_secret_value(),
        headers,
        raw_body,
        clock.now(),
    )

    await inbound_service.receive_email(recipient=headers.recipient, raw_body=raw_body)
    return InboundEmailAcceptedResponse()
