#!/usr/bin/env bash
set -euo pipefail

usage() {
  cat <<'USAGE'
Usage: ./upgrade-docker.sh <option> [additional options]

Options:
  --check        Dry-run: show available upgrades without modifying anything
  --run          Apply standard minor/patch upgrades (runs upgrade.sh with no flags)
  --major        Apply major version upgrades (including backend pip pins)
  --force        Use with --major to lift the TypeScript version hold
  --skip-tests   Skip the pytest/tsc/build/healthz test gate (not recommended)
  -h, --help     Show this help message

Examples:
  ./upgrade-docker.sh --check
  ./upgrade-docker.sh --major
  ./upgrade-docker.sh --major --force
USAGE
}

if [[ $# -eq 0 ]]; then
  echo "Error: No parameters specified." >&2
  echo >&2
  usage >&2
  exit 1
fi

PASS_ARGS=()
for arg in "$@"; do
  case "$arg" in
    -h|--help)
      usage
      exit 0
      ;;
    --run)
      # Triggers default upgrade.sh behavior (no flags passed through)
      ;;
    --check|--major|--force|--skip-tests)
      PASS_ARGS+=("$arg")
      ;;
    *)
      echo "Error: Unknown parameter '$arg'" >&2
      echo >&2
      usage >&2
      exit 1
      ;;
  esac
done

REPO_DIR="$PWD"

docker run --rm -it \
  --network papertick_default \
  -e HEALTHZ_URL=http://backend:8000/healthz \
  -v "$REPO_DIR:$REPO_DIR" \
  -v "$REPO_DIR/backend/.venv" \
  -v "$REPO_DIR/frontend/node_modules" \
  -v /var/run/docker.sock:/var/run/docker.sock \
  -v /usr/bin/docker:/usr/bin/docker:ro \
  -v /usr/libexec/docker/cli-plugins:/usr/libexec/docker/cli-plugins:ro \
  -w "$REPO_DIR" \
  node:26-slim bash -c '
    apt-get update -qq && apt-get install -y -qq python3 python3-pip python3-venv curl && \
    python3 -m venv backend/.venv && \
    backend/.venv/bin/pip install -q -r backend/requirements.txt -r backend/requirements-dev.txt && \
    ./upgrade.sh "$@" || (echo "=== ROLLBACK REASON ===" && tail -n 50 /tmp/papertick-upgrade.log)
  ' _ ${PASS_ARGS[@]+"${PASS_ARGS[@]}"}
