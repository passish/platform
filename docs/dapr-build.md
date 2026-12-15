# Dapr build isolation for V002

**Status:** experimental investigation for V002 under [ADR 0024](adr/0024-dependency-freedom.md)
and [issue #10](https://github.com/passish/platform/issues/10). Recorded 2026-12-15.
Nothing here is adopted, validated as acceptance or approved for distribution. This
is a technical record, not legal advice.

The [Linux follow-up](dapr-linux.md) executed the rebuilt binary. The original smoke test below covers macOS.

## Review disposition

[PR #28](https://github.com/passish/platform/pull/28) records an opt-in experiment.
Continue isolated verification only. The stock runtime remains blocked under
[ADR 0024](adr/0024-dependency-freedom.md). A maintained downstream build, product
integration and distribution all require a separate decision. The [original V002
results](dapr-v002.md) used different artifacts and cannot establish recovery on
the patched Linux build.

The review independently downloaded the [official archive](https://github.com/dapr/dapr/releases/tag/v1.19.3),
checked its published SHA-256, extracted the binary without running it and matched
its hash and embedded dependency list against the [saved results](https://github.com/passish/platform/tree/fc65ceeb295fcfffe772410542f65173c82c91b7/experiments/v002-build/results).
The patched results and native smoke records were inspected without independently
rebuilding the patched artifact.

The Linux build record lists 317 module/version pairs including replacement
selectors. It differs from the static 316-entry module graph because the graph
includes the root module and the binary list includes both sides of two
[Go replacements](https://github.com/dapr/dapr/blob/v1.19.3/go.mod). Comparing
the binary list with the [original license metadata](evidence/v002-image-inventory.json)
matched 313 pairs with non-empty lookup results. Two unmatched pairs are
superseded Pulsar and OpenTelemetry versions. The selected Pulsar fork and
dubbogo/triple require the manual follow-up described in the [image review](dapr-v002.md#independent-dependency-review).
This cross-check does not establish license compatibility or cover the new image.

## Question

A Syft scan of the linux/arm64 `daprd` 1.19.3 artifact found
`github.com/aavaz-ai/pii-scrubber` at `v0.0.0-20220812094047-3fa450ab6973`. ADR 0024
requires an OSI-approved license for every foundational artifact. This record asks
two questions. Is there a verifiable license grant? If not, can a reproducible,
isolated Dapr v1.19.3 build exclude the module and keep Workflow working?

## License grant: none found

Inspected on 2026-12-15 through the GitHub API at the pinned commit
`3fa450ab697374f26c7af78ffc6ebc79f2374d04`:

- The tree has no LICENSE, COPYING or NOTICE file.
- None of the 22 files in the tree, including `README.md`, `go.mod` and all
  sources, examples and tests, contains license, copyright or SPDX text.
- The GitHub license field is empty and the last push was on 2022-08-12.
- Upstream issue 4, "pii-scrubber lacking a license", is open with no comments or
  response.

Without a grant, the default is that all rights are reserved. Any `daprd` artifact
that contains this module fails the ADR 0024 license condition until a grant is
verified. This applies to the official release artifacts, which do contain it
(see below). Outreach to the author was out of scope and was not attempted.

## Supported upstream options: none

At Dapr v1.19.3 (`e2d5bfdff0ae1fc04be0ec72a96a195b6564dc70`):

- `pkg/api/universal/conversation.go` has no build constraint and imports the module
  directly for prompt and response scrubbing. No other dapr file imports it.
- `cmd/daprd` must be built with `stablecomponents` or `allcomponents`. Otherwise
  `cmd/daprd/components` panics at init. Per-component tags such as
  `nameresolution_sqlite` select components, not APIs.
- The Conversation components are `allcomponents`-only, so `stablecomponents`
  registers none. The API and its scrubber are still linked.
- Upstream `master` still requires the module on 2026-12-15. The only related open
  Dapr issue (11235) concerns panics, not licensing.
- The official release artifact `daprd_linux_arm64-stablecomponents.tar.gz` has
  SHA-256 `a209b7ff…5aeb`, which matches the published checksum. Its embedded
  module list contains the module.

The only API-level precedent is `subtlecrypto`. Its stub file, `!subtlecrypto`,
returns `messages.ErrAPIUnimplemented`. The experiment follows that pattern.

## Experimental build

Inputs: Dapr tag `v1.19.3` at the commit above, toolchain `go1.26.11` (the `go`
directive of Dapr's `go.mod`), `CGO_ENABLED=0`, `-trimpath`, and the module sums in
Dapr's `go.sum`. The smoke client uses `dapr==1.19.1`, `grpcio==1.86.0` and
`protobuf==7.36.2`. The scripts, the 62-line patch and the sanitized results are in
`experiments/v002-build/` in this repository.

The patch adds the opt-in tag `noconversation`. With the tag, `conversation.go` and
its test are excluded. A stub file defines `ConverseAlpha1` and `ConverseAlpha2` to
return `ERR_API_UNIMPLEMENTED`. The Conversation API is removed entirely, not
weakened. No prompt is forwarded, so no PII scrubbing is bypassed. Every other
endpoint, including Workflow, compiles unchanged.

## Workspace safety

The [reproduction guide](https://github.com/passish/platform/tree/29357ac986e89ba33d2eefa41d0d39c65b16e8b3/experiments/v002-build)
requires a fresh work directory for the build and separate new results directories.
The scripts refuse to reuse a checkout. The reviewer reran all 19 refusal cases
and confirmed both the tracked and untracked files and the checkout status stayed
unchanged. Applying the revised patch to the pinned upstream files produced the
same source tree as the original patch. This check covers patch equivalence, not
an independent binary rebuild.

## Results

| Check | Result |
| --- | --- |
| Static graph, `stablecomponents` vs `stablecomponents,noconversation` | 319 vs 316 modules; removed only `pii-scrubber`, its dependency `anshal21/go-worker` and `gage-technologies/mistral-go` |
| Local baseline vs official stablecomponents artifact, embedded module lists | Identical |
| Module in build info: local baseline, official artifact | Present (69 raw byte occurrences each) |
| Module in build info: noconversation linux/arm64 and darwin/arm64, placement, scheduler | Absent, 0 raw byte occurrences |
| Rebuild of noconversation linux/arm64 with `-a`, offline | Bit-identical, SHA-256 `5fd7cd9b…ef65` |
| Workflow smoke on darwin/arm64, sqlite actor state | Instance `COMPLETED`, output `{"input": 21, "doubled": 42}` |
| Persistence after daprd restart | Same instance still `COMPLETED` with the same output |
| Conversation HTTP alpha1 and alpha2 | HTTP 501 `ERR_API_UNIMPLEMENTED` |
| Conversation gRPC `ConverseAlpha1` and `ConverseAlpha2` | `UNIMPLEMENTED` |
| Socket snapshot of the started processes | 26 sockets, all loopback |

The final configuration ran three consecutive times, and all checks passed each
time. Some runs logged one `Scheduler stream disconnected ... context canceled`
error when the test deliberately stopped `daprd`. No other error or fatal line was
logged.

The first smoke run used default settings, and `daprd` opened UDP `*:5353`. That is
mDNS, the default name resolution in standalone mode, and it announces on the local
network. The recorded run replaces it with the upstream `nameresolution_sqlite` tag
and a local resolver configuration. Only the host smoke binary uses that tag. Any
isolated self-hosted deployment must configure name resolution explicitly.

One intermediate run used a binary built without that tag. `daprd` logged
`CREATE_COMPONENT_FAILURE ... couldn't find name resolver sqlite/v1`, kept serving
and completed the workflow. So a misconfigured resolver does not stop startup.
Deployment checks must treat that log line as a failure.

## Trade-offs

- The build is a locally patched Dapr. Each release needs the patch reapplied and
  the checks rerun. This is maintenance in the direction of a fork, which the
  experiment does not create or adopt.
- Apache-2.0 section 4 requires prominent notices of changes in modified files. The
  stub carries one. Distributing the build would also need a notice in
  `conversation.go` and a NOTICE review.
- The Conversation API becomes unavailable, not silently disabled. Callers get an
  explicit 501 or `Unimplemented`.
- The patch excludes the original Conversation tests along with the implementation.
  Run applicable upstream tests and independent endpoint rejection tests on every build.

## Gaps

- The module cross-check is partial. Full license review, NOTICE obligations and
  image inventories remain open. No Syft or license scan of the new
  binary was run.
- The linux/arm64 binary was built and inspected but not executed. The smoke test ran
  the darwin/arm64 build of the same patched source. Kubernetes, containers, mTLS and
  multiple workers were not tested.
- Egress was not blocked. A loopback-only socket snapshot cannot show that no
  outbound attempt occurred.
- The smoke test is a readiness check: one workflow, one activity and one restart. It
  is not V002 fault-injection evidence.
- Reproducibility was tested with one rebuild on one host.

## Next steps

1. Keep the patch experimental. Compare maintenance, support and rollback costs
   against waiting for upstream or testing the other eligible engines.
2. With authorization, raise upstream either a build tag for the Conversation API or
   replacement of the dependency with unresolved terms. Track pii-scrubber issue 4.
3. Before any further V002 trial on this build, run a full license and BOM scan of
   the patched binary. Run it in a container with egress denied, and re-run the PR #27
   scenarios against it.
