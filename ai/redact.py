"""Take secrets and addresses out of a text before it can leave this machine.

All data in this project is synthetic, so this is not patient-data anonymisation. It keeps
credentials (tokens, passwords, database addresses, API keys) and e-mail addresses out of prompts.
It works on patterns: a secret with an unusual shape can pass, so it is a second line of defence
behind "do not log secrets" (docs/security-testing.md).

Every repeat has a limit or a fixed start: without them a long run of letters in a log made the
search quadratic (65 000 characters took over two minutes).
"""

import re

RULES: tuple[tuple[str, re.Pattern[str], str], ...] = (
    ("jwt", re.compile(r"\beyJ[\w-]{5,}\.[\w-]{5,}\.[\w-]{5,}"), "[JWT]"),
    ("bearer", re.compile(r"(?i)\b(bearer)\s+[\w.~+/=-]{8,}"), r"\1 [TOKEN]"),
    (
        "url-password",
        re.compile(r"(?<!\w)(\w{1,30}(?:\+\w{1,30})?://[^\s:/@]{1,100}):[^\s/@]{1,200}@"),
        r"\1:[PASSWORD]@",
    ),
    ("api-key", re.compile(r"\bsk-[A-Za-z0-9_-]{16,}"), "[API-KEY]"),
    (
        "secret-field",
        re.compile(
            r"""(?ix)
            (?<![\w-])
            (["']?[\w-]{0,60}?(?:password|passwd|secret|token|api[_-]?key|credential)[\w-]{0,60}["']?
             \s*[:=]\s*)
            (?!\[)("[^"]*"|'[^']*'|[^\s,;}]+)"""
        ),
        r"\1[SECRET]",
    ),
    (
        "email",
        re.compile(r"(?<![\w.+-])[\w.+-]{1,64}@[\w-]{1,63}(?:\.[\w-]{1,63}){1,8}\b"),
        "[EMAIL]",
    ),
)


def redact(text: str) -> str:
    for _, pattern, replacement in RULES:
        text = pattern.sub(replacement, text)
    return text
