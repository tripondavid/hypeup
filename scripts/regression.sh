#!/usr/bin/env bash
# Single-command HYPEUP regression suite across contracts, ai-worker, api, web, and markdown attribution.
#
# Usage:
#   ./scripts/regression.sh           # Full local regression ($0, MOCK_AI=true)
#   ./scripts/regression.sh --quick   # Fast pre-commit path (skips next build)
#   ./scripts/regression.sh --live    # Also runs gated real Gemini/Deepgram canary (RUN_LIVE_AI=1)
set -euo pipefail

cd "$(git rev-parse --show-toplevel)"

QUICK=false
LIVE=false
for arg in "$@"; do
  case "$arg" in
    --quick) QUICK=true ;;
    --live)  LIVE=true ;;
    -h|--help)
      sed -n '2,8p' "$0" | sed 's/^# \{0,1\}//'
      exit 0 ;;
    *)
      echo "Unknown option: $arg" >&2
      echo "Usage: $0 [--quick] [--live]" >&2
      exit 2 ;;
  esac
done

export NO_PROXY="${NO_PROXY:-localhost,127.0.0.1}"
export no_proxy="${no_proxy:-localhost,127.0.0.1}"
if [ -n "${NO_PROXY}" ] && [[ ",${NO_PROXY}," != *",localhost,"* ]]; then
  export NO_PROXY="${NO_PROXY},localhost,127.0.0.1"
  export no_proxy="${NO_PROXY}"
fi

# Colors when attached to a TTY
if [ -t 1 ]; then
  C_BOLD=$'\033[1m'
  C_GREEN=$'\033[32m'
  C_RED=$'\033[31m'
  C_YELLOW=$'\033[33m'
  C_CYAN=$'\033[36m'
  C_RESET=$'\033[0m'
else
  C_BOLD="" C_GREEN="" C_RED="" C_YELLOW="" C_CYAN="" C_RESET=""
fi

# Ensure demo fixture media exists locally
if [ ! -f uploads/demo/festival-fixture.mp4 ] && [ -f docs/pillar-1/stage-rehearsal.zip ]; then
  mkdir -p uploads/demo
  unzip -q -o -j docs/pillar-1/stage-rehearsal.zip -d uploads/demo
fi

WORKER_PY="services/ai-worker/.venv/bin/python"
[ -x "$WORKER_PY" ] || WORKER_PY="python3"

API_PY="apps/api/.venv/bin/python"
[ -x "$API_PY" ] || API_PY="python3"

STAGE_NAMES=()
STAGE_STATUS=()
STAGE_SECS=()
TOTAL_START=$(date +%s)

print_summary() {
  local exit_code=$?
  local total_secs=$(( $(date +%s) - TOTAL_START ))
  printf "\n%s==========================================================%s\n" "$C_BOLD" "$C_RESET"
  printf "%sHYPEUP REGRESSION SUMMARY (%ss total)%s\n" "$C_BOLD" "$total_secs" "$C_RESET"
  printf "%s----------------------------------------------------------%s\n" "$C_BOLD" "$C_RESET"
  local i
  for i in "${!STAGE_NAMES[@]}"; do
    local name="${STAGE_NAMES[$i]}"
    local st="${STAGE_STATUS[$i]}"
    local sec="${STAGE_SECS[$i]}"
    local color="$C_GREEN"
    [ "$st" = "FAIL" ] && color="$C_RED"
    [ "$st" = "SKIP" ] && color="$C_YELLOW"
    printf "  %-34s %s%-6s%s (%ss)\n" "$name" "$color" "$st" "$C_RESET" "$sec"
  done
  printf "%s==========================================================%s\n" "$C_BOLD" "$C_RESET"
  if [ "$exit_code" -eq 0 ]; then
    printf "%sALL REQUESTED REGRESSION CHECKS PASSED%s\n" "$C_GREEN$C_BOLD" "$C_RESET"
  else
    printf "%sREGRESSION FAILED (exit %s)%s\n" "$C_RED$C_BOLD" "$exit_code" "$C_RESET"
  fi
}
trap print_summary EXIT

run_stage() {
  local name="$1"
  shift
  local t0
  t0=$(date +%s)
  printf "\n%s==> [%s]%s\n" "$C_CYAN$C_BOLD" "$name" "$C_RESET"
  if "$@"; then
    STAGE_NAMES+=("$name")
    STAGE_STATUS+=("PASS")
    STAGE_SECS+=("$(( $(date +%s) - t0 ))")
  else
    STAGE_NAMES+=("$name")
    STAGE_STATUS+=("FAIL")
    STAGE_SECS+=("$(( $(date +%s) - t0 ))")
    return 1
  fi
}

run_stage "1. ai-worker pytest (MOCK_AI=true)" \
  env MOCK_AI=true PYTHONPATH=".:services/ai-worker" "$WORKER_PY" -m pytest services/ai-worker/tests/ -q

run_stage "2. api pytest" \
  env PYTHONPATH=".:apps/api" "$API_PY" -m pytest apps/api/tests/ -q

run_stage "3. Cross-service HTTP E2E" \
  env MOCK_AI=true WORKER_MODE=worker PYTHONPATH=".:services/ai-worker:apps/api" \
  "$WORKER_PY" -m pytest tests/regression/test_e2e_regression.py -v

run_stage "4. web typecheck & unit tests" \
  bash -c "cd apps/web && npm run check && npm test"

if [ "$QUICK" = false ]; then
  run_stage "5. web production build" \
    bash -c "cd apps/web && npm run build"
else
  STAGE_NAMES+=("5. web production build (--quick)")
  STAGE_STATUS+=("SKIP")
  STAGE_SECS+=(0)
fi

if [ "$LIVE" = true ]; then
  run_stage "6. Live AI canary (RUN_LIVE_AI=1)" \
    env RUN_LIVE_AI=1 MOCK_AI=false PYTHONPATH=".:services/ai-worker" \
    "$WORKER_PY" -m pytest tests/regression/test_live_ai_canary.py -v -s
fi

run_stage "7. Markdown attribution check" \
  bash scripts/check-md-attribution.sh --all
