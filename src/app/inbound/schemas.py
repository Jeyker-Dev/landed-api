from typing import Literal

from pydantic import BaseModel


class InboundEmailAcceptedResponse(BaseModel):
    """HTTP 202 acknowledgement returned by POST /inbound/email."""

    status: Literal["accepted"] = "accepted"
