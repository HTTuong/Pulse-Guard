"""Quality tools: read the results of a test run, classify failures, find flaky tests, show trends.

Reads what the test tools already write (pytest's JUnit XML, Robot's output.xml) and keeps its own
history as JSON lines. No test is run by the reading functions; only `rerun` starts pytest.
"""
