#!/usr/bin/env bash
# The one entry point for local work (make <target> wraps it). A remote cluster: scripts/deploy.sh.
# Mirrors, a CA bundle and other site settings come from .env (.env.example, docs/deployment.md).
#
#   dev                     run the API on this machine (live sources), http://localhost:${PORT:-8090}
#   test [offline|live|all] pytest (offline: fixtures only; live: fetches the real sources)
#   test --postgres         the offline tests, with the store tests also on a throwaway Postgres (Docker)
#   lint                    ruff
#   openapi                 regenerate api/openapi.yaml from the app (tests fail on drift)
#   fixtures                refresh tests/fixtures/ from the live sources (then review the diff)
#   lock                    re-lock src/runtime/requirements.lock (hashes, binary wheels)
#   ui-dev                  the API on this machine (live sources, :8000) + the UI with reload: http://localhost:5173
#   ui-test | ui-lint       the UI's Vitest | eslint, tsc, and its API types match api/openapi.yaml
#   ui-api | ui-build       regenerate the UI's API types | build the UI (ui/dist)
#   image                   build the image (Dockerfile): the API and the UI in one
#   start                   Kind: create the cluster if needed, build the image, deploy, port-forward the UI
#                           (which forwards the API's paths) to http://localhost:8090
#   stop | down             stop the port-forward | delete the Kind cluster
#   status | logs [api|ui|postgres] [-f]   pods and sources | a log
#   smoke [URL]             smoke-test a running instance (default http://localhost:8090)
set -euo pipefail
cd "$(dirname "$0")/.."
export PATH="$HOME/.local/bin:$PATH"
source scripts/tools.sh
source scripts/lib.sh
load_env
CLUSTER="${WEATHERTOP_KIND_CLUSTER:-weathertop}"
PF_PORT="${WEATHERTOP_PORT:-8090}"
# Behind a TLS-inspecting proxy, Python's certifi doesn't trust the proxy; the bundle in EGRESS_CA_BUNDLE does.
if [[ -n $EGRESS_CA_BUNDLE ]]; then export SSL_CERT_FILE="${SSL_CERT_FILE:-$EGRESS_CA_BUNDLE}"; fi

kind_ctx() { kubectl config use-context "kind-$CLUSTER" >/dev/null; }

pf_stop() {
  if [[ -f .run/pf.pid ]]; then kill "$(cat .run/pf.pid)" 2>/dev/null || true; rm -f .run/pf.pid; fi
}

pf_start() {
  pf_stop
  mkdir -p .run
  # Reconnects when the pod is replaced.
  nohup bash -c "while true; do kubectl --context kind-$CLUSTER -n $NS port-forward svc/weathertop-ui $PF_PORT:80; sleep 1; done" \
    > .run/pf.log 2>&1 &
  echo $! > .run/pf.pid
}

cmd=${1:-help}; shift || true
case $cmd in
  dev)
    PYTHONPATH=src exec uv run python -m weathertop serve --host 127.0.0.1 --port "${PORT:-8090}" ;;
  test)
    case ${1:-offline} in
      offline) shift || true; exec uv run pytest "$@" ;;
      --postgres)
        # A throwaway Postgres (the cluster's image) on a free local port; tests/test_store.py runs on it too.
        shift
        docker image inspect "$POSTGRES_IMAGE" >/dev/null 2>&1 || docker pull -q "$POSTGRES_IMAGE"
        name="weathertop-test-postgres-$$"
        docker run -d --rm --name "$name" -e POSTGRES_USER=weathertop -e POSTGRES_PASSWORD=weathertop -e POSTGRES_DB=weathertop \
          -p 127.0.0.1::5432 "$POSTGRES_IMAGE" >/dev/null
        trap 'docker rm -f "$name" >/dev/null 2>&1' EXIT
        for _ in $(seq 1 30); do docker exec "$name" pg_isready -U weathertop -d weathertop -h 127.0.0.1 >/dev/null 2>&1 && break; sleep 1; done
        port=$(docker port "$name" 5432/tcp | head -1 | sed 's/.*://')
        WEATHERTOP_TEST_DATABASE_URL="postgresql+psycopg://weathertop:weathertop@127.0.0.1:$port/weathertop" uv run pytest "$@" ;;
      live) shift; exec uv run pytest -m live "$@" ;;
      all) shift; exec uv run pytest -m "" "$@" ;;
      *) exec uv run pytest "$@" ;;
    esac ;;
  lint) exec uv run ruff check src tests scripts ;;
  openapi) PYTHONPATH=src uv run python -m weathertop openapi > api/openapi.yaml && echo "wrote api/openapi.yaml" ;;
  ui-dev)
    # The API with live sources on :8000, the UI with Vite on :5173 forwarding the API's paths to it (ui/vite.config.ts).
    PYTHONPATH=src uv run python -m weathertop serve --host 127.0.0.1 --port 8000 &
    api_pid=$!
    trap 'kill $api_pid 2>/dev/null' EXIT
    WEATHERTOP_UI_API_URL=http://127.0.0.1:8000 ui_npm run -s dev ;;
  ui-test) ui_npm run -s test ;;
  ui-api) ui_npm run -s api && echo "regenerated ui/src/api/schema.d.ts" ;;
  ui-lint)
    # The UI's API types must match api/openapi.yaml (regenerate: ui-api), then eslint and tsc.
    tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
    ui_npm exec -- openapi-typescript ../api/openapi.yaml -o "$tmp/schema.d.ts" --silent >/dev/null
    cmp -s "$tmp/schema.d.ts" ui/src/api/schema.d.ts || { echo "ERROR ui/src/api/schema.d.ts is stale; run: scripts/run.sh ui-api" >&2; exit 1; }
    ui_npm run -s lint && ui_npm run -s typecheck && echo "ui lint: ok" ;;
  ui-build) ui_npm run -s build ;;
  fixtures) uv run python scripts/fixtures.py ;;
  lock)
    uv pip compile src/runtime/requirements.in --generate-hashes --python-version 3.13 \
      --python-platform x86_64-manylinux_2_28 --only-binary :all: ${PIP_INDEX_URL:+--index-url "$PIP_INDEX_URL"} --no-header \
      -o src/runtime/requirements.lock ;;
  image) image_build "${IMAGE_REPO:-weathertop}" ;;
  start)
    use_pinned_kubectl
    if ! kind get clusters 2>/dev/null | grep -qx "$CLUSTER"; then
      docker image inspect "$KIND_NODE_IMAGE" >/dev/null 2>&1 || docker pull -q "$KIND_NODE_IMAGE"
      kind create cluster --name "$CLUSTER" --image "$KIND_NODE_IMAGE"
    fi
    kind_ctx
    node="$CLUSTER-control-plane"
    # The images, loaded into the node so that it never pulls: ours (built here) and Postgres.
    image_build weathertop
    for image in "$BUILT_IMAGE" "$POSTGRES_IMAGE"; do
      if ! docker exec "$node" crictl inspecti "$image" >/dev/null 2>&1; then
        docker image inspect "$image" >/dev/null 2>&1 || docker pull -q "$image"
        echo ">> load $image into the node"
        kind load docker-image --name "$CLUSTER" "$image" >/dev/null
      fi
    done
    if [[ -n $EGRESS_CA_BUNDLE ]]; then egress_ca "$EGRESS_CA_BUNDLE"; fi
    db_secret
    render .run/kind overlays/kind "$BUILT_IMAGE"
    apply_and_wait .run/kind/manifests.yaml
    pf_start
    for _ in $(seq 1 30); do curl -sf "localhost:$PF_PORT/readyz" >/dev/null && break; sleep 1; done
    smoke "http://localhost:$PF_PORT"
    echo "Ready: http://localhost:$PF_PORT (the UI; the API under /v1, its reference at /learn/reference)" ;;
  stop) pf_stop; echo "port-forward stopped" ;;
  down) pf_stop; kind delete cluster --name "$CLUSTER" ;;
  status)
    use_pinned_kubectl; kind_ctx
    kubectl -n "$NS" get pods -o wide
    curl -sf "localhost:$PF_PORT/v1/sources" | python3 -m json.tool || echo "(no port-forward on $PF_PORT: run start)" ;;
  logs)
    # logs [api|ui|postgres] [-f]
    use_pinned_kubectl; kind_ctx
    case ${1:-api} in
      ui) shift; kubectl -n "$NS" logs deploy/weathertop-ui "$@" ;;
      postgres) shift; kubectl -n "$NS" logs statefulset/weathertop-postgres "$@" ;;
      api) [[ ${1:-} == api ]] && shift; kubectl -n "$NS" logs deploy/weathertop-api "$@" ;;
      *) kubectl -n "$NS" logs deploy/weathertop-api "$@" ;;
    esac ;;
  smoke) smoke "${1:-http://localhost:$PF_PORT}" ;;
  help|*) sed -n '2,20p' "$0" | sed 's/^# \{0,1\}//' ;;
esac
