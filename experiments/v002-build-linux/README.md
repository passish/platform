# V002 patched daprd on Linux: BOM, licenses and disconnected trial

**Experimental. Not adopted, not published, not for deployment.** Findings are in
[docs/dapr-linux.md](../../docs/dapr-linux.md). This builds on
[`experiments/v002-build`](../v002-build/README.md) (patch and path guards) and the merged
[`experiments/v002-dapr`](../v002-dapr/README.md) harness. Neither is modified.

| File | Purpose |
| --- | --- |
| `build.sh WORKDIR` | New `WORKDIR` only. Builds the patched linux/arm64 `daprd` at `-p=2` and packages it into the `FROM scratch` image `localhost/v002build-daprd:1.19.3-noconversation-<sha12>`. Builds `localhost/v002build-app:<commit>` from the committed `experiments/v002-dapr` source. Writes offline Syft SPDX and Syft JSON BOMs. Checks free space before every stage |
| `daprd.Containerfile` | Image definition: only `/daprd` and Dapr's Apache-2.0 `LICENSE`, running as UID 65532 |
| `licenses.py` | Summarizes a Syft JSON BOM: license IDs per module and flags (`none`, `unrecognized`, `review`) |
| `run_linux.py` | Runs the merged #27 harness unchanged with the `daprd` and app images overridden, a fresh `.stage/` directory as its root, and two extra scenarios (`daprd-identity`, `conversation-disabled`) |
| `evidence/` | Sanitized SPDX BOMs, license summaries, build record and run `r12151103f5da` |

## Reproduce

For the recorded trial use a fresh detached checkout of
`c6d2f0cd44d268ea1cb15f3fbcce6818f99bfa1f`. Its harness tree is identical to
`cc93d94`. The scripts read the local harness and build the app from that checkout.
Later revisions include the settlement changes and give a different experiment.
Use a clean image store for reproduction. Existing app tags can be reused by the
script without checking their contents.

Needs git, Go (fetches `go1.26.11`), Podman with the #27 base images already staged,
and a verified Syft binary. The recorded run used Syft 1.57.2, whose release checksum was
verified; its signature was not. Run it only in an agreed slot on a shared Podman machine.

```sh
WORK=$(mktemp -d)/work
SYFT=/path/to/syft experiments/v002-build-linux/build.sh "$WORK"
uv run --frozen python -I experiments/v002-build-linux/run_linux.py \
  --daprd-image "$(cat "$WORK/out/image-tag")" --app-image "$(cat "$WORK/out/app-image-tag")"
```

Network is used only to clone Dapr, fetch Go modules and install the app image's
hash-locked requirements. The trial runs on an `--internal` Podman network with
`--pull=never`, and teardown is scoped to the run ID. The two local images are kept
until all coordinated trials finish. Remove them later, individually by exact tag, and
only if nothing else uses them. Delete `WORK` and `.stage/` when done.
