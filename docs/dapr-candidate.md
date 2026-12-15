# V002 Dapr candidate runtime rerun and corrected network measurement

[Issue #10](https://github.com/passish/platform/issues/10) · [Baseline evidence](dapr-v002.md) · [Settlement evidence](dapr-settlement.md) · [Takeover evidence](dapr-takeover.md) · [Linux trial](dapr-linux.md) · [Validation V002](validation.md#v002-durable-orchestration)

Prototype evidence recorded 2026-12-15. This record reruns the full settlement and
takeover suites of the isolated prototype in `experiments/v002-dapr/`. The runs used the
patched `noconversation` daprd from the [Linux trial](dapr-linux.md) and the current
application image. It also corrects how earlier runs measured network traffic.

It does not accept or select Dapr, it does not change the V002 validation state and it
does not claim production readiness. The baseline, settlement and takeover evidence is
unchanged. The new runs are stored under `experiments/v002-dapr/evidence/candidate/`.

The [Kubernetes operations trial](dapr-operations.md) used upstream images. [ADR 0024](adr/0024-dependency-freedom.md) retires this custom build from further evaluation. No Kubernetes trial of this patch is planned.

## Questions

1. Do the full settlement and takeover suites pass when every worker sidecar is the
   patched daprd, and does each run prove which runtime and application images it used?
2. Can the capture show a packet from an internal source to an address outside the
   internal subnet? The filter used before could not show one.

## Runtime and application identity

The harness now checks image identity in two places. Before it creates anything, it
resolves the daprd and application images and stops if either local image ID differs
from the expected ID given on the command line (`--expect-daprd-id`,
`--expect-app-id`). The first scenario of each run (`runtime-identity`) then inspects
the running worker pod. It confirms the image ID of its `daprd` and app containers and
reads `runtimeVersion` from the sidecar metadata endpoint.

| Role | Image | Local image ID |
|---|---|---|
| daprd | `localhost/v002build-daprd:1.19.3-noconversation-5fd7cd9bd142` | `sha256:1cdb7aaf935c3c5e8b5d1d63cb86d9dd653a2e76b4f6c8ef359398b5b7cf3795` |
| app and target | `localhost/v002dapr-app:takeover-be2089e-1106` | `sha256:d4a6e9ed34748dc2f48dc6f01e0b4e9fef30e3132ec6320710741398fbebdd73` |

- The daprd image is the one recorded in
  `experiments/v002-build-linux/evidence/build-record.txt` (binary SHA-256
  `5fd7cd9b…ef65`). Both runs reported `runtimeVersion` `1.19.3-noconversation` and
  actor runtime `RUNNING`.
- Placement and scheduler remain the upstream 1.19.3 images. Only the sidecar changed.
- The app image was not rebuilt. Before the runs, its `src/` and `target/` files were
  hashed inside the image and compared with the source of merged commit `3c09876`, and
  all of them matched. `pip freeze` in the image matched the 19 Linux pins of
  `images/requirements.lock`. The 20th pin, `tzdata`, is restricted to
  `sys_platform == 'win32'`.
- No image was built, rebuilt, retagged or removed.

## Results

Both runs were on one macOS host (Podman 6, linux/arm64 VM). The runs started only
after another worker released the shared Podman slot, and no other run overlapped
them. Each ended with `cleanup.ok: true`, nothing remaining and no harness problems.

| Run | Suite | Scenarios | Result | Reconciler passes |
|---|---|---|---|---|
| `r121511387a5d` | settlement | 26 earlier scenarios, `runtime-identity`, `network-positive-control` | **28/28 passed** | 25 |
| `r121511501cef` | takeover | 11 earlier scenarios, `runtime-identity`, `network-positive-control` | **13/13 passed** | 6 |

The suites include the corrected ledger-only fixture from
[#31](https://github.com/passish/platform/pull/31): each synthetic operation now has
its own engine-style instance ID.

### Final counts

Each run records the counts below in `summary.json` (`final_counts`). They were read
from the target and ledger databases after the last scenario and before teardown.

| Count | Settlement `r121511387a5d` | Takeover `r121511501cef` |
|---|---|---|
| Target submissions | 51: shop 24 committed, 4 fenced, 2 rejected; booking 21 committed | 14: shop 4 committed, 4 fenced; booking 6 committed |
| Target effects | 45: shop 24, booking 21 | 10: shop 4, booking 6 |
| Target lookups | 16: 15 `found`, 1 `unavailable` | 8 `found` |
| Operation keys with more than one effect | 1 (`negative-control-blind-retry`, as intended) | 1 (`negative-control-blind-retry`, as intended) |
| Ledger operations by state | 47 committed, 7 cancelled, 4 failed | 8 committed, 1 cancelled |
| Business completions | 58: workflow 47, reconciler 7, `concurrent-probe` 4 | 9: workflow 8, reconciler 1 |
| Completion calls | 92: 58 accepted, 34 reported as duplicate | 9: 9 accepted |
| Stale (fenced) ledger writes rejected | 5 | 2 |
| Reconciliation decisions | 18 | 3 |

The counts reconcile as follows:

- The negative control sends two blind submits to booking, with no ledger operation, and
  produces the only duplicate effect. It is excluded from the ledger totals.
- Settlement: 45 effects minus the 2 negative-control effects leaves 43 effects, one per
  committed workflow operation. The other 4 committed operations are ledger-only
  fixtures that exercise the completion record (`dedupe-concurrent` 1,
  `dedupe-scoped-identity` 3), and no target call is made for them. Their completions
  are the 4 `concurrent-probe` rows. The 34 duplicate completion calls are 31
  concurrent probes, 1 repeat in the scoped-identity fixture, and 1 redelivery each in
  `dedupe-reschedule` and `dedupe-restart`.
- Every ledger operation has exactly one business completion (58 = 47 + 7 + 4 and
  9 = 8 + 1), and no completion was accepted twice.
- Takeover: 10 effects are the 8 committed operations plus the 2 negative-control
  effects.

### Takeover inside a held submission (`r121511501cef`)

Three workers were running in each scenario, and no worker was started during the
takeover. Each submission was held in the target for 13.9 to 17.7 s.

| Scenario | Holder | Next-generation claim | Held submission | Effects | Late callback | Completion |
|---|---|---|---|---|---|---|
| `held-submit-kill-shop` | w2 (SIGKILL) | w4: fenced lookup found nothing, resubmitted | `fenced` | 1 | none (holder dead) | `committed`, by w5 |
| `held-submit-kill-booking` | w5 (SIGKILL) | w4: lookup not authoritative, **blocked** | `committed` after release | 1 | none (holder dead) | `committed` after scoped `recover` (`found:1`), by w6 |
| `held-submit-pause-shop` | w4 (paused) | w6: fenced lookup found nothing, resubmitted | `fenced` | 1 | w4 `submit->intended` rejected | `committed`, by w7 |
| `held-submit-pause-booking` | w6 (paused) | w8: lookup not authoritative, **blocked** | `committed` after release | 1 | w6 `submit->committed` rejected | `committed` after scoped `recover` (`found:1`), by w8 |

`repeated-mission-identity` passed all 15 checks. These covered three engine instance
IDs and operation keys for one mission ID, scoped cancel and recovery, fail-closed
resolution and reconciler passes confined to their scope.

## Network measurement correction

### What was wrong

The baseline, settlement and takeover captures used
`not net <internal subnet> and not net 127.0.0.0/8 and ip`. `not net X` excludes a
packet when **either** endpoint is in X. Every packet sent by a container has an
internal source, so an outbound attempt to an external address was dropped by the
filter. The empty results recorded earlier therefore do not show that no outbound
attempts were made. The [takeover record](dapr-takeover.md#disconnected-operation)
already stated this. The earlier summaries are kept unchanged.

### Corrected filters

Each run now records both the legacy field and two direction-based measurements in
`capture.json`:

| Field | tcpdump filter |
|---|---|
| `ipv4_packets_outside_internal_subnet` (legacy, kept for comparison) | `not net S and not net 127.0.0.0/8 and ip` |
| `ipv4_outbound_to_non_internal` | `ip and not (dst net S or dst net 127.0.0.0/8)` |
| `ipv4_inbound_from_non_internal` | `ip and not (src net S or src net 127.0.0.0/8 or src host 0.0.0.0)` |

`S` is the run's internal subnet. Each capture also records the full set of matched
destinations (`ipv4_outbound_destinations`, computed from every matched packet) and up
to 50 sample lines. The destination filter matches packets in any direction on the
interface, including multicast that the container received from a neighbour.

### Positive control

`network-positive-control` runs in a separate, run-owned pod (`<run>-netctl`) with its
own capture container, so the workers' and target's routes are not changed. The probe
container has `NET_ADMIN`, as the capture containers already did, and it is the only
container that changes a route. The probe:

1. connects to the target on its internal address, which must not count as outbound;
2. connects to `198.51.100.10:443` (TEST-NET-2) with no route;
3. adds a route for `192.0.2.0/24` (TEST-NET-1) via the target container, only in its
   own network namespace;
4. connects to `192.0.2.10:443`.

| Check | Settlement | Takeover |
|---|---|---|
| Route added in the control pod only | pass | pass |
| Corrected filter shows the internal source → `192.0.2.10` SYNs | pass (2 SYNs) | pass |
| Legacy filter does not show them | pass (0) | pass (0) |
| Internal traffic to the target is not counted as outbound | pass | pass |
| Unrouted attempt failed without any packet on the wire | pass | pass |
| Routed attempt received no answer | pass | pass |

The target's capture also shows the two SYNs arriving (`In`), because the target was
the next hop. No answer came back. Whether the target forwarded them was not measured.

### What the corrected measurement shows

| | Settlement | Takeover |
|---|---|---|
| Captures in `capture.json` (workers, placement, scheduler and target) | 15 | 11 |
| Packets captured | 98,200 | 31,798 |
| Legacy field (IPv4 outside the subnet) | 0 | 0 |
| IPv4 packets to a non-internal destination | 345 | 270 |
| Distinct non-internal destinations | `224.0.0.22`, `224.0.0.251`, `192.0.2.10` (control only) | the same |
| IPv4 packets from a non-internal source | 0 | 0 |

The table excludes the separate control pod. Its `network-positive-control.json`
recorded 33 packets for settlement and 32 for takeover, including two synthetic
IPv4 packets per run. The target also observed those packets, so adding the two
capture counts would count the same traffic twice.

- `224.0.0.251:5353` is mDNS: the workers' Dapr name resolution announces and queries
  `*.v002worker.local` on the internal network. `224.0.0.22` is IGMPv3 membership for
  that group.
- Both are link-local multicast, which routers do not forward, and the network is
  `--internal`.
- No IPv4 packet to any other non-internal address was captured, and no IPv4 packet
  arrived from outside.
- The egress probe's external DNS and TCP attempts failed in both runs, as before.
- IPv6 packets (1,074 and 703) are counted separately. All 130 kept samples are
  link-local (`fe80::` or `::` to `ff02::`): neighbour and router solicitations and
  multicast listener reports. The other IPv6 packets were not classified, and the
  direction-based filters cover IPv4 only.

The legacy filter hid the mDNS and IGMP traffic as well, because each of those packets
has an internal source. Earlier statements that "no IPv4 packets outside the subnet"
were seen are therefore incomplete. The prototype does emit link-local multicast.

### Limits of the measurement

- An attempt with no route fails in the kernel before any packet exists, so a capture
  cannot show it. The control proves this (step 2). Disconnected operation therefore
  rests on two observations taken together: the network is internal and the egress
  probe fails, and the corrected capture shows what packets were actually sent.
- Neither observation proves that no component would try to reach the outside on a
  connected network. That needs a run with an observable route, which this record did
  not perform, because external connectivity stays blocked.
- Each capture runs `tcpdump -i any` inside one pod's or container's network
  namespace, and it starts only after that namespace exists. It does not cover the
  Podman VM, the host or any other namespace. Loopback traffic (`127.0.0.0/8`) is
  excluded by the filters.
- The raw captures were read while the containers ran and are not kept. Only the
  summaries in `capture.json` are kept.
- The positive control proves the filter on one synthetic flow. It does not exercise
  every protocol, IP fragments or IPv6.

## Failures and other observations

- No scenario failed in either run. These are the only two candidate runs; no run was
  repeated or discarded.
- The host volume was at 20 GiB free when the second run ended, which is the floor set
  for this work. Both runs together wrote 2.2 MiB of evidence. No further heavy work
  was done, and nothing was pruned or removed to make space.

## Limits

- One host, one run per suite and synthetic targets. There was no sustained load, and
  a single run cannot show the variation of the earlier repeated runs.
- The patched sidecar was combined only with upstream placement and scheduler.
- The [Linux trial](dapr-linux.md) still used its pinned earlier app image. This
  record does not repeat that trial.
- The baseline [Not tested](dapr-v002.md#not-tested) list, the settlement limits and
  the [takeover limits](dapr-takeover.md#limits) still apply.

## Reproduce

These commands require the exact staged images listed above and the
[experiment prerequisites](https://github.com/passish/platform/tree/main/experiments/v002-dapr).
A new build with different image IDs requires a separate identity review.
Run each suite separately on an isolated host.

```sh
cd experiments/v002-dapr
python3 harness/run.py run --suite settlement --group candidate \
  --app-image localhost/v002dapr-app:takeover-be2089e-1106 \
  --daprd-image localhost/v002build-daprd:1.19.3-noconversation-5fd7cd9bd142 \
  --expect-app-id d4a6e9ed34748dc2f48dc6f01e0b4e9fef30e3132ec6320710741398fbebdd73 --expect-daprd-id 1cdb7aaf935c3c5e8b5d1d63cb86d9dd653a2e76b4f6c8ef359398b5b7cf3795 \
  --expect-runtime-version 1.19.3-noconversation
# the same with --suite takeover
uv run --frozen pytest
```
