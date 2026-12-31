# Save tokens and time

**Output**
- Send long output (suites, builds, installs) to a log file and show only the
  result: `make test-unit > <log> 2>&1; grep -E "^(FAILED|ERROR)| passed" <log>`.
  On a failure read that test's part of the log, not all of it.
- Search first, then read the lines you need. Don't read a file again that you
  just edited, or that hasn't changed.
- Run make with `TERM=dumb`: no colour codes.

**Runs**
- While working, run only what the change touches (`TARGET=...`). Full suites
  once, at the end of the phase, one at a time; `make test-timing` last, on an
  idle machine. Never two database suites at once: each migrates the test database.
- Don't repeat a check that passed on the same code.
- Put calls that don't depend on each other in one message.
- Start anything over 10 minutes with `run_in_background`, and don't poll it: the
  session is told when it ends. Use the wait for work outside the repo.

**Working**
- One phase per session. Suggest `/clear` once its PR is merged.
- Collect questions and ask them together, with a recommendation. Decide small
  things yourself and say so.
- Status messages: what is done, what is left, what is blocked. No recap of what
  was said before.
