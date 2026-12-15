#!/usr/bin/env bash
# EXPERIMENTAL. Builds Dapr v1.19.3 daprd twice from the same pinned source:
#   baseline      -tags stablecomponents                 (upstream supported option)
#   noconversation -tags stablecomponents,noconversation (local patch, not upstream)
# and, for a native smoke test, placement and scheduler for the host platform.
#
# Usage: build.sh WORKDIR
# WORKDIR must not exist (not even as a symlink); its parent must be a real
# directory. The script creates WORKDIR, marks it as owned and keeps everything
# (source, Go toolchain, module and build caches, binaries) inside it. It never
# resets, cleans or reuses an existing checkout. Nothing is installed globally.
# Delete WORKDIR to clean up.
set -euo pipefail

WORK=${1:?usage: build.sh WORKDIR}
HERE=$(cd "$(dirname "$0")" && pwd)
# shellcheck source=guard.sh
. "$HERE/guard.sh"
DAPR_TAG=v1.19.3
DAPR_COMMIT=e2d5bfdff0ae1fc04be0ec72a96a195b6564dc70
GO_TOOLCHAIN=go1.26.11 # the go directive of dapr v1.19.3 go.mod
MIN_FREE_GIB=22        # 20 GiB floor plus headroom for this build

free_gib() { df -Pk "$(dirname "$WORK")" | awk 'NR==2 {print int($4 / 1048576)}'; }
check_space() {
  local free
  free=$(free_gib)
  if ((free < MIN_FREE_GIB)); then
    echo "abort: only ${free} GiB free, need ${MIN_FREE_GIB}" >&2
    exit 3
  fi
}

new_dir "$WORK"
WORK=$(cd "$WORK" && pwd -P)
: >"$WORK/$OWNER_MARKER"
check_space

# Fresh clone into the new directory only.
git clone --quiet --depth 1 --branch "$DAPR_TAG" https://github.com/dapr/dapr.git "$WORK/dapr"
actual=$(git -C "$WORK/dapr" rev-parse HEAD)
[[ "$actual" == "$DAPR_COMMIT" ]] || { echo "abort: $DAPR_TAG is $actual, expected $DAPR_COMMIT" >&2; exit 4; }
git -C "$WORK/dapr" apply --check "$HERE/noconversation.patch"
git -C "$WORK/dapr" apply "$HERE/noconversation.patch"

export GOMODCACHE="$WORK/gomod" GOCACHE="$WORK/gocache" GOPATH="$WORK/gopath"
export GOTOOLCHAIN="$GO_TOOLCHAIN" GOFLAGS="-mod=readonly -p=4" GOTELEMETRY=off GOENV=off
export GOPROXY=https://proxy.golang.org GOSUMDB=sum.golang.org CGO_ENABLED=0

PKG=github.com/dapr/dapr/pkg/buildinfo
ldflags() {
  echo "-s -w -X $PKG.version=1.19.3-$1 -X $PKG.gitcommit=$DAPR_COMMIT -X $PKG.gitversion=$DAPR_TAG"
}
OUT="$WORK/out"
mkdir "$OUT"
cd "$WORK/dapr"
go version

build() { # name goos goarch tags pkg
  local name=$1 goos=$2 goarch=$3 tags=$4 pkg=$5 variant
  case $name in daprd-*) variant=$(echo "$name" | cut -d- -f2) ;; *) variant=upstream ;; esac
  check_space
  GOOS=$goos GOARCH=$goarch go build -trimpath -tags "$tags" \
    -ldflags "$(ldflags "$variant")" -o "$OUT/$name" "$pkg"
  echo "built $name"
}

build daprd-baseline-linux-arm64 linux arm64 stablecomponents ./cmd/daprd
build daprd-noconversation-linux-arm64 linux arm64 stablecomponents,noconversation ./cmd/daprd
host_os=$(go env GOHOSTOS) host_arch=$(go env GOHOSTARCH)
# Host smoke binary: adds the upstream nameresolution_sqlite tag so the test
# can replace mDNS with a local resolver (see components/config.yaml).
build "daprd-noconversation-$host_os-$host_arch" "$host_os" "$host_arch" \
  stablecomponents,noconversation,nameresolution_sqlite ./cmd/daprd
build "placement-$host_os-$host_arch" "$host_os" "$host_arch" "" ./cmd/placement
build "scheduler-$host_os-$host_arch" "$host_os" "$host_arch" "" ./cmd/scheduler

# Official release artifact for comparison with the local baseline.
REL=https://github.com/dapr/dapr/releases/download/$DAPR_TAG
TGZ=daprd_linux_arm64-stablecomponents.tar.gz
mkdir "$WORK/official"
curl -fsSL -o "$WORK/official/$TGZ" "$REL/$TGZ"
curl -fsSL -o "$WORK/official/$TGZ.sha256" "$REL/$TGZ.sha256"
(cd "$WORK/official" && shasum -a 256 -c <(sed 's/ \*/  /' "$TGZ.sha256"))
tar -xzf "$WORK/official/$TGZ" -C "$WORK/official" daprd
mv "$WORK/official/daprd" "$OUT/official-daprd-stablecomponents-linux-arm64"

(cd "$OUT" && shasum -a 256 daprd-* official-* placement-* scheduler-* > SHA256SUMS)
du -sh "$GOMODCACHE" "$GOCACHE" "$OUT"
echo "free GiB after build: $(free_gib)"
