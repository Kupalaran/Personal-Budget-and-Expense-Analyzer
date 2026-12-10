"""Custom exception classes shared by every module.

Syllabus topics: EXCEPTIONS, INHERITANCE
All application errors inherit from ``BudgetAppError`` so a caller can catch
"anything our app raised on purpose" with one ``except`` clause, while still
being able to catch a specific kind (for example ``CurrencyServiceError``).
"""


class BudgetAppError(Exception):
    """Base class for errors that carry a message safe to show to the user."""


class DatabaseError(BudgetAppError):
    """A database operation failed (wraps ``sqlite3.Error``)."""


class CSVImportError(BudgetAppError):
    """An uploaded or local CSV file cannot be processed at all."""


class AuthError(BudgetAppError):
    """Wrong username or password, or the account is disabled."""


class DuplicateUserError(BudgetAppError):
    """Someone tried to register a username that already exists."""


class CurrencyServiceError(BudgetAppError):
    """The exchange-rate API is down, slow, rate-limited or returned bad data."""


class QuickChartServiceError(BudgetAppError):
    """The QuickChart image API is down, slow, or returned an invalid response."""


class EmailServiceError(BudgetAppError):
    """Sending the monthly report email failed."""


class PipelineError(BudgetAppError):
    """A pipeline stage failed in a way that stops the whole run."""

    def __init__(self, message, stage=None):
        super().__init__(message)
        self.stage = stage


class RowValidationError(BudgetAppError):
    """One input row is invalid. The pipeline rejects the row and keeps going."""

    def __init__(self, line, reasons):
        self.line = line
        self.reasons = dict(reasons)  # field -> message
        text = "; ".join(f"{field}: {msg}" for field, msg in self.reasons.items())
        super().__init__(f"Line {line}: {text}")
