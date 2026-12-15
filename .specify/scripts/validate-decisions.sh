#!/usr/bin/env bash
set -euo pipefail

fail() {
  echo "Decision gate blocked: $*" >&2
  exit 1
}

ROOT="$(pwd)"
FEATURE_DIR=""
if [[ $# -ge 1 ]]; then
  FEATURE_DIR="$1"
elif [[ -f "$ROOT/.specify/feature.json" ]]; then
  FEATURE_DIR="$(sed -n 's/^[[:space:]]*"feature_directory"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' "$ROOT/.specify/feature.json" | head -n 1)"
fi

[[ -n "$FEATURE_DIR" ]] || fail "pass a feature directory or provide .specify/feature.json"
if [[ "$FEATURE_DIR" != /* ]]; then
  FEATURE_DIR="$ROOT/$FEATURE_DIR"
fi

DECISIONS="$FEATURE_DIR/decisions.md"
[[ -f "$DECISIONS" ]] || fail "$DECISIONS does not exist"
grep -q '^\*\*Status\*\*: Approved$' "$DECISIONS" || fail "overall status is not Approved"
grep -Eq '^\*\*Approved\*\*: [0-9]{4}-[0-9]{2}-[0-9]{2}$' "$DECISIONS" || fail "dated approval is missing"
grep -q '^\*\*Stakeholder approval\*\*: Approved$' "$DECISIONS" || fail "stakeholder approval is not Approved"

if grep -Eq '^\*\*Status\*\*: Pending$|^\*\*Stakeholder decision\*\*: Pending$|^\*\*Stakeholder approval\*\*: Pending$|NEEDS CLARIFICATION|\[[A-Z][A-Z _-]+\]' "$DECISIONS"; then
  fail "pending decisions or unresolved placeholders remain"
fi
if grep -Eq '^\| D[0-9]+ \|[^|]+\| Pending \|' "$DECISIONS"; then
  fail "a decision-summary row is still Pending"
fi

printf '{"status":"approved","feature_directory":"%s","decisions":"%s"}\n' "$FEATURE_DIR" "$DECISIONS"

