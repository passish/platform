#!/usr/bin/env bash
# Verifies the dependency graph and the compiled module lists produced by build.sh.
# Usage: verify.sh WORKDIR RESULTS_DIR
# WORKDIR must be a directory created by build.sh. RESULTS_DIR must not exist
# (not even as a symlink); it is created here and nothing else is written.
# Exits non-zero unless the baseline links the unlicensed module and every
# noconversation binary does not.
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
# shellcheck source=guard.sh
. "$HERE/guard.sh"
WORK=${1:?usage: verify.sh WORKDIR RESULTS_DIR}
RES=${2:?usage: verify.sh WORKDIR RESULTS_DIR}
owned_work "$WORK"
WORK=$(cd "$WORK" && pwd -P)
new_dir "$RES"
RES=$(cd "$RES" && pwd -P)
trim() { sed 's/[[:space:]]*$//'; }
MOD=github.com/aavaz-ai/pii-scrubber

export GOMODCACHE="$WORK/gomod" GOCACHE="$WORK/gocache" GOPATH="$WORK/gopath"
export GOTOOLCHAIN=go1.26.11 GOFLAGS=-mod=readonly GOTELEMETRY=off GOENV=off
export GOPROXY=off CGO_ENABLED=0 GOOS=linux GOARCH=arm64

cd "$WORK/dapr"
# Static package graph of the daprd main package, as modules.
for tags in stablecomponents stablecomponents,noconversation; do
  go list -tags "$tags" -deps -f '{{with .Module}}{{.Path}} {{.Version}}{{end}}' ./cmd/daprd |
    trim | sort -u >"$RES/graph-${tags//,/_}.txt"
done
diff "$RES/graph-stablecomponents.txt" "$RES/graph-stablecomponents_noconversation.txt" \
  >"$RES/graph-diff.txt" || true

# Module lists embedded in the compiled binaries.
status=0
: >"$RES/module-check.txt"
for bin in "$WORK"/out/daprd-* "$WORK"/out/official-* "$WORK"/out/placement-* "$WORK"/out/scheduler-*; do
  name=$(basename "$bin")
  go version -m "$bin" | awk '$1 == "dep" || $1 == "=>" {print $2, $3}' | sort -u >"$RES/binary-$name.txt"
  if grep -q "^$MOD " "$RES/binary-$name.txt"; then found=present; else found=absent; fi
  # Independent of build info: raw occurrences of the module path in the file.
  raw=$({ LC_ALL=C command grep -a -o "aavaz-ai/pii-scrubber" "$bin" || true; } | wc -l | tr -d ' ')
  echo "$name $MOD buildinfo=$found raw_occurrences=$raw" | tee -a "$RES/module-check.txt"
  if [[ $found == absent && $raw != 0 ]]; then status=1; fi
  case "$name:$found" in
    daprd-baseline-*:absent | official-*:absent) status=1 ;;
    daprd-noconversation-*:present | placement-*:present | scheduler-*:present) status=1 ;;
  esac
done
go version -m "$WORK/out/daprd-noconversation-linux-arm64" | grep -E '^\s+(build|path|mod)\s' | trim >"$RES/buildinfo-daprd-noconversation-linux-arm64.txt"
cp "$WORK/out/SHA256SUMS" "$RES/SHA256SUMS"
diff "$RES/binary-official-daprd-stablecomponents-linux-arm64.txt" "$RES/binary-daprd-baseline-linux-arm64.txt" \
  >"$RES/official-vs-baseline.diff" && echo "official stablecomponents module list == local baseline"
exit $status
