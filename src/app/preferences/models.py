from datetime import datetime
from uuid import UUID

from sqlalchemy import CHAR, CheckConstraint, DateTime, ForeignKey, Integer, Text, Uuid, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


class UserPreferencesModel(Base):
    """SQLAlchemy model for the user_preferences table."""

    __tablename__ = "user_preferences"
    __table_args__ = (
        CheckConstraint(
            "(min_salary IS NULL) = (min_salary_currency IS NULL)",
            name="ck_user_preferences_salary_pair",
        ),
        CheckConstraint(
            "min_salary IS NULL OR min_salary >= 0",
            name="ck_user_preferences_min_salary_non_negative",
        ),
    )

    user_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
    )
    seniority: Mapped[list[str]] = mapped_column(
        ARRAY(Text),
        default=list,
        server_default=text("'{}'::text[]"),
    )
    stack: Mapped[list[str]] = mapped_column(
        ARRAY(Text),
        default=list,
        server_default=text("'{}'::text[]"),
    )
    time_zone: Mapped[str | None] = mapped_column(Text, nullable=True)
    min_salary: Mapped[int | None] = mapped_column(Integer, nullable=True)
    min_salary_currency: Mapped[str | None] = mapped_column(CHAR(3), nullable=True)
    languages: Mapped[list[str]] = mapped_column(
        ARRAY(Text),
        default=list,
        server_default=text("'{}'::text[]"),
    )
    country: Mapped[str | None] = mapped_column(CHAR(2), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
