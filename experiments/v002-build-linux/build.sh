#!/usr/bin/env bash
# EXPERIMENTAL. Rebuilds the patched (noconversation) Dapr v1.19.3 daprd for
# linux/arm64 only, packages it into a local FROM-scratch image under a unique
# tag, and records Syft BOMs and license evidence for the binary and the image.
# Nothing is pushed or published.
#
# Usage: build.sh WORKDIR
# WORKDIR must not exist (see ../v002-build/guard.sh). Space is checked before
# every stage; the script stops below MIN_FREE_GIB. Go runs with -p=2.
set -euo pipefail

WORK=${1:?usage: build.sh WORKDIR}
HERE=$(cd "$(dirname "$0")" && pwd)
BASE="$HERE/../v002-build"
# shellcheck source-path=SCRIPTDIR source=../v002-build/guard.sh
. "$BASE/guard.sh"
DAPR_TAG=v1.19.3
DAPR_COMMIT=e2d5bfdff0ae1fc04be0ec72a96a195b6564dc70
GO_TOOLCHAIN=go1.26.11
SYFT=${SYFT:?set SYFT to a verified syft binary}
MIN_FREE_GIB=${MIN_FREE_GIB:-22}
IMAGE_REPO=localhost/v002build-daprd
APP_REPO=localhost/v002build-app
MERGED="$HERE/../v002-dapr"

free_gib() { df -Pk "$1" | awk 'NR==2 {print int($4 / 1048576)}'; }
stage() {
  local free
  free=$(free_gib "$(dirname "$WORK")")
  echo "== $1 (free ${free} GiB)"
  if ((free < MIN_FREE_GIB)); then
    echo "abort: only ${free} GiB free, need ${MIN_FREE_GIB}" >&2
    exit 3
  fi
}

stage "create work directory"
new_dir "$WORK"
WORK=$(cd "$WORK" && pwd -P)
: >"$WORK/$OWNER_MARKER"
mkdir "$WORK/out" "$WORK/evidence"

stage "clone and patch"
git clone --quiet --depth 1 --branch "$DAPR_TAG" https://github.com/dapr/dapr.git "$WORK/dapr" 2>/dev/null
[[ $(git -C "$WORK/dapr" rev-parse HEAD) == "$DAPR_COMMIT" ]] || { echo "abort: unexpected commit" >&2; exit 4; }
git -C "$WORK/dapr" apply "$BASE/noconversation.patch"

export GOMODCACHE="$WORK/gomod" GOCACHE="$WORK/gocache" GOPATH="$WORK/gopath"
export GOTOOLCHAIN="$GO_TOOLCHAIN" GOFLAGS="-mod=readonly -p=2" GOTELEMETRY=off GOENV=off
export GOPROXY=https://proxy.golang.org GOSUMDB=sum.golang.org CGO_ENABLED=0

stage "build linux/arm64 daprd"
PKG=github.com/dapr/dapr/pkg/buildinfo
(cd "$WORK/dapr" && GOOS=linux GOARCH=arm64 nice -n 10 go build -trimpath \
  -tags stablecomponents,noconversation \
  -ldflags "-s -w -X $PKG.version=1.19.3-noconversation -X $PKG.gitcommit=$DAPR_COMMIT -X $PKG.gitversion=$DAPR_TAG" \
  -o "$WORK/out/daprd" ./cmd/daprd)
(cd "$WORK/out" && shasum -a 256 daprd >daprd.sha256)
cat "$WORK/out/daprd.sha256"

stage "package image"
CTX="$WORK/image"
mkdir "$CTX"
cp "$WORK/out/daprd" "$CTX/daprd"
cp "$WORK/dapr/LICENSE" "$CTX/LICENSE"
cp "$HERE/daprd.Containerfile" "$CTX/Containerfile"
TAG="$IMAGE_REPO:1.19.3-noconversation-$(cut -c1-12 "$WORK/out/daprd.sha256")"
if podman image exists "$TAG"; then
  echo "refuse: image $TAG already exists; not overwriting" >&2
  exit 2
fi
podman build --quiet --pull=never --network=none --tag "$TAG" "$CTX" >"$WORK/out/image-id"
echo "$TAG" >"$WORK/out/image-tag"
podman save --format oci-archive -o "$WORK/out/image.oci.tar" "$TAG"

stage "build app image from the merged #27 source"
# The shared localhost/v002dapr-app:dev may carry later code; build our own from
# the committed experiments/v002-dapr tree (base image pinned by digest, present).
SRC_COMMIT=$(git -C "$HERE" log -1 --format=%h -- "$MERGED")
[[ -z $(git -C "$HERE" status --porcelain -- "$MERGED") ]] || { echo "abort: $MERGED has local changes" >&2; exit 4; }
APP_TAG="$APP_REPO:$SRC_COMMIT"
if podman image exists "$APP_TAG"; then
  echo "reuse: $APP_TAG already built from the same commit (not rebuilt)"
else
  podman build --quiet --pull=never --tag "$APP_TAG" -f "$MERGED/images/app.Containerfile" "$MERGED" >"$WORK/out/app-image-id"
fi
echo "$APP_TAG" >"$WORK/out/app-image-tag"

stage "syft BOMs"
# Licenses come from the module sources in this WORKDIR's module cache: offline.
export SYFT_CHECK_FOR_APP_UPDATE=false
export SYFT_GOLANG_SEARCH_LOCAL_MOD_CACHE_LICENSES=true SYFT_GOLANG_LOCAL_MOD_CACHE_DIR="$GOMODCACHE"
export SYFT_GOLANG_SEARCH_REMOTE_LICENSES=false
"$SYFT" scan "file:$WORK/out/daprd" -q --source-name daprd --source-version 1.19.3-noconversation \
  -o "spdx-json=$WORK/evidence/daprd.spdx.json" -o "syft-json=$WORK/evidence/daprd.syft.json"
"$SYFT" scan "oci-archive:$WORK/out/image.oci.tar" -q --source-name "${TAG%%:*}" --source-version "${TAG#*:}" \
  -o "spdx-json=$WORK/evidence/image.spdx.json" -o "syft-json=$WORK/evidence/image.syft.json"
"$SYFT" version >"$WORK/evidence/syft-version.txt"
echo "image: $TAG"
echo "app image: $APP_TAG"
du -sh "$GOMODCACHE" "$GOCACHE" "$WORK/out"
echo "free GiB after build: $(free_gib "$WORK")"
