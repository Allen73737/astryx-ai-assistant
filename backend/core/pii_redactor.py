"""PII Redactor Engine — Ultra-Fast Automatic Sensitive Information Sanitizer.

Prevents sensitive tokens, passwords, API keys, emails, credit cards, and SSNs from ever being written to disk or logged.
"""

from __future__ import annotations

import re
import structlog

logger = structlog.get_logger(__name__)

# Regular expressions for sensitive patterns
PATTERNS = {
    "OPENAI_API_KEY": (r"sk-[a-zA-Z0-9_\-]{8,64}", "[REDACTED_OPENAI_KEY]"),
    "GENERIC_API_KEY": (r"(?i)(api[_-]?key|access[_-]?token|auth[_-]?token)[\s:=]+['\"]?([a-zA-Z0-9_\-]{16,64})['\"]?", r"\1: [REDACTED_KEY]"),
    "AWS_KEY": (r"(A3T[A-Z0-9]|AKIA|AGPA|AIDA|AROA|AIPA|ANPA|ANVA|ASIA)[A-Z0-9]{16}", "[REDACTED_AWS_KEY]"),
    "JWT_TOKEN": (r"eyJ[a-zA-Z0-9_-]+\.eyJ[a-zA-Z0-9_-]+\.[a-zA-Z0-9_-]+", "[REDACTED_JWT_TOKEN]"),
    "EMAIL": (r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}", "[REDACTED_EMAIL]"),
    "CREDIT_CARD": (r"\b(?:\d[ -]*?){13,16}\b", "[REDACTED_CARD_NUMBER]"),
    "SSN": (r"\b\d{3}-\d{2}-\d{4}\b", "[REDACTED_SSN]"),
    "PASSWORD_PARAM": (r"(?i)(password|passwd|secret|private[_-]?key)[\s:=]+['\"]?([^\s'\"]{4,64})['\"]?", r"\1: [REDACTED_SECRET]"),
}


class PIIRedactor:
    def __init__(self):
        self._compiled_patterns = [
            (name, re.compile(pat), repl) for name, (pat, repl) in PATTERNS.items()
        ]

    def redact(self, text: str) -> str:
        """Sanitize all PII in text string before disk storage or logging."""
        if not text:
            return text

        redacted = text
        for name, regex, repl in self._compiled_patterns:
            try:
                redacted = regex.sub(repl, redacted)
            except Exception as err:
                logger.debug("PII regex substitution error", pattern=name, error=str(err))

        return redacted


pii_redactor = PIIRedactor()
