"""What kind of failure is it? Five classes, by rules that can be read and tested (08/02).

PRODUCT_DEFECT     the system did something other than its requirement says
AUTOMATION_DEFECT  the test, a keyword, a fixture or the tooling is wrong
INFRASTRUCTURE     the place the test ran in failed: no database, a port, a download, the browser
TIMING             a wait ran out, or two things came in an order the test did not expect
TEST_DATA          the data the test used was taken, missing or left over from another test

A rule reads the failure type and message. The first rule that matches decides, so the order is
the priority: the cause that hides the others comes first (a broken fixture before an assertion).
A failure that no rule recognises is UNCLASSIFIED, on purpose: a guess would be read as a fact.
A rule is a guess from words. It is a place to start looking, not a verdict, and the rerun of
`qa.flaky` adds the one piece of evidence words cannot: that the test passes on a second try.
"""

import re
from dataclasses import dataclass

from qa.results import FAILED, Result

PRODUCT_DEFECT = "PRODUCT_DEFECT"
AUTOMATION_DEFECT = "AUTOMATION_DEFECT"
INFRASTRUCTURE = "INFRASTRUCTURE"
TIMING = "TIMING"
TEST_DATA = "TEST_DATA"
UNCLASSIFIED = "UNCLASSIFIED"
CATEGORIES = (PRODUCT_DEFECT, AUTOMATION_DEFECT, INFRASTRUCTURE, TIMING, TEST_DATA)


@dataclass(frozen=True)
class Rule:
    name: str
    category: str
    pattern: re.Pattern[str]
    why: str


def rule(name: str, category: str, pattern: str, why: str) -> Rule:
    return Rule(name, category, re.compile(pattern, re.IGNORECASE | re.DOTALL), why)


RULES: tuple[Rule, ...] = (
    # The test itself is broken: it never got as far as asking the system.
    rule("import", AUTOMATION_DEFECT, r"ModuleNotFoundError|ImportError", "a module is missing"),
    rule(
        "code-error",
        AUTOMATION_DEFECT,
        r"\b(TypeError|AttributeError|NameError|SyntaxError|KeyError|IndexError)\b",
        "an error in the code of the test or its helper",
    ),  # noqa: E501
    rule(
        "fixture",
        AUTOMATION_DEFECT,
        r"fixture '[^']+' not found|ScopeMismatch",
        "a fixture is missing or misused",
    ),  # noqa: E501
    rule(
        "robot-keyword",
        AUTOMATION_DEFECT,
        r"No keyword with name|Variable '[^']+' not found|Resource file .* does not exist",
        "a Robot keyword or variable is missing",
    ),  # noqa: E501
    rule(
        "strict-locator",
        AUTOMATION_DEFECT,
        r"strict mode violation|resolved to \d+ elements",
        "a locator matches more than one element",
    ),  # noqa: E501
    # The place failed.
    rule(
        "connection",
        INFRASTRUCTURE,
        r"Connection(Refused|Reset|Error)|connection refused|could not connect|Connection reset|Name or service not known|Network is unreachable|OperationalError",
        "a connection could not be made",
    ),  # noqa: E501
    rule(
        "download",
        INFRASTRUCTURE,
        r"Temporary failure in name resolution|HTTP Error 5\d\d|rate limit|Could not resolve host|toomanyrequests",
        "something to download was not reachable",
    ),  # noqa: E501
    rule(
        "resources",
        INFRASTRUCTURE,
        r"No space left on device|MemoryError|Too many open files|Cannot allocate memory",
        "the machine ran out of something",
    ),  # noqa: E501
    rule(
        "browser",
        INFRASTRUCTURE,
        r"Executable doesn't exist|browser has been closed|Target (page, context or browser )?closed|Browser closed",
        "the browser did not start or died",
    ),  # noqa: E501
    rule(
        "process",
        INFRASTRUCTURE,
        r"did not start|exited with code|Execution terminated by signal|stopped due to a fatal error|Address already in use|port \d+ .* in use|not listening",
        "a process of the system did not start",
    ),  # noqa: E501
    # The data.
    rule(
        "unique",
        TEST_DATA,
        r"UniqueViolation|IntegrityError|MRN_TAKEN|SERIAL_TAKEN|EMAIL_TAKEN|already exists|BED_OCCUPIED|PATIENT_HAS_OPEN_SESSION",
        "the data the test used was already taken",
    ),  # noqa: E501
    rule(
        "seq",
        TEST_DATA,
        r"SEQ_CONFLICT|seq .*(conflict|already)",
        "a sequence number of an earlier run was reused",
    ),  # noqa: E501
    # Time.
    rule(
        "timeout",
        TIMING,
        r"TimeoutError|Timeout \d+ms exceeded|timed out|did not (become|reach|appear|arrive)|not .* within",
        "a wait ran out",
    ),  # noqa: E501
    # What is left of an assertion is the system's answer against the requirement.
    rule(
        "server-error",
        PRODUCT_DEFECT,
        r"\b(500|502|INTERNAL)\b.*(Internal|Error)|status_code == 500|assert 500",
        "the system answered with its own error",
    ),  # noqa: E501
    rule(
        "assertion",
        PRODUCT_DEFECT,
        r"AssertionError|assert |expected|!=|should (be|have|not)",
        "the system's answer is not the expected one",
    ),  # noqa: E501
)


@dataclass(frozen=True)
class Classification:
    category: str
    rule: str
    why: str


def classify(result: Result) -> Classification | None:
    """None for a test that did not fail."""
    if result.status != FAILED:
        return None
    text = f"{result.kind}\n{result.message}"
    for r in RULES:
        if r.pattern.search(text):
            return Classification(r.category, r.name, r.why)
    return Classification(UNCLASSIFIED, "none", "no rule matches this message: read it")
