#!/usr/bin/env bash
#
# The whole project in five acts. Exits non-zero if any claim fails to hold,
# so this doubles as an end-to-end integration test.
#
#   ./demo.sh          run it
#   ./demo.sh --pause  wait for a keypress between acts (for live demos)

set -euo pipefail
cd "$(dirname "$0")"

RUNS=${RUNS:-.demo-runs}
AGENTRR=${AGENTRR:-.venv/bin/agentrr}
[ -x "$AGENTRR" ] || AGENTRR="python3 -m agentrr.cli"
GOAL="Customer 4471 requests a refund for order A-119"

rm -rf "$RUNS"

bold()  { printf '\033[1m%s\033[0m\n' "$1"; }
rule()  { printf '\033[2m%s\033[0m\n' "────────────────────────────────────────────────────────────────"; }
act()   { echo; rule; bold "$1"; printf '\033[2m%s\033[0m\n' "$2"; rule; }
pause() { [ "${1:-}" = "--pause" ] && read -rsp $'\n(enter to continue)\n' || true; }

fail()  { printf '\033[31m✗ DEMO FAILED: %s\033[0m\n' "$1" >&2; exit 1; }

# ---------------------------------------------------------------- act 1
act "ACT 1 — Record" \
    "Run the refund agent for real. Every model call and tool call is journaled."
$AGENTRR --runs "$RUNS" run --goal "$GOAL"
grep -q REFUNDED "$RUNS/r_0001/meta.json" || fail "act 1 should have refunded"
pause "${1:-}"

# ---------------------------------------------------------------- act 2
act "ACT 2 — Replay" \
    "Re-execute it from the journal. No model, no tools, no money moves."
$AGENTRR --runs "$RUNS" replay r_0001 || fail "replay did not verify"
pause "${1:-}"

# ---------------------------------------------------------------- act 3
act "ACT 3 — Intervene" \
    "Rewrite ONE recorded fact — the order is 45 days old, not 12 — and let the agent re-decide."
$AGENTRR --runs "$RUNS" fork r_0001 --at 1 --set days_since=45
grep -q ESCALATED "$RUNS/r_0002/meta.json" || fail "the fork should have escalated"
pause "${1:-}"

# ---------------------------------------------------------------- act 4
act "ACT 4 — Attribute" \
    "Compare the two runs and point at the event that caused the change."
DIFF_OUT=$($AGENTRR --runs "$RUNS" diff r_0001 r_0002)
echo "$DIFF_OUT"
echo "$DIFF_OUT" | grep -q "REFUNDED → ESCALATED"     || fail "outcome should have flipped"
echo "$DIFF_OUT" | grep -q "causally decisive"        || fail "diff should attribute the cause"
echo "$DIFF_OUT" | grep -q "issue_refund → escalate_to_human" || fail "side effect should differ"
pause "${1:-}"

# ---------------------------------------------------------------- act 5
act "ACT 5 — Refuse to lie" \
    "Change the agent behind a recorded run. Replay must detect it, not fake it."
python3 - "$RUNS" <<'PY'
import json, pathlib, sys
j = pathlib.Path(sys.argv[1]) / "r_0001" / "journal.jsonl"
lines = j.read_text().splitlines()
first = json.loads(lines[0])
first["response"]["action"] = {"tool": "escalate_to_human",
                               "args": {"order_id": "A-119", "reason": "drifted"}}
lines[0] = json.dumps(first)
j.write_text("\n".join(lines) + "\n")
print("  (rewrote the recorded plan at seq 0, as a code change would)")
PY
if $AGENTRR --runs "$RUNS" replay r_0001; then
    fail "a drifted journal must not replay cleanly"
fi

echo
rule
bold "All five claims held."
printf '\033[2m%s\033[0m\n' "runs are in $RUNS — try: $AGENTRR --runs $RUNS ls"
echo
