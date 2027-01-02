#!/bin/bash
# Runs mypy (make type-check) and unit tests when Claude finishes a turn --
# mypy here rather than on each edit, so half-finished multi-file changes
# don't trip it mid-turn. On failure, blocks the stop once
# so Claude can fix it; on the retry (stop_hook_active=true) the stop is always
# allowed and the failure is only reported to the user, so this can't loop.
# Skips the run when nothing outside the listed documentation changed since the
# last green run. When it can't tell what changed, it runs the checks.
input=$(cat)
stop_hook_active=$(echo "$input" | jq -r '.stop_hook_active // false')
if ! cd "${CLAUDE_PROJECT_DIR:-.}"; then   # Makefile lives at repo root
  jq -n '{systemMessage: "Type checks and unit tests did not run: the project folder is missing."}'
  exit 0
fi

# The only files whose changes don't need a run: exact paths of documentation no
# check here reads. Not a pattern and not "*.md": the agents' prompts are Markdown
# too. A file that isn't listed, a new document included, runs the checks.
docs=(
  README.md
  CHANGELOG.md
  AGENTS.md
  docs/README.md
  docs/RELEASING.md
  docs/architecture/README.md
  docs/architecture/overview.md
  docs/guides/README.md
  docs/guides/commit-signing.md
  docs/guides/development.md
  docs/llm/ONBOARDING_PROVIDER.md
  docs/runbooks/README.md
  docs/runbooks/monitoring.md
  docs/runbooks/release-process.md
  packages/README.md
  packages/authz/README.md
  packages/crypto/README.md
  packages/rag/README.md
  services/README.md
  services/juris-api/docs/README.md
  services/juris-api/docs/api.md
  services/juris-api/docs/configuration.md
  services/juris-api/docs/setup/README.md
  services/juris-api/docs/setup/groq.md
  services/juris-api/docs/setup/langsmith.md
  services/juris-api/docs/testing.md
  services/juris-api/docs/user-memory.md
  services/juris-api/src/agentic/README.md
  services/juris-api/src/agentic/orchestration/README.md
  services/mcp-gateway/README.md
  .claude/README.md
)
not_docs=()
for doc in "${docs[@]}"; do
  # Only a plain file: a folder or link under this name could hold anything.
  if [[ ! -L "$doc" && ( -f "$doc" || ! -e "$doc" ) ]]; then
    not_docs+=(":(top,exclude,literal)$doc")
  fi
done

# Fingerprint = HEAD + tracked changes + untracked (non-ignored) file contents,
# without the documentation above. Prints nothing if any step fails.
# State lives under .git/ so it never shows up in git status.
state_file=$(git rev-parse --git-path claude-last-green 2>/dev/null)
log_file=$(git rev-parse --git-path claude-stop-hook.log 2>/dev/null)
fingerprint() (
  set -o pipefail
  parts=$(
    git rev-parse --verify HEAD &&
      git diff HEAD --binary -- ':(top)' "${not_docs[@]}" | sha256sum &&
      git ls-files -z --others --exclude-standard -- ':(top)' "${not_docs[@]}" | xargs -0 -r sha256sum
  ) 2>/dev/null || return 1
  sha256sum <<< "$parts" | cut -d' ' -f1
)
log() { [[ -n "$log_file" ]] && echo "$(date '+%F %T') $*" >> "$log_file"; }

before=$(fingerprint)
if [[ -n "$before" && -n "$state_file" && -f "$state_file" && "$(cat "$state_file")" == "$before" ]]; then
  log "skipped: nothing but listed documentation changed since the last green run"
  exit 0
fi

# Both always run, so one retry can fix type errors and test failures together
mypy_output=$(make type-check 2>&1); mypy_rc=$?
test_output=$(make test-unit 2>&1); test_rc=$?
if [[ $mypy_rc -eq 0 && $test_rc -eq 0 ]]; then
  # Green only for the files that were tested: if they changed during the run, or
  # can't be read, the next stop runs the checks again.
  if [[ -n "$state_file" ]]; then
    if [[ -n "$before" && "$(fingerprint)" == "$before" ]]; then
      echo "$before" > "$state_file"
    else
      rm -f "$state_file"
    fi
  fi
  log "ran: passed"
  exit 0
fi

log "ran: failed (mypy_rc=$mypy_rc test_rc=$test_rc stop_hook_active=$stop_hook_active)"
summary=""
failed=()
if [[ $mypy_rc -ne 0 ]]; then
  failed+=("mypy (make type-check)")
  # Keep only mypy's own lines, not make's banner
  mypy_summary=$(echo "$mypy_output" | grep -E '^src/.*: error:|^Found [0-9]+ errors?' | tail -20)
  summary+="mypy:
${mypy_summary:-$(echo "$mypy_output" | tail -20)}
"
fi
if [[ $test_rc -ne 0 ]]; then
  failed+=("unit tests (make test-unit)")
  test_summary=$(echo "$test_output" | grep -E '^(FAILED|ERROR) |[0-9]+ (failed|passed|errors?)' | tail -20)
  summary+="unit tests:
${test_summary:-$(echo "$test_output" | tail -20)}"
fi
what=$(IFS=,; echo "${failed[*]}" | sed 's/,/ and /')
if [[ "$stop_hook_active" == "true" ]]; then
  jq -n --arg msg "Still failing after retry: $what
$summary" '{systemMessage: $msg}'
else
  jq -n --arg reason "Failed: $what. Fix them if you can; you get one retry before stopping is allowed:
$summary" '{decision: "block", reason: $reason}'
fi

exit 0
