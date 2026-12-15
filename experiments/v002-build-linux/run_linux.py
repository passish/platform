"""Run the merged V002 harness (#27) against the locally built noconversation daprd image.

EXPERIMENTAL. This imports ``experiments/v002-dapr/harness/run.py`` unchanged and overrides
only three things at runtime:

* ``IMAGES["daprd"]``: a local ``localhost/v002build-daprd:*`` image built by build.sh;
* the app image: ``localhost/v002build-app:*``, built by build.sh from the merged
  ``experiments/v002-dapr`` source, because the shared app image may carry later code;
* ``ROOT``: a new staging directory under ``.stage/`` that holds read-only copies of the
  merged ``sql/`` and ``components/`` and receives this run's evidence, so nothing is
  written into ``experiments/v002-dapr``;
* two extra scenarios that confirm the override image is the one running and that the
  Conversation API is unavailable inside the disconnected network.

All other images (capture, postgres, placement, scheduler) are used read-only with
``--pull=never``. Resource naming, labels, preflight and run-scoped teardown are the
merged harness's own.

Usage: python3 run_linux.py --daprd-image IMAGE --app-image IMAGE [--only SCENARIO ...]
"""

import argparse
import importlib.util
import json
import shutil
import signal
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType
from typing import Any

HERE = Path(__file__).resolve().parent
MERGED = HERE.parent / "v002-dapr"
IMAGE_REPO = "localhost/v002build-daprd:"
APP_REPO = "localhost/v002build-app:"
EXPECTED_VERSION = "1.19.3-noconversation"


def load_merged_harness() -> ModuleType:
    sys.path.insert(0, str(MERGED / "harness"))  # run.py imports its sibling resources.py
    spec = importlib.util.spec_from_file_location("v002dapr_run", MERGED / "harness" / "run.py")
    if spec is None or spec.loader is None:
        raise SystemExit("cannot load merged harness")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


H = load_merged_harness()

PROBE = """
import json, urllib.request, urllib.error, grpc
from dapr.proto.runtime.v1 import ai_pb2, dapr_pb2_grpc
r = {}
with urllib.request.urlopen("http://127.0.0.1:3500/v1.0/metadata", timeout=10) as m:
    r["runtimeVersion"] = json.load(m).get("runtimeVersion")
for v in ("v1.0-alpha1", "v1.0-alpha2"):
    req = urllib.request.Request(
        f"http://127.0.0.1:3500/{v}/conversation/any/converse",
        data=json.dumps({"inputs": [{"content": "synthetic"}]}).encode(),
        method="POST", headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            r[v] = {"status": resp.status}
    except urllib.error.HTTPError as e:
        r[v] = {"status": e.code, "body": json.loads(e.read().decode())}
with grpc.insecure_channel("127.0.0.1:50001") as ch:
    stub = dapr_pb2_grpc.DaprStub(ch)
    calls = (
        ("ConverseAlpha1", stub.ConverseAlpha1, ai_pb2.ConversationRequest(name="any")),
        ("ConverseAlpha2", stub.ConverseAlpha2, ai_pb2.ConversationRequestAlpha2(name="any")),
    )
    for name, method, request in calls:
        try:
            method(request, timeout=10); r[name] = "OK"
        except grpc.RpcError as e:
            r[name] = e.code().name
print(json.dumps(r))
"""


def probe(env: Any) -> dict[str, Any]:  # noqa: ANN401 - merged harness Env
    return json.loads(H.podman("exec", env.app, "python", "-c", PROBE, timeout=60))


def daprd_identity(env: Any, name: str) -> dict[str, Any]:  # noqa: ANN401
    obs = probe(env)
    image = json.loads(H.podman("inspect", f"{env.pods[-1]}-daprd"))[0]
    obs["container_image"] = image.get("ImageName")
    obs["container_image_id"] = image.get("Image")
    checks = {
        "override_image_running": obs["container_image"] == H.IMAGES["daprd"],
        "patched_runtime_version": obs["runtimeVersion"] == EXPECTED_VERSION,
    }
    return {"observations": obs, "checks": checks}


def conversation_disabled(env: Any, name: str) -> dict[str, Any]:  # noqa: ANN401
    obs = probe(env)
    http = [obs[v] for v in ("v1.0-alpha1", "v1.0-alpha2")]
    grpc_calls = ("ConverseAlpha1", "ConverseAlpha2")
    checks = {
        "http_501": all(r["status"] == 501 for r in http),
        "http_error_code": all(
            r.get("body", {}).get("errorCode") == "ERR_API_UNIMPLEMENTED" for r in http
        ),
        "grpc_unimplemented": all(obs[n] == "UNIMPLEMENTED" for n in grpc_calls),
    }
    return {"observations": obs, "checks": checks}


def new_stage() -> Path:
    stage = HERE / ".stage" / ("s" + datetime.now(UTC).strftime("%Y%m%d%H%M%S"))
    if stage.exists() or stage.is_symlink():
        raise SystemExit(f"refuse: {stage} exists")
    stage.parent.mkdir(exist_ok=True)
    if stage.parent.is_symlink():
        raise SystemExit("refuse: .stage is a symlink")
    stage.mkdir()
    for part in ("sql", "components"):
        shutil.copytree(MERGED / part, stage / part)
    return stage


def main() -> int:
    signal.signal(signal.SIGTERM, H._interrupted)
    signal.signal(signal.SIGINT, H._interrupted)
    scenarios = {"daprd-identity": daprd_identity, "conversation-disabled": conversation_disabled}
    H.SCENARIOS = {**scenarios, **H.SCENARIOS}
    parser = argparse.ArgumentParser()
    parser.add_argument("--daprd-image", required=True)
    parser.add_argument("--app-image", required=True)
    parser.add_argument("--only", nargs="*", choices=list(H.SCENARIOS))
    args = parser.parse_args()
    for image, repo in ((args.daprd_image, IMAGE_REPO), (args.app_image, APP_REPO)):
        if not image.startswith(repo):
            parser.error(f"{image} must be a local {repo}* image")
        if subprocess.run(["podman", "image", "exists", image], check=False).returncode != 0:
            parser.error(f"{image} is not present locally; nothing is pulled")
    H.IMAGES["daprd"] = args.daprd_image
    H.ROOT = new_stage()
    images = {"daprd_image": args.daprd_image, "app_image": args.app_image}
    print(json.dumps({"stage": H.ROOT.name, **images}), flush=True)
    try:
        return H.run(args.only or list(H.SCENARIOS), False, args.app_image)
    except KeyboardInterrupt as stop:
        print(json.dumps({"interrupted": str(stop)}), flush=True)
        return 130


if __name__ == "__main__":
    sys.exit(main())
