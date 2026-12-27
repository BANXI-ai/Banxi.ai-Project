"""Safe, user-facing errors raised by the BANXI engine."""


class BanxiError(Exception):
    """Base class for expected application errors."""


class FileProcessingError(BanxiError):
    """The uploaded file cannot be read or has an unsupported format."""


class ValidationError(BanxiError):
    """Uploaded or normalized transaction data failed validation."""


class CategorizationError(BanxiError):
    """Gemini failed or returned an unusable categorization response."""

    def __init__(self, message: str, *, kind: str = "provider", status_code: int | None = None):
        super().__init__(message)
        self.kind = kind
        self.status_code = status_code


class ExportError(BanxiError):
    """The report could not be generated."""
