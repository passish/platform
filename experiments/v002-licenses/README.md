# V002 Dapr license and provenance review evidence

**Experimental. Not adopted, not published and not legal advice.** Findings are in
[docs/dapr-licenses.md](../../docs/dapr-licenses.md). This builds on the #30 record in
[`experiments/v002-build-linux`](../v002-build-linux/README.md), which is unchanged.

| File | Purpose |
| --- | --- |
| `sources.py TARGETS GO_SUM CACHE_DIR` | Downloads each target module zip from `proxy.golang.org` into a new `CACHE_DIR`, compares its Go `h1:` hash with Dapr's `go.sum`, and hashes the listed files. Optionally lists `.go` files with no license or copyright line |
| `targets.json` | The flagged modules and files from #30 and from the placement and scheduler scans |
| `evidence/images.json` | Placement and scheduler image identity, digest checks, binary build info and provenance lookups |
| `evidence/registry/` | ghcr and Docker Hub index manifests and the ghcr linux/arm64 manifests. Each file's SHA-256 is its digest |
| `evidence/{placement,scheduler}.spdx.json` | Syft 1.57.2 SPDX inventories of the staged images |
| `evidence/licenses-{placement,scheduler}.json` | Summaries from the unchanged `experiments/v002-build-linux/licenses.py` |
| `evidence/debian.json` | Debian packages in the image base layers, with copyright file hashes and source links |
| `evidence/sources.json` | `sources.py` output: proxy URLs, zip and `h1` hashes, per-file SHA-256 |
| `evidence/upstream.json` | Triple and pulsar-client-go upstream facts and checked source links |
| `evidence/tools.txt` | Syft and cosign checksum and signature verification |

## Reproduce

Image inspection is read-only. It does not pull, tag, remove or run images. Run it only
when the shared Podman machine has capacity, and keep at least 20 GiB free.

```sh
W=$(mktemp -d)
for r in placement scheduler; do
  podman image inspect docker.io/daprio/$r:1.19.3 --format '{{.Id}} {{.Digest}}'
  podman save --format oci-archive -o "$W/$r.oci.tar" docker.io/daprio/$r:1.19.3
  SYFT_CHECK_FOR_APP_UPDATE=false SYFT_GOLANG_SEARCH_REMOTE_LICENSES=true \
    /path/to/verified/syft scan "oci-archive:$W/$r.oci.tar" \
    --source-name docker.io/daprio/$r --source-version 1.19.3 \
    -o spdx-json="$W/$r.spdx.json" -o syft-json="$W/$r.syft.json"
  python3 -I experiments/v002-build-linux/licenses.py "$W/$r.syft.json" > "$W/licenses-$r.json"
done
curl -fsS -o "$W/go.sum" \
  https://raw.githubusercontent.com/dapr/dapr/e2d5bfdff0ae1fc04be0ec72a96a195b6564dc70/go.sum
uv run --frozen python -I experiments/v002-licenses/sources.py \
  experiments/v002-licenses/targets.json "$W/go.sum" "$W/zips" > "$W/sources.json"
rm -rf "$W"
```

Syft JSON is not committed because its descriptor records the local module cache path.
`sources.py` uses about 30 MB of scratch. The OCI archives use about 34 MB.
