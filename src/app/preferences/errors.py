from app.errors import BusinessRuleError


class InvalidPreferences(BusinessRuleError):  # noqa: N818
    """Raised when user job-search preferences fail domain validation."""
