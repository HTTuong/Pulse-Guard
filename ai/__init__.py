"""AI help for testing, behind a human review gate (docs/ai-integration.md, ADR-007).

AI here only *proposes*: it never decides a pass or a fail, never changes an expected result and
never closes a defect. Nothing in the product (`src/`), in the quality tools (`qa/`) or in the test
verdict imports this package.
"""
