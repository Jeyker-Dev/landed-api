import logging
from uuid import uuid4

from app.clock import Clock
from app.inbound.domain import (
    InboundEmail,
    InboundEmailRepository,
    parse_inbound_email,
)
from app.users.service import UserService

logger = logging.getLogger(__name__)


class InboundEmailService:
    """Application service handling inbound forwarded emails."""

    def __init__(
        self,
        users: UserService,
        emails: InboundEmailRepository,
        clock: Clock,
    ) -> None:
        self._users = users
        self._emails = emails
        self._clock = clock

    async def receive_email(self, recipient: str, raw_body: bytes) -> bool:
        """Parse and store an inbound email for the matching active user, or drop silently."""
        parsed = parse_inbound_email(raw_body)
        user = await self._users.get_by_inbound_email(recipient)
        if user is None or not user.is_active:
            logger.info("Inbound email dropped for unknown recipient=%r", recipient)
            return False

        inbound_email = InboundEmail(
            id=uuid4(),
            user_id=user.id,
            message_id=parsed.message_id,
            from_address=parsed.from_address,
            subject=parsed.subject,
            body_text=parsed.body_text,
            body_html=parsed.body_html,
            sent_at=parsed.sent_at,
            received_at=self._clock.now(),
            raw_size=len(raw_body),
        )
        inserted = await self._emails.add_if_absent(inbound_email)
        if not inserted:
            logger.info(
                "Duplicate inbound email dropped for user_id=%s message_id=%r",
                user.id,
                parsed.message_id,
            )
            return False
        return True
