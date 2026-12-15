# V002 Dapr build isolation experiment

**Experimental. Not upstream, not adopted, not for deployment.** Findings and
trade-offs are in [docs/dapr-build.md](../../docs/dapr-build.md).

This checks whether Dapr v1.19.3 `daprd` can be built from pinned upstream source
without `github.com/aavaz-ai/pii-scrubber`, which has no license grant, while
Workflow keeps working. The local patch adds an opt-in `noconversation` build tag.
With the tag, both Conversation API versions return the upstream
`ERR_API_UNIMPLEMENTED` error (HTTP 501, gRPC `Unimplemented`). No other endpoint
changes.

| File | Purpose |
| --- | --- |
| `noconversation.patch` | Adds `//go:build !noconversation` to `pkg/api/universal/conversation.go` and its test, plus a stub file |
| `build.sh WORKDIR` | Creates the new `WORKDIR`, clones v1.19.3 fresh, checks the commit, applies the patch and builds with bounded caches inside it |
| `verify.sh WORKDIR RESULTS` | Offline (`GOPROXY=off`) package graph, embedded module lists and raw byte search |
| `smoke.sh WORKDIR RESULTS` | Native loopback placement, scheduler and daprd, then `smoke.py`; stops only its own processes |
| `guard.sh` | Shared path guards (see below) |
| `test-guards.sh` | Offline test of the guards with tracked and untracked sentinel files |
| `smoke.py` | One workflow plus one activity, Conversation probes and a persistence check after a daprd restart |
| `components/` | Local sqlite actor state store and sqlite name resolution (replaces default mDNS) |
| `requirements.txt` | Smoke client pins |
| `results/` | Sanitized output of the recorded run |

## Path safety

The scripts never reset, clean, overwrite or delete anything they did not create:

- `build.sh` refuses an existing `WORKDIR`, including a symlink (dangling or not),
  a symlinked parent or a missing parent. It creates `WORKDIR` itself, writes the
  marker `.v002-build-owned` and clones a fresh checkout. There is no reuse,
  `git reset` or `git clean`.
- `verify.sh` and `smoke.sh` accept only a real directory that carries a real
  marker file, not a symlink. Their `RESULTS` directory must be new in the same
  sense. `smoke.sh` creates a new run directory inside `WORKDIR` for each run.

`./test-guards.sh` runs 19 refusal cases against a synthetic checkout with a
modified tracked file and an untracked file. It then checks that the tree and the
checkout's `git status` are unchanged. A control copy with the guards disabled
fails the test.

## Reproduce

Requirements: Go (any version that can fetch the `go1.26.11` toolchain), git, curl
and uv. At least 22 GiB must be free; `build.sh` aborts below that.
The work directory grows to about 9 GiB.

```sh
SCRATCH=$(mktemp -d) || exit 1
WORK="$SCRATCH/work" # must not exist yet; build.sh creates it
experiments/v002-build/build.sh "$WORK"
experiments/v002-build/verify.sh "$WORK" "$WORK/verify-results"
uv venv "$WORK/venv" --python 3.12
UV_CACHE_DIR="$WORK/uvcache" uv pip install --python "$WORK/venv/bin/python" \
  -r experiments/v002-build/requirements.txt
experiments/v002-build/smoke.sh "$WORK" "$WORK/smoke-results"
# Review, then copy the files you mean to record into results/ yourself.
# Remove only the new scratch directory after checking its contents.
```

Network is needed only for `build.sh` and the venv install. Verification runs with
`GOPROXY=off`. The smoke test binds to `127.0.0.1` only. It does not block egress.
