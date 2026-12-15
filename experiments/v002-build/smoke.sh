#!/usr/bin/env bash
# EXPERIMENTAL. Native, loopback-only Workflow readiness smoke test for the
# noconversation daprd built by build.sh. Starts placement, scheduler and daprd
# as host processes (no containers), runs smoke.py, restarts daprd and checks
# that the completed instance persisted. Stops only the processes it started.
#
# Usage: smoke.sh WORKDIR RESULTS_DIR
# WORKDIR must be a directory created by build.sh. RESULTS_DIR must not exist
# (not even as a symlink). Each run gets a new run directory inside WORKDIR.
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
# shellcheck source=guard.sh
. "$HERE/guard.sh"
WORK=${1:?usage: smoke.sh WORKDIR RESULTS_DIR}
RES=${2:?usage: smoke.sh WORKDIR RESULTS_DIR}
owned_work "$WORK"
WORK=$(cd "$WORK" && pwd -P)
new_dir "$RES"
RES=$(cd "$RES" && pwd -P)
PLAT="$(uname -s | tr '[:upper:]' '[:lower:]')-$(uname -m | sed 's/x86_64/amd64/;s/aarch64/arm64/')"
BIN="$WORK/out"
RUN="$WORK/run-$(date +%Y%m%d%H%M%S)-$$"
LO=127.0.0.1
# Dedicated high ports, checked free before start.
P_PLACEMENT=39401 P_PLACEMENT_RAFT=39402 P_PLACEMENT_HEALTH=39403
P_SCHED=39404 P_SCHED_HEALTH=39405 P_ETCD_CLIENT=39406 P_ETCD_PEER=39407
P_HTTP=39410 P_GRPC=39411 P_INTERNAL=39412

for port in $P_PLACEMENT $P_PLACEMENT_RAFT $P_PLACEMENT_HEALTH $P_SCHED $P_SCHED_HEALTH \
  $P_ETCD_CLIENT $P_ETCD_PEER $P_HTTP $P_GRPC $P_INTERNAL; do
  if lsof -nP -iTCP:"$port" -sTCP:LISTEN >/dev/null 2>&1; then
    echo "abort: port $port in use" >&2
    exit 3
  fi
done

new_dir "$RUN"
mkdir "$RUN/components" "$RUN/logs"
sed "s|{{STATE_DB}}|$RUN/state.db|" "$HERE/components/statestore.yaml" >"$RUN/components/statestore.yaml"
sed "s|{{NR_DB}}|$RUN/nameresolution.db|" "$HERE/components/config.yaml" >"$RUN/config.yaml"

PIDS=()
# shellcheck disable=SC2329 # invoked by the EXIT trap
cleanup() {
  for pid in "${PIDS[@]:-}"; do
    [[ -n "$pid" ]] && kill "$pid" 2>/dev/null || true
  done
  for pid in "${PIDS[@]:-}"; do
    [[ -n "$pid" ]] && wait "$pid" 2>/dev/null || true
  done
}
trap cleanup EXIT

wait_http() { # url seconds
  local deadline=$((SECONDS + $2))
  until curl -fs -o /dev/null "$1"; do
    ((SECONDS < deadline)) || { echo "timeout waiting for $1" >&2; return 1; }
    sleep 0.5
  done
}

"$BIN/placement-$PLAT" --listen-address $LO --port $P_PLACEMENT \
  --initial-cluster "dapr-placement-0=$LO:$P_PLACEMENT_RAFT" \
  --raft-logstore-path "$RUN/raft" \
  --healthz-listen-address $LO --healthz-port $P_PLACEMENT_HEALTH \
  --enable-metrics=false >"$RUN/logs/placement.log" 2>&1 &
PIDS+=($!)
"$BIN/scheduler-$PLAT" --listen-address $LO --port $P_SCHED \
  --etcd-data-dir "$RUN/etcd" --etcd-client-listen-address $LO --etcd-client-port $P_ETCD_CLIENT \
  --etcd-initial-cluster "dapr-scheduler-server-0=http://$LO:$P_ETCD_PEER" \
  --override-broadcast-host-port "$LO:$P_SCHED" \
  --healthz-listen-address $LO --healthz-port $P_SCHED_HEALTH \
  --enable-metrics=false >"$RUN/logs/scheduler.log" 2>&1 &
PIDS+=($!)
wait_http "http://$LO:$P_PLACEMENT_HEALTH/healthz" 60
wait_http "http://$LO:$P_SCHED_HEALTH/healthz" 60

DAPRD_PID=
start_daprd() { # log-name
  "$BIN/daprd-noconversation-$PLAT" --app-id v002build --mode standalone \
    --resources-path "$RUN/components" --config "$RUN/config.yaml" \
    --dapr-listen-addresses $LO --dapr-http-port $P_HTTP --dapr-grpc-port $P_GRPC \
    --dapr-internal-grpc-listen-address $LO --dapr-internal-grpc-port $P_INTERNAL \
    --placement-host-address "$LO:$P_PLACEMENT" --scheduler-host-address "$LO:$P_SCHED" \
    --enable-metrics=false --log-level info >"$RUN/logs/$1.log" 2>&1 &
  DAPRD_PID=$!
  PIDS+=("$DAPRD_PID")
  wait_http "http://$LO:$P_HTTP/v1.0/healthz" 60
}

SMOKE_INSTANCE_ID="smoke-$(date +%s)"
export DAPR_GRPC_PORT=$P_GRPC DAPR_HTTP_PORT=$P_HTTP SMOKE_INSTANCE_ID
PY="$WORK/venv/bin/python"

start_daprd daprd-1
"$BIN/daprd-noconversation-$PLAT" --version >"$RES/smoke-daprd-version.txt"
curl -fsS "http://$LO:$P_HTTP/v1.0/metadata" |
  "$PY" -I -c 'import json,sys; m=json.load(sys.stdin); print(json.dumps({k: m.get(k) for k in ("runtimeVersion","enabledFeatures","actorRuntime","components")}, sort_keys=True))' \
    >"$RES/smoke-metadata.json"
status=0
"$PY" -I "$HERE/smoke.py" run >"$RES/smoke-run.json" || status=1
# Point-in-time socket snapshot of the started processes. Observation only:
# it cannot prove absence of outbound attempts. Expect loopback endpoints only.
pids=$(IFS=,; echo "${PIDS[*]}")
lsof -nP -a -p "$pids" -i 2>/dev/null | awk 'NR > 1 {print $1, $8, $9, $10}' | sort -u >"$RUN/sockets.txt" || true
if grep -qvE '(127\.0\.0\.1|\[::1\]|localhost):' "$RUN/sockets.txt"; then
  echo "non-loopback sockets observed" >"$RES/smoke-sockets.txt"; status=1
else
  echo "loopback only ($(wc -l <"$RUN/sockets.txt" | tr -d ' ') sockets)" >"$RES/smoke-sockets.txt"
fi
grep -vE '(127\.0\.0\.1|\[::1\]|localhost):' "$RUN/sockets.txt" >>"$RES/smoke-sockets.txt" || true

kill "$DAPRD_PID"
wait "$DAPRD_PID" 2>/dev/null || true
start_daprd daprd-2
"$PY" -I "$HERE/smoke.py" persist >"$RES/smoke-persist.json" || status=1

grep -hiE 'level=(error|fatal)' "$RUN"/logs/*.log | sed -e "s|$WORK|<work>|g" -e "s|instance=[^ ]*|instance=<host>|g" >"$RES/smoke-errors.log" || true
echo "run directory: $RUN"
exit $status
