A real failing run, kept as input for the tests of the failure analysis (lesson 13/02).

The run: FI-07 on 2026-12-24, with a defect put into the monitor on purpose for that one run
(`mark_forwarded` called when a forward failed, so buffered readings were dropped). The defect is
not in the code. `output.xml` is cut to the failed test; `backend.out` and `toxiproxy.out` are cut
to their first lines. Synthetic data only.

`answer.json` was written by hand to test the command. It is not the output of a model call, and
its author knew the defect, so it says nothing about how good a model is at this.
