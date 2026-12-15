# Patched Dapr daprd on Linux: BOM, licenses and disconnected trial

**Status:** experimental V002 evidence under [ADR 0024](adr/0024-dependency-freedom.md) and
[issue #10](https://github.com/passish/platform/issues/10). Recorded 2026-12-15. This
follows the [Dapr build isolation record](dapr-build.md). Nothing here is adopted,
published or cleared for distribution, and this is not legal advice. The earlier
results in `experiments/v002-build/results` are unchanged. This record covers a new
build of the linux/arm64 binary.

## Build and package

The build used the same inputs as the earlier record: Dapr `v1.19.3`
(`e2d5bfdff0ae`), the `noconversation` patch, `go1.26.11`, `CGO_ENABLED=0`, `-trimpath`
and tags `stablecomponents,noconversation`. It was a fresh, guarded work directory
built at `-p=2`.

| Artifact | Identity |
| --- | --- |
| `daprd` linux/arm64 | SHA-256 `5fd7cd9b…ef65`, bit-identical to the earlier record |
| Image `localhost/v002build-daprd:1.19.3-noconversation-5fd7cd9bd142` | `FROM scratch` with `/daprd` and Dapr's `LICENSE`; UID 65532; manifest `sha256:7114aabd…bf60` |
| App image `localhost/v002build-app:cc93d94` | Built from the merged #27 source, because the shared app image now carries later code |

Neither image was pushed or published. Exact IDs are in
`experiments/v002-build-linux/evidence/build-record.txt`.

## BOM and license evidence

Syft 1.57.2 scanned the binary and the image offline. It read license files from the
build's own module cache (`evidence/*.spdx.json`, `evidence/licenses-*.json`). Both scans
list the same 317 Go modules, and neither lists `pii-scrubber`. The base layer is empty,
so the image adds no OS packages.

License IDs Syft recognized, counted per module, where a module can carry several:
Apache-2.0 147, MIT 106, BSD-3-Clause 73, MPL-2.0 15, BSD-2-Clause 8, ISC 3, EPL-2.0 1,
PostgreSQL 1, CC-BY-4.0 1, BSD-2-Clause-Views 1 and GPL-2.0-only 1. The tool flagged 40
modules. Manual review of the module cache found:

Paths below are module-relative, as Syft read them. Per-module sources are in
`evidence/licenses-daprd.json`. These are review prompts, not legal conclusions.

- **No license reported, 4 modules.**
  - `dapr/dapr` is the main module, with Apache-2.0 `LICENSE` in the Dapr repository.
  - `twmb/pulsar-client-go` and `otelgrpc v0.60.0` are `replace` targets. Each ships
    an Apache-2.0 root `LICENSE` that Syft did not attribute.
  - `dubbogo/triple v1.1.8` has no root `LICENSE` at that tag. Upstream added an
    Apache-2.0 `LICENSE` later, in a 2022-09-26 commit. 5 of the module's 14 Go files
    lack the ASF Apache-2.0 header: `pkg/tracing/{client_interceptor,jaeger,server_interceptor}.go`
    and `pkg/common/{error,codec}.go`. The only linked package, through the stable Dubbo
    binding, is `pkg/common/constant`. Its single file `constant.go` carries the header.
    This is recorded as a license and notice gap. No clearance is inferred.
- **GPL-2.0-only in `modernc.org/libc v1.66.10`:**
  `testdata/nsz.repo.hu/libc-test/src/math/crlibm/COPYING`, in the test data. Binary inclusion was not checked at file level. Other license files are `LICENSE`, `LICENSE-GO` (BSD-3-Clause) and
  `honnef.co/go/netdb/LICENSE` (MIT).
- **Copyleft or attribution obligations:**
  - MPL-2.0: 15 modules, including the HashiCorp libraries with `vault/api` and
    `go-sql-driver/mysql`.
  - EPL-2.0 from `paho.mqtt.golang` `LICENSE`. The module also ships `epl-v20`,
    `edl-v10` and `NOTICE.md`.
  - CC-BY-4.0 in `modelcontextprotocol/go-sdk` `LICENSE`, which also states Apache-2.0
    and MIT. CC-BY-4.0 covers the documentation.
- **Unrecognized texts.** Syft reported 21 files in 19 modules as content hashes. Each
  of these modules also has a recognized license.
  - 15 NOTICE files surfaced by this scan for redistribution review:
    - `NOTICE` in `dubbo-go/v3`, `dubbo-go-hessian2`, `aws-msk-iam-sasl-signer-go`,
      `smithy-go`, `mikeee/aws_credential_helper`, `prometheus/{client_golang,
      client_model,common,procfs,statsd_exporter}` and `sigs.k8s.io/randfill`.
    - `NOTICE.txt` in `azservicebus`, `go-amqp` and `aws-sdk-go-v2`.
    - `NOTICE.md` in `paho.mqtt.golang`.
  - 6 other files, which are not license grants:
    - `.github/workflows/license-check.yml` in `aws-msk-iam-sasl-signer-go` and
      `aws-sdk-go-v2`.
    - `protoc-gen-openapiv3/internal/genopenapi/testdata/license_missing_name.prototext`
      in `grpc-gateway/v2`.
    - `pgproto3/notice_response.go` in `pgx/v5`.
    - `pkg/validation/spec/license_test.go` in `kube-openapi`.
    - `LICENSE-LOGO` in `modernc.org/memory`.

The [source and control-plane review](dapr-licenses.md) found an additional
Pulsar NOTICE and two scheduler notices, bringing the inventory to 18.
Redistribution compatibility and the required notice bundle remain unresolved.
The ADR 0024 license condition stays **unknown** for this binary.

## Disconnected trial on the Linux binary

Run `r12151103f5da` used the merged #27 harness without changes. The image overrides
and a fresh staging root made sure nothing was written to `experiments/v002-dapr`. It
ran on an `--internal` Podman network with `--pull=never`. Placement and scheduler came
from the staged official 1.19.3 images.

| Group | Result |
| --- | --- |
| `daprd-identity` | The running container used the override image; runtime `1.19.3-noconversation` |
| `conversation-disabled` | HTTP alpha1 and alpha2 returned 501 `ERR_API_UNIMPLEMENTED`; gRPC returned `UNIMPLEMENTED` |
| Egress probe | External DNS and TCP failed; network internal |
| All 19 merged #27 scenarios, covering crash points, duplicate delivery, scoped recovery, bounded retry, cancellation, engine terminate, runtime restart and stale worker | Passed |
| Capture | The IPv4 filter returned zero matches. It excludes packets with an internal source, so outbound attempts remain unmeasured. |
| Cleanup | Run-scoped teardown; no labelled container, pod, network or volume left |

The only error lines were `Scheduler stream disconnected` on worker w10, during the
deliberate scheduler restart. A pass means the checks of the #27 harness held, including
the observations #27 recorded as design gaps: engine termination leaves an intent
unsettled, and completion after ID reuse. It does not settle those gaps.

The original [settlement suite](dapr-settlement.md) used a different image.
The [candidate trials](dapr-candidate.md) subsequently repeated settlement and
takeover with this patched sidecar. The [validation register](validation.md#v002-durable-orchestration)
keeps the adoption decision open.

## Residual unknowns

- `daprd` still uses mDNS name resolution in this harness. It announced itself on the
  internal network. The capture filter excludes packets sourced inside the subnet, so
  link-local multicast was not measured. The network had no gateway.
- Only one run, on one arm64 host, using linux/arm64 only. There was no Kubernetes,
  mTLS, upgrade or rollback with this image. Upstream tests were not run with the tag.
- Placement and scheduler are the official images, and their BOMs were not reviewed
  here.
- The Syft release checksum was verified but its signature was not.
- The app image was built with network access to install hash-locked requirements.
  The base image was used by pinned digest.

## Cleanup

The coordinator asked that images stay in place until all trials finish. These two
local images are kept: `localhost/v002build-daprd:1.19.3-noconversation-5fd7cd9bd142` and
`localhost/v002build-app:cc93d94`. No shared image, cache or resource was changed or
removed. Scratch build directories were deleted after evidence capture.
