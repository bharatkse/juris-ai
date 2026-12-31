# Save tokens and time

**Output**
- Send long output (suites, builds, installs) to a log file and show only the
  result, keeping make's exit code:
  `make test-unit > <log> 2>&1; rc=$?; grep -E "^(FAILED|ERROR)| passed" <log>; (exit $rc)`.
  On a failure read that test's part of the log, not all of it.
- Search first, then read the lines you need. Don't read a file again that you
  just edited, or that hasn't changed.
- Run make with `TERM=dumb`: no colour codes.

**Runs**
- While working, run only what the change touches (`TARGET=...`). Full suites
  once, at the end of the phase, in three lanes side by side. Within a lane, one
  after another:
  - **Database**: smoke, e2e, RAG-off. Each migrates the same test database.
  - **Web**: `web-ci`, web e2e (`--workers=1`), layout. They share the build
    folder and `next-env.d.ts`.
  - **The rest**: backend unit, packages, gateway, repo root.
- `make test-timing` runs last and alone, on an idle machine. Image builds may run
  beside the lanes, never beside timing.
- A test that fails while lanes overlap is run again alone before it counts as a
  failure or as flaky. Report both runs.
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
