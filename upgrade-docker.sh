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
  --test         Run pytest + tsc --noEmit in the throwaway container; upgrades nothing
  --exec CMD...  Run CMD (everything after --exec) in the throwaway container,
                 from the repo root, with backend/.venv and frontend/node_modules
                 freshly installed from the pinned requirements and lockfile
  -h, --help     Show this help message

Examples:
  ./upgrade-docker.sh --check
  ./upgrade-docker.sh --major
  ./upgrade-docker.sh --major --force
  ./upgrade-docker.sh --test
  ./upgrade-docker.sh --exec backend/.venv/bin/python -m pytest backend/tests/test_trading.py -q
  ./upgrade-docker.sh --exec bash          # interactive shell

The container's backend/.venv and frontend/node_modules are anonymous volumes:
they shadow the host's copies (which are never touched) and are thrown away
when the container exits.
USAGE
}

if [[ $# -eq 0 ]]; then
  echo "Error: No parameters specified." >&2
  echo >&2
  usage >&2
  exit 1
fi

PASS_ARGS=()
MODE=upgrade
EXEC_CMD=()
while [[ $# -gt 0 ]]; do
  arg=$1
  shift
  case "$arg" in
    --test)
      MODE=test
      ;;
    --exec)
      MODE=exec
      EXEC_CMD=("$@")
      set --
      if [[ ${#EXEC_CMD[@]} -eq 0 ]]; then
        echo "Error: --exec needs a command" >&2
        exit 1
      fi
      ;;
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

if [[ $MODE != upgrade && ${#PASS_ARGS[@]} -gt 0 ]]; then
  echo "Error: --test/--exec cannot be combined with upgrade options" >&2
  exit 1
fi

REPO_DIR="$PWD"

# Match the toolchain to the production images, so the test gate runs on the
# same Python and Node majors the containers ship. Tags come from the Dockerfiles,
# so a --major bump of either is picked up on the next run. Node is taken from the
# Debian "-slim" variant: python:*-slim is glibc, and the alpine build is musl.
PY_IMAGE=$(awk 'toupper($1)=="FROM"{print $2; exit}' backend/Dockerfile)
NODE_MAJOR=$(awk 'toupper($1)=="FROM"{split($2,a,":"); split(a[2],b,"-"); print b[1]; exit}' frontend/Dockerfile)
if [[ ! "$PY_IMAGE" =~ ^python:[0-9.]+-slim$ || ! "$NODE_MAJOR" =~ ^[0-9]+$ ]]; then
  echo "Error: could not read base images from backend/Dockerfile and frontend/Dockerfile" >&2
  exit 1
fi
NODE_IMAGE="node:${NODE_MAJOR}-slim"
UPGRADER_IMAGE="papertick-upgrader:${PY_IMAGE#python:}-node${NODE_MAJOR}"

echo "Building $UPGRADER_IMAGE ($PY_IMAGE + $NODE_IMAGE)…"
docker build -q -t "$UPGRADER_IMAGE" - >/dev/null <<DOCKERFILE
FROM $NODE_IMAGE AS node
FROM $PY_IMAGE
COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=node /usr/local/lib/node_modules /usr/local/lib/node_modules
RUN ln -s ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
 && ln -s ../lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx \
 && apt-get update -qq \
 && apt-get install -y -qq --no-install-recommends curl ca-certificates libatomic1 >/dev/null \
 && rm -rf /var/lib/apt/lists/*
DOCKERFILE

TTY_ARGS=(-i)
[[ -t 0 && -t 1 ]] && TTY_ARGS=(-it)

if [[ $MODE != upgrade ]]; then
  # Same image, sources bind-mounted read-write from the repo, dependencies
  # installed exactly as pinned (requirements*.txt, npm ci from the lockfile).
  # No compose network: the test suite runs on SQLite + synthetic data and
  # needs no Postgres, Redis or market-data keys; only pip/npm reach out.
  # Docker here is rootless, so files the container writes stay owned by the
  # invoking user on the host.
  if [[ $MODE == test ]]; then
    EXEC_CMD=(bash -c 'set -e
      echo "=== pytest ($(python3 --version)) ==="
      (cd backend && .venv/bin/python -m pytest tests/ -q -p no:cacheprovider)
      echo "=== tsc --noEmit (node $(node --version)) ==="
      (cd frontend && npx tsc --noEmit)
      echo "=== all green ==="')
  fi
  exec docker run --rm "${TTY_ARGS[@]}" \
    -e PYTHONDONTWRITEBYTECODE=1 \
    -e NEXT_TELEMETRY_DISABLED=1 \
    -e NPM_CONFIG_UPDATE_NOTIFIER=false \
    -v "$REPO_DIR:$REPO_DIR" \
    -v "$REPO_DIR/backend/.venv" \
    -v "$REPO_DIR/frontend/node_modules" \
    -w "$REPO_DIR" \
    "$UPGRADER_IMAGE" bash -c '
      set -e
      echo "Installing backend requirements…" >&2
      python3 -m venv backend/.venv
      backend/.venv/bin/pip install -q --disable-pip-version-check \
        -r backend/requirements.txt -r backend/requirements-dev.txt
      echo "Installing frontend packages (npm ci)…" >&2
      (cd frontend && npm ci --no-audit --no-fund --loglevel=error >/dev/null)
      exec "$@"
    ' _ "${EXEC_CMD[@]}"
fi

docker run --rm "${TTY_ARGS[@]}" \
  --network papertick_default \
  -e HEALTHZ_URL=http://backend:8000/healthz \
  -v "$REPO_DIR:$REPO_DIR" \
  -v "$REPO_DIR/backend/.venv" \
  -v "$REPO_DIR/frontend/node_modules" \
  -v /var/run/docker.sock:/var/run/docker.sock \
  -v /usr/bin/docker:/usr/bin/docker:ro \
  -v /usr/libexec/docker/cli-plugins:/usr/libexec/docker/cli-plugins:ro \
  -w "$REPO_DIR" \
  "$UPGRADER_IMAGE" bash -c '
    python3 -m venv backend/.venv &&
    backend/.venv/bin/pip install -q -r backend/requirements.txt -r backend/requirements-dev.txt || exit
    rc=0
    ./upgrade.sh "$@" || rc=$?
    if [ "$rc" -ne 0 ]; then
      echo "=== ROLLBACK REASON ==="
      tail -n 50 /tmp/papertick-upgrade.log
    fi
    exit "$rc"
  ' _ ${PASS_ARGS[@]+"${PASS_ARGS[@]}"}
