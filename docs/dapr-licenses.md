# Dapr placement and scheduler inventory and license triage

**Status:** experimental V002 evidence under [ADR 0024](adr/0024-dependency-freedom.md) and
[issue #10](https://github.com/passish/platform/issues/10). Recorded 2026-12-15. It follows
the [Linux inventory and trial record](dapr-linux.md). Nothing here is adopted, published
or cleared for distribution. This is not legal advice and draws no legal conclusions.
Every finding below is evidence or an open question for independent review.

Evidence is in `experiments/v002-licenses/evidence/`. The #30 files in
`experiments/v002-build-linux` are unchanged. [V002](validation.md#v002-durable-orchestration)
remains in progress. The component inventories show what was scanned. They do
not determine which notices and source materials a release must include.

## Staged images

The #30 trial used the upstream `placement` and `scheduler` 1.19.3 images already
staged in the shared Podman store. They were inspected read-only. Nothing was pulled,
retagged, run or removed. Each image carries both a `docker.io/daprio` and a
`ghcr.io/dapr` tag for the same image ID.

| Image | Image ID (config digest) | linux/arm64 manifest | Created (UTC) |
| --- | --- | --- | --- |
| placement 1.19.3 | `sha256:814f11dc…0d44` | `sha256:5fe1d241…9aa8` | 2026-12-02 21:42:00 |
| scheduler 1.19.3 | `sha256:91edc79f…d72a` | `sha256:78e5e2da…60e4` | 2026-12-02 21:42:03 |

The digest checks found:

- The local arm64 manifest digest equals the linux/arm64 entry in both the ghcr and Docker
  Hub image indexes.
- The fetched manifest bytes hash to that digest.
- The manifest's config digest equals the local image ID.
- The ghcr and Docker Hub index digests differ, but only in their two Windows entries. The
  linux/amd64, arm/v7 and arm64 entries are equal.
- Each saved file in `evidence/registry/` hashes to its own digest, so it can be checked
  offline.

Each image has 14 layers, runs as user `65532:65532` and has no labels. The history
shows distroless-style base layers with Debian 13 packages, then `COPY /placement /` or
`/scheduler`.

The extracted binaries are byte-identical to the `placement_linux_arm64.tar.gz` and
`scheduler_linux_arm64.tar.gz` assets of the Dapr v1.19.3 GitHub release. Each asset
matched the `.sha256` file published beside it.

Build information for both binaries, from `go version -m`:

- `go1.26.11`, tag `allcomponents`
- `vcs.revision=e2d5bfdff0ae`, `vcs.modified=false`
- Placement has 112 dependencies. Scheduler has 137, with one replacement
  (`otelgrpc v0.70.0 => v0.60.0`).
- Neither contains `pii-scrubber`.

## Provenance flags

| Flag | Evidence |
| --- | --- |
| No image signatures or attestations found | The cosign-convention tags `.sig`, `.att` and `.sbom` return 404 at the index and arm64 digests on both registries. The ghcr OCI referrers API returns 404 for both images |
| Release workflow shows no signing or provenance step | The release-commit workflows `dapr.yml`, `dapr-base-containers.yaml` and `fossa.yml` contain no `cosign`, `sigstore`, `attest`, `provenance`, `sbom` or `slsa`. This was a text search. Signing done outside these files was not examined |
| Base image not pinned by digest | `docker/Dockerfile` at the release commit uses `FROM gcr.io/distroless/static:nonroot` by tag only |
| Release tarball checksums share the release's origin | The `.sha256` files come from the same GitHub release as the tarballs. They show integrity, not independent provenance |
| Built with `allcomponents` | The upstream binaries are not built with the trimmed tag set used for the #30 `daprd` |
| FOSSA workflow present | `fossa.yml` exists upstream. Its results were not retrieved |

## Scanner provenance

| Tool | Checks | Result |
| --- | --- | --- |
| Syft 1.57.2 (darwin/arm64) | The archive matches `syft_1.57.2_checksums.txt`, and `cosign verify-blob` checked that file's Sigstore bundle | Verified. The certificate identity is `anchore/syft/.github/workflows/release.yaml@refs/heads/main` with GitHub Actions OIDC, at source commit `1a72047f…`, which equals `syft version`. Rekor index 3933780006 |
| cosign v3.1.6 (darwin/arm64) | The binary matches `cosign_checksums.txt`, and its bundle was checked against the identity `keyless@projectsigstore.iam.gserviceaccount.com` with issuer `https://accounts.google.com` | Verified OK, but circular: the binary checked its own checksums file. Rekor index 4112489468 |

#30 used the same Syft artifact but checked only its checksum. Details are in
`evidence/tools.txt`.

## Image inventories

Syft scanned the images, saved as OCI archives, with remote Go license lookup enabled. It
may also have read the local module cache, and it does not check module hashes. The SPDX
files and `licenses.py` summaries are committed. Syft JSON is not committed, because it
records a local path.

| Image | Go modules | Debian packages | Flagged |
| --- | --- | --- | --- |
| placement | 114, including the main module and `stdlib` | 6 | 13 |
| scheduler | 139, including the main module and `stdlib` | 6 | 13 |

Every Go module in both images has at least one recognized license.

The flags in each image are:

- **Placement:** the MPL-2.0 modules `hashicorp/go-immutable-radix` v1.3.1,
  `golang-lru` v1.0.2 and `raft` v1.7.3.
- **Scheduler:** `coreos/go-semver` and `coreos/go-systemd/v22`, each with a `NOTICE`.
- **Scheduler:** a test-data file in `grpc-gateway/v2`.
- **Both:** NOTICE files in the five Prometheus modules and `randfill`.
- **Both:** `kube-openapi`'s `license_test.go`.
- **Both:** the GPL-2.0 or MPL-2.0 license fields of the Debian packages.

Both images carry the same Debian packages, from layers that are identical between them.
Each package has its `copyright` file and `dpkg` status entry. `/usr/share/common-licenses`
is present.

| Package | Version | `License:` fields in `copyright` | Source |
| --- | --- | --- | --- |
| base-files | 13.8+deb13u8 | GPL-2+, verbatim | [sources.debian.org](https://sources.debian.org/src/base-files/13.8+deb13u8/) |
| ca-certificates | 20250419+deb13u1 | GPL-2+, MPL-2.0 (Mozilla `certdata.txt`) | [sources.debian.org](https://sources.debian.org/src/ca-certificates/20250419+deb13u1/) |
| media-types | 13.0.0 | ad-hoc | [sources.debian.org](https://sources.debian.org/src/media-types/13.0.0/) |
| netbase | 6.5 | GPL-2 | [sources.debian.org](https://sources.debian.org/src/netbase/6.5/) |
| tzdata, tzdata-legacy | 2026f-0+deb13u1 | public-domain | [sources.debian.org](https://sources.debian.org/src/tzdata/2026f-0+deb13u1/) |

## #30 triage from exact sources

`sources.py` downloaded 26 module zips from `proxy.golang.org`. Each zip's Go `h1:` hash
matched the line in Dapr's `go.sum` at the release commit. Every hash Syft reported for
an unrecognized license file equals the plain SHA-256 of that file. Full hashes and
proxy URLs are in `evidence/sources.json`, and the checked upstream links are in
`evidence/upstream.json`.

### NOTICE files

The set below is the 15 from #30, the two `coreos` files from the scheduler scan, and the
`pulsar-client-go` file that #30 missed. Notes summarize content only.

| Module | In | File | SHA-256 | Content |
| --- | --- | --- | --- | --- |
| `dubbo.apache.org/dubbo-go/v3` `4f159a2b38f3` | daprd | `NOTICE` | `ca98b844…` | ASF attribution, 2018-2021 |
| `apache/dubbo-go-hessian2` v1.11.5 | daprd | `NOTICE` | `73196545…` | ASF attribution, 2018-2020 |
| `twmb/pulsar-client-go` `90eefc81f70a` | daprd | `NOTICE` | `7043ac7a…` | Apache Pulsar ASF attribution, 2017-2019. Syft read no license files for this replace target in #30 |
| `Azure/azure-sdk-for-go/…/azservicebus` v1.7.1 | daprd | `NOTICE.txt` | `140b3fed…` | Microsoft third-party notice with a written source offer. Includes the go-amqp MIT text |
| `Azure/go-amqp` v1.0.5 | daprd | `NOTICE.txt` | `7731d35c…` | Microsoft third-party notice with a written source offer. Lists no components |
| `aws/aws-sdk-go-v2` v1.47.3 | daprd | `NOTICE.txt` | `a6e83017…` | Amazon (2015) and Stripe (2014-2015) copyright lines |
| `aws/smithy-go` v1.28.5 | daprd | `NOTICE` | `d4290ed6…` | One Amazon copyright line |
| `aws/aws-msk-iam-sasl-signer-go` `078c08b8574a` | daprd | `NOTICE` | `d4290ed6…` | Identical to smithy-go |
| `mikeee/aws_credential_helper` v0.0.1 | daprd | `NOTICE` | `b48c79c9…` | Project name and one 2025 copyright line |
| `eclipse/paho.mqtt.golang` v1.5.1 | daprd | `NOTICE.md` | `91b47f68…` | Declares `EPL-2.0 or BSD-3-Clause` (EDL 1.0), Eclipse trademarks, third-party Go components and a cryptography export note |
| `prometheus/client_golang` v1.22.0 | all three | `NOTICE` | `8548bfb2…` | Prometheus and SoundCloud attribution. Names `perks` and Go protobuf with pointers to their licenses |
| `prometheus/client_model` v0.6.2, `common` v0.64.0, `procfs` v0.16.1, `statsd_exporter` v0.22.7 | all three | `NOTICE` | `6c79faa1…`, `600244c8…`, `497fcdb9…`, `5dfbbf95…` | Prometheus and SoundCloud attribution |
| `coreos/go-semver` v0.3.1, `go-systemd/v22` v22.5.0 | scheduler | `NOTICE` | `572b1596…` (both) | CoreOS attribution, 2018 |
| `sigs.k8s.io/randfill` v1.0.0 | all three | `NOTICE` | `69b2d8ca…` | CNCF CLA section 7 note listing contributors marked "Submitted on behalf of a third-party" |

"In" names the binaries whose build information lists the module. Placement and
scheduler come from this record, and `daprd` is the patched #30 binary.

### Other unrecognized files

| Module | File | Observation |
| --- | --- | --- |
| `aws/aws-sdk-go-v2`, `aws/aws-msk-iam-sasl-signer-go` | `.github/workflows/license-check.yml` | A ScanCode CI workflow, not a license text |
| `grpc-ecosystem/grpc-gateway/v2` v2.30.0 | `protoc-gen-openapiv3/internal/genopenapi/testdata/license_missing_name.prototext` | A test fixture declaring `identifier: "Apache-2.0"`. It sits under `testdata` |
| `jackc/pgx/v5` v5.9.2 | `pgproto3/notice_response.go` | Go source for the PostgreSQL NoticeResponse message. Syft matched it by file name |
| `k8s.io/kube-openapi` `c8a335a9a2ff` | `pkg/validation/spec/license_test.go` | A Go test file with an Apache-2.0 header |
| `modernc.org/memory` v1.11.0 | `LICENSE-LOGO` | One line: a Wikimedia Commons URL for the logo image. The logo's license was not checked |

### Modules with no license in #30

| Module | Finding |
| --- | --- |
| `github.com/dapr/dapr` | The main module of the patched build. Placement and scheduler resolve it as Apache-2.0 |
| `twmb/pulsar-client-go` `90eefc81f70a` | The proxy zip has an Apache-2.0 `LICENSE` and the `NOTICE` above. The proxy `.info` gives origin `github.com/twmb/pulsar-client-go` at `90eefc81f70acefb…`. That repository now returns 404 on the GitHub site and API, so this record found no upstream copy other than the proxy zip |
| `otelgrpc` v0.60.0 | The proxy zip has an Apache-2.0 `LICENSE`. With remote lookup enabled, the scheduler scan resolves it |
| `dubbogo/triple` v1.1.8 | Below |

The proxy zip for `dubbogo/triple` v1.1.8 has no root license file. Its tag commit is
`339553a8`, dated 2022-03-16. Upstream added an Apache-2.0 `LICENSE` in `e6e592d0`
("add apache licence") on 2022-09-26. That commit is not an ancestor of the tag. Stable
tags v1.1.9, v1.2.0 and v1.2.1 contain a root `LICENSE` with the same blob.

In the v1.1.8 zip, 5 of 14 `.go` files have no license or copyright line in their first
30 lines: `pkg/common/{codec,error}.go` and `pkg/tracing/{client_interceptor,jaeger,server_interceptor}.go`.

The #30 build links only `pkg/common/constant`, whose `constant.go` (`2666364e…`) has an
ASF Apache-2.0 header. The import path runs `bindings_dubbo` → `components-contrib`
`bindings/dubbo` → `dubbo-go/v3/config`.

Moving to a later triple tag would change the dependency graph. Compatibility of that
change is untested.

### Review-flagged licenses

| Module | Evidence |
| --- | --- |
| `modernc.org/libc` v1.66.10 | The GPL-2.0 text is at `testdata/nsz.repo.hu/libc-test/src/math/crlibm/COPYING` (`dcc100d4…`). The Go tool ignores directories named `testdata` when it builds packages, and this was not checked further at file level in the binary. The module's `LICENSE` and `LICENSE-GO` are BSD-3-Clause texts |
| `eclipse/paho.mqtt.golang` v1.5.1 | `LICENSE` (`e2bcf985…`) cites EPL-2.0 and EDL-1.0. `epl-v20` and `edl-v10` are both present, and `NOTICE.md` gives `EPL-2.0 or BSD-3-Clause`. Syft recorded only EPL-2.0 |
| `modelcontextprotocol/go-sdk` v1.6.0 | `LICENSE` (`af679003…`) describes a transition from MIT to Apache-2.0. Documentation contributions, excluding specifications, are CC-BY-4.0. The file contains the Apache-2.0, MIT and CC-BY-4.0 texts |
| MPL-2.0 modules | 15 in `daprd` (#30), including HashiCorp `vault/api`, `go-sql-driver/mysql` and `filepath-securejoin`. Placement adds three more, listed above. They were not re-triaged here |

## Gaps and items for independent review

- No license or legal review has taken place. Whether any NOTICE, offer or attribution
  text must ship with a distribution is open.
- The registry lookups above found no upstream image signature, attestation or SBOM.
  Independent publisher verification remains open.
- Cosign was verified only by itself. Syft's signature was checked with that cosign.
- The upstream Pulsar fork returned 404 during review. The verified proxy archive
  remains accessible. Establish a durable source and rebuild path before selection.
- The `memory` logo license, the FOSSA results and the Debian `copyright` texts were not
  examined in detail.
- The Go `testdata` exclusion is a toolchain fact. It was not confirmed by file-level
  analysis of the binary.
- Only flagged modules were fetched from source. Modules with recognized licenses were
  not re-checked against exact source.
