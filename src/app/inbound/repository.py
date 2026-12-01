from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.inbound.domain import InboundEmail
from app.inbound.models import InboundEmailModel


class SqlAlchemyInboundEmailRepository:
    """SQLAlchemy implementation of InboundEmailRepository."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add_if_absent(self, email: InboundEmail) -> bool:
        """Insert an inbound email unless (user_id, message_id) already exists."""
        stmt = (
            pg_insert(InboundEmailModel)
            .values(
                id=email.id,
                user_id=email.user_id,
                message_id=email.message_id,
                from_address=email.from_address,
                subject=email.subject,
                body_text=email.body_text,
                body_html=email.body_html,
                sent_at=email.sent_at,
                received_at=email.received_at,
                raw_size=email.raw_size,
            )
            .on_conflict_do_nothing(index_elements=["user_id", "message_id"])
            .returning(InboundEmailModel.id)
        )
        result = await self._session.execute(stmt)
        inserted = result.scalar_one_or_none() is not None
        await self._session.commit()
        return inserted
