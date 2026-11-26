#!/usr/bin/env bash
# Deploy to a real cluster, described by a site directory (sites/example is the template; docs/deployment.md):
#
#   scripts/deploy.sh <site-dir> <command>
#
#   check                 read-only: the cluster answers, the namespace, who claims the site's host
#   image                 build the image, push it to IMAGE_REPO, and remember its digest for this site
#   render                write .run/<site>/manifests.yaml: exactly what `apply` sends (review it)
#   apply [--yes]         WRITE: create or update the weathertop namespace and its workloads
#   status                pods, and /v1/sources when DEPLOY_URL is set
#   logs [api|ui|postgres] [-f]
#   smoke                 smoke-test DEPLOY_URL
#   down [--yes]          WRITE: delete the weathertop namespace (its database volume too)
#
# A site directory holds:
#   kustomization.yaml    an overlay on k8s/: the Ingress, storage classes, settings, branding
#   site.env              this script's settings, read after .env:
#     DEPLOY_KUBECONFIG   (required) the cluster's kubeconfig; DEPLOY_CONTEXT: a context in it (default: its current one)
#     DEPLOY_API_SERVER   if set, the script stops unless the context points at this server
#     DEPLOY_URL          where the site serves, for status and smoke (https://weathertop.example.com)
#     DEPLOY_CA_BUNDLE    a CA bundle curl trusts for DEPLOY_URL
#     IMAGE               a published image to run (name:tag or name@sha256:...), or
#     IMAGE_REPO          where `image` pushes this working tree's build (registry.example.com/team/weathertop)
#     and anything scripts/lib.sh reads: mirrors, EGRESS_CA_BUNDLE, ALLOWED_IMAGE_REGISTRIES, POSTGRES_IMAGE
#
# Every kubectl call names DEPLOY_KUBECONFIG and the context explicitly; the script never changes a kubeconfig's
# current context. WRITE commands ask you to type the site's name (or pass --yes).
set -euo pipefail
site_arg=${1:-}; cmd=${2:-help}
if [[ -z $site_arg || $site_arg == help || $site_arg == -h || $site_arg == --help ]]; then
  sed -n '2,27p' "$0" | sed 's/^# \{0,1\}//'; exit 0
fi
shift; shift || true
SITE_DIR=$(realpath "$site_arg")
cd "$(dirname "$0")/.."
export PATH="$HOME/.local/bin:$PATH"
source scripts/tools.sh
source scripts/lib.sh
load_env
die() { echo "ERROR $*" >&2; exit 1; }
[[ -f $SITE_DIR/kustomization.yaml ]] || die "$SITE_DIR has no kustomization.yaml (copy sites/example)"
[[ -f $SITE_DIR/site.env ]] || die "$SITE_DIR has no site.env (copy sites/example/site.env.example)"
set -a; source "$SITE_DIR/site.env"; set +a
SITE=$(basename "$SITE_DIR")
RUN_DIR=.run/$SITE
CURL_CA=(); [[ -z ${DEPLOY_CA_BUNDLE:-} ]] || CURL_CA=(--cacert "$DEPLOY_CA_BUNDLE")

use_pinned_kubectl
cluster() {
  [[ -n ${DEPLOY_KUBECONFIG:-} ]] || die "set DEPLOY_KUBECONFIG in $SITE_DIR/site.env"
  [[ -f $DEPLOY_KUBECONFIG ]] || die "DEPLOY_KUBECONFIG $DEPLOY_KUBECONFIG not found"
  CTX="${DEPLOY_CONTEXT:-$(command kubectl --kubeconfig "$DEPLOY_KUBECONFIG" config view -o jsonpath='{.current-context}')}"
  local server
  server=$(command kubectl --kubeconfig "$DEPLOY_KUBECONFIG" config view --minify --context "$CTX" -o jsonpath='{.clusters[0].cluster.server}')
  if [[ -n ${DEPLOY_API_SERVER:-} && $server != "$DEPLOY_API_SERVER" ]]; then
    die "context '$CTX' points at '$server', not DEPLOY_API_SERVER ($DEPLOY_API_SERVER); refusing"
  fi
  SERVER=$server
  # lib.sh calls `kubectl`: route it to this cluster, explicitly.
  kubectl() { command kubectl --kubeconfig "$DEPLOY_KUBECONFIG" --context "$CTX" "$@"; }
}

confirm() {
  [[ ${1:-} == --yes ]] && return 0
  echo "$SITE ($SERVER): $2"
  read -r -p "Type '$SITE' to go ahead: " answer
  [[ $answer == "$SITE" ]] || die "not confirmed"
}

# The image this site runs: IMAGE (published), else the one `image` last pushed.
site_image() {
  if [[ -n ${IMAGE:-} ]]; then echo "$IMAGE"
  elif [[ -f $RUN_DIR/image.ref ]]; then cat "$RUN_DIR/image.ref"
  else die "no image: set IMAGE in site.env, or set IMAGE_REPO and run: scripts/deploy.sh $site_arg image"
  fi
}

site_render() {
  render "$RUN_DIR" "$SITE_DIR" "$(site_image)"
}

need_url() { [[ -n ${DEPLOY_URL:-} ]] || die "set DEPLOY_URL in $SITE_DIR/site.env"; }

case $cmd in
  check)
    cluster
    echo ">> $SITE: context $CTX, $SERVER"
    kubectl version 2>/dev/null | sed 's/^/   /' || die "cluster not reachable at $SERVER"
    echo ">> namespace $NS"; kubectl get ns "$NS" 2>/dev/null | sed 's/^/   /' || echo "   (not created yet)"
    if [[ -n ${DEPLOY_URL:-} ]]; then
      host=${DEPLOY_URL#*://}; host=${host%%/*}
      echo ">> Ingress claims on $host"
      kubectl get ingress -A -o json 2>/dev/null | python3 -c '
import json, sys
host, ns = sys.argv[1], sys.argv[2]
claims = [(i["metadata"]["namespace"], i["metadata"]["name"]) for i in json.load(sys.stdin)["items"]
          for r in i["spec"].get("rules", []) if r.get("host") == host]
others = [c for c in claims if c[0] != ns]
print("   ours: %s" % [c for c in claims if c[0] == ns])
print("   none by others" if not others else "   CLAIMED BY OTHERS: %s" % others)' "$host" "$NS"
    fi ;;
  image)
    [[ -n ${IMAGE_REPO:-} ]] || die "set IMAGE_REPO in $SITE_DIR/site.env (where to push the image)"
    image_build "$IMAGE_REPO"
    docker push -q "$BUILT_IMAGE" >/dev/null
    mkdir -p "$RUN_DIR"
    # By digest: what the registry holds, whatever the tag is moved to later.
    docker image inspect -f '{{range .RepoDigests}}{{println .}}{{end}}' "$BUILT_IMAGE" | grep -m1 "^$IMAGE_REPO@" > "$RUN_DIR/image.ref" \
      || echo "$BUILT_IMAGE" > "$RUN_DIR/image.ref"
    echo ">> pushed $(cat "$RUN_DIR/image.ref")" ;;
  render) site_render; echo "wrote $RUN_DIR/manifests.yaml" ;;
  apply)
    cluster
    site_render
    confirm "${1:-}" "creates or updates namespace $NS (image $(site_image)); rolls the pods if anything changed"
    if [[ -n $EGRESS_CA_BUNDLE ]]; then egress_ca "$EGRESS_CA_BUNDLE"; fi
    db_secret
    apply_and_wait "$RUN_DIR/manifests.yaml"
    if [[ -n ${DEPLOY_URL:-} ]]; then
      for _ in $(seq 1 30); do curl -sf "${CURL_CA[@]}" "$DEPLOY_URL/readyz" >/dev/null && break; sleep 2; done
      smoke "$DEPLOY_URL" "${CURL_CA[@]}"
    fi ;;
  status)
    cluster
    kubectl -n "$NS" get pods,ingress,pvc -o wide
    if [[ -n ${DEPLOY_URL:-} ]]; then
      curl -sf "${CURL_CA[@]}" "$DEPLOY_URL/v1/sources" | python3 -m json.tool || echo "(not reachable)"
    fi ;;
  logs)
    cluster
    case ${1:-api} in
      ui) shift; kubectl -n "$NS" logs deploy/weathertop-ui "$@" ;;
      postgres) shift; kubectl -n "$NS" logs statefulset/weathertop-postgres "$@" ;;
      api) [[ ${1:-} == api ]] && shift; kubectl -n "$NS" logs deploy/weathertop-api "$@" ;;
      *) kubectl -n "$NS" logs deploy/weathertop-api "$@" ;;
    esac ;;
  smoke) need_url; smoke "$DEPLOY_URL" "${CURL_CA[@]}" ;;
  down)
    cluster
    confirm "${1:-}" "DELETES namespace $NS, its database volume and all stored history"
    kubectl delete namespace "$NS" --ignore-not-found ;;
  *) sed -n '2,27p' "$0" | sed 's/^# \{0,1\}//' ;;
esac
