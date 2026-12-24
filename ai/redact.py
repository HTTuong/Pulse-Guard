"""Take secrets and addresses out of a text before it can leave this machine.

All data in this project is synthetic, so this is not patient-data anonymisation. It keeps
credentials (tokens, passwords, database addresses, API keys) and e-mail addresses out of prompts.
It works on patterns: a secret with an unusual shape can pass, so it is a second line of defence
behind "do not log secrets" (docs/security-testing.md).
"""

import re

RULES: tuple[tuple[str, re.Pattern[str], str], ...] = (
    ("jwt", re.compile(r"\beyJ[\w-]{5,}\.[\w-]{5,}\.[\w-]{5,}"), "[JWT]"),
    ("bearer", re.compile(r"(?i)\b(bearer)\s+[\w.~+/=-]{8,}"), r"\1 [TOKEN]"),
    ("url-password", re.compile(r"(\w+(?:\+\w+)?://[^\s:/@]+):[^\s/@]+@"), r"\1:[PASSWORD]@"),
    ("api-key", re.compile(r"\bsk-[A-Za-z0-9_-]{16,}"), "[API-KEY]"),
    (
        "secret-field",
        re.compile(
            r"""(?ix)
            (["']?[\w-]*(?:password|passwd|secret|token|api[_-]?key|credential)[\w-]*["']?
             \s*[:=]\s*)
            (?!\[)("[^"]*"|'[^']*'|[^\s,;}]+)"""
        ),
        r"\1[SECRET]",
    ),
    ("email", re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b"), "[EMAIL]"),
)


def redact(text: str) -> str:
    for _, pattern, replacement in RULES:
        text = pattern.sub(replacement, text)
    return text
