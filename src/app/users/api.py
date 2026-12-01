from typing import Annotated

from fastapi import APIRouter, Depends, Request

from app.auth.dependencies import get_current_user
from app.config import Settings
from app.users.domain import User, format_inbound_email
from app.users.schemas import UserResponse

router = APIRouter(prefix="/users", tags=["users"])


@router.get("/me", response_model=UserResponse)
async def read_current_user(
    request: Request,
    current_user: Annotated[User, Depends(get_current_user)],
) -> UserResponse:
    """Return the currently authenticated user."""
    settings: Settings = request.app.state.settings
    return UserResponse(
        id=current_user.id,
        email=current_user.email,
        inbound_email=format_inbound_email(
            current_user.inbound_local_part,
            settings.inbound_email_domain,
        ),
        is_active=current_user.is_active,
        created_at=current_user.created_at,
    )
