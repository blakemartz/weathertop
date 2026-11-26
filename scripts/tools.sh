# kubectl pinned to the clusters' Kubernetes minor (1.30; KUBECTL_VERSION in .env for another): downloaded
# once (checksum-verified) into .run/cache/bin/ and put first on PATH, so a newer system kubectl is never used.
# Node (for the UI, ui/) is pinned the same way; only the ui targets fetch it.
# KUBECTL_URL, NODE_URL (.env): mirrors of the same files.

KUBECTL_VERSION="${KUBECTL_VERSION:-v1.30.14}"
# Node 24 LTS (maintained until 2028-04).
NODE_VERSION=v24.22.3

use_pinned_kubectl() {
  local os arch dir
  os=$(uname -s | tr '[:upper:]' '[:lower:]')
  case $(uname -m) in x86_64|amd64) arch=amd64 ;; aarch64|arm64) arch=arm64 ;; *) arch=$(uname -m) ;; esac
  dir=$PWD/.run/cache/bin/kubectl-$KUBECTL_VERSION-$os-$arch
  if [[ ! -x $dir/kubectl ]]; then
    local url=${KUBECTL_URL:-https://dl.k8s.io/release/$KUBECTL_VERSION/bin/$os/$arch/kubectl} want got
    echo "   download kubectl $KUBECTL_VERSION" >&2
    mkdir -p "$dir"
    curl -fsSL -o "$dir/kubectl.tmp" "$url" && want=$(curl -fsSL "$url.sha256") \
      || { echo "ERROR could not download $url (set KUBECTL_URL in .env)" >&2; exit 1; }
    got=$(sha256sum "$dir/kubectl.tmp" | cut -d' ' -f1)
    [[ ${want%% *} == "$got" ]] || { echo "ERROR checksum mismatch for $url" >&2; rm -f "$dir/kubectl.tmp"; exit 1; }
    chmod +x "$dir/kubectl.tmp" && mv "$dir/kubectl.tmp" "$dir/kubectl"
  fi
  case ":$PATH:" in *":$dir:"*) ;; *) PATH="$dir:$PATH"; export PATH ;; esac
}

# Node and npm for the UI, first on PATH. The tarball is checked against the release's SHASUMS256.txt, fetched
# from the same place (nodejs.org, or NODE_URL's directory).
use_pinned_node() {
  local os arch dir name url sums want got
  os=$(uname -s | tr '[:upper:]' '[:lower:]')
  case $(uname -m) in x86_64|amd64) arch=x64 ;; aarch64|arm64) arch=arm64 ;; *) arch=$(uname -m) ;; esac
  name=node-$NODE_VERSION-$os-$arch
  dir=$PWD/.run/cache/bin/$name
  if [[ ! -x $dir/bin/node ]]; then
    echo "   download node $NODE_VERSION" >&2
    url=${NODE_URL:-https://nodejs.org/dist/$NODE_VERSION/$name.tar.gz}
    mkdir -p "${dir%/*}"
    curl -fsSL --retry 2 -o "$dir.tgz" "$url" && sums=$(curl -fsSL --retry 2 "${url%/*}/SHASUMS256.txt") \
      || { rm -f "$dir.tgz"; echo "ERROR could not download $url (set NODE_URL in .env to a mirror)" >&2; exit 1; }
    want=$(awk -v f="${url##*/}" '$2 == f {print $1}' <<<"$sums"); got=$(sha256sum "$dir.tgz" | cut -d' ' -f1)
    if [[ -z $want || $want != "$got" ]]; then
      rm -f "$dir.tgz"; echo "ERROR checksum mismatch for $url (want ${want:-none}, got $got)" >&2; exit 1
    fi
    rm -rf "$dir.tmp"; mkdir -p "$dir.tmp"
    tar -xzf "$dir.tgz" -C "$dir.tmp" --strip-components=1 && rm -f "$dir.tgz" && rm -rf "$dir" && mv "$dir.tmp" "$dir"
  fi
  case ":$PATH:" in *":$dir/bin:"*) ;; *) PATH="$dir/bin:$PATH"; export PATH ;; esac
}
