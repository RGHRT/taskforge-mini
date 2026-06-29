class TemporaryProcessingError(Exception):
    """A recoverable processing failure that may succeed on retry."""


class PermanentProcessingError(Exception):
    """An unrecoverable processing failure that must not be retried."""
