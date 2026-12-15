"""Remove credential-bearing URLs from log messages."""

import re

# Matches http(s):// and ws(s):// URLs up to the first whitespace. Trailing
# punctuation is left attached rather than parsed out -- over-redacting a
# closing quote is harmless, under-redacting a key is not.
_URL_PATTERN = re.compile(r"(?:https?|wss?)://\S+", re.IGNORECASE)

REDACTION_PLACEHOLDER = "<redacted-url>"


def redact_urls(text: object) -> str:
    """Returns `text` as a string with any embedded URLs replaced.

    Args:
        text: Typically an Exception; anything str()-able is accepted so
            callers can pass the exception directly.

    Returns:
        The string form with every http(s)/ws(s) URL replaced by
        REDACTION_PLACEHOLDER. Falls back to the exception's type name if
        the result would otherwise be empty, so a log line is never blank.
    """
    rendered = str(text)
    redacted = _URL_PATTERN.sub(REDACTION_PLACEHOLDER, rendered)
    if not redacted.strip():
        return type(text).__name__
    return redacted
