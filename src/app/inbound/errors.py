from app.errors import BusinessRuleError


class InvalidWebhookSignature(BusinessRuleError):  # noqa: N818
    """Raised when an inbound webhook request fails signature or timestamp checks."""


class InvalidEmailPayload(BusinessRuleError):  # noqa: N818
    """Raised when an inbound webhook body cannot be parsed as an email."""
