"""
Exception classes for the summary service.
"""


class SummaryError(Exception):
    """Base class for summary-related errors."""


class StateNotFoundError(SummaryError):
    """Raised when state cannot be found."""


class SummaryGenerationError(SummaryError):
    """Raised when summary generation fails."""


class IncompleteAdventureError(SummaryError):
    """The saved adventure is not ready for Memory Lane."""
