"""Stage 0: checks that load no model. Metadata, serving support, digests and the gate.

    python -m p03compare.stage0 --model-dir DIR --reference-dir DIR --serve-python PY \\
        --out FILE [--digests]

Reads safetensors headers, configuration and template files only; nothing is written to
the model directories. `--digests` also hashes every file (read-only, sequential). The
serving interpreter is asked for the installed `mlx-lm`/`mlx` versions, whether the
model type has a module, and the device's recommended working set; that query
initialises the GPU device but allocates no model memory.
"""

import argparse
import hashlib
import json
import struct
import subprocess
import time
from collections import Counter
from pathlib import Path
from typing import Any

from . import memory

PROBE = """
import importlib.util, json, sys
import mlx.core as mx
from importlib.metadata import version
info = mx.device_info()
print(json.dumps({
    "mlx_lm": version("mlx-lm"), "mlx": version("mlx"),
    "model_module": importlib.util.find_spec("mlx_lm.models." + sys.argv[1]) is not None,
    "device": info.get("device_name"), "architecture": info.get("architecture"),
    "memory_size": info.get("memory_size"),
    "max_recommended_working_set_size": info.get("max_recommended_working_set_size"),
}))
"""
VISION_MARKERS = ("vision_tower", "model.visual", "visual.", "vision_")


def tensor_bytes(model_dir: Path) -> dict[str, float]:
    """Sum tensor sizes from safetensors headers; vision weights are dropped when serving."""
    total = vision = 0
    for path in sorted(model_dir.glob("*.safetensors")):
        with path.open("rb") as f:
            (size,) = struct.unpack("<Q", f.read(8))
            header = json.loads(f.read(size))
        for name, meta in header.items():
            if name == "__metadata__":
                continue
            n = meta["data_offsets"][1] - meta["data_offsets"][0]
            total += n
            if any(m in name for m in VISION_MARKERS):
                vision += n
    return {
        "tensor_gib": round(total / memory.GIB, 3),
        "vision_gib": round(vision / memory.GIB, 3),
        "text_gib": round((total - vision) / memory.GIB, 3),
    }


def quantization(config: dict[str, Any]) -> dict[str, Any]:
    q = config.get("quantization") or config.get("quantization_config") or {}
    overrides = Counter(
        f"{v.get('bits')}bit" for v in q.values() if isinstance(v, dict) and "bits" in v
    )
    return {
        "bits": q.get("bits"),
        "group_size": q.get("group_size"),
        "mode": q.get("mode"),
        "per_layer_overrides": dict(sorted(overrides.items())),
    }


def architecture(config: dict[str, Any]) -> dict[str, Any]:
    text = config.get("text_config", config)
    layer_types = Counter(text.get("layer_types") or [])
    keys = (
        "num_hidden_layers",
        "hidden_size",
        "num_attention_heads",
        "num_key_value_heads",
        "head_dim",
        "full_attention_interval",
        "intermediate_size",
        "num_experts",
        "num_experts_per_tok",
        "moe_intermediate_size",
        "shared_expert_intermediate_size",
        "vocab_size",
        "max_position_embeddings",
    )
    return {
        "model_type": config.get("model_type"),
        "architectures": config.get("architectures"),
        **{k: text.get(k) for k in keys if text.get(k) is not None},
        "layer_types": dict(sorted(layer_types.items())),
        "mixture_of_experts": bool(text.get("num_experts")),
    }


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 24), b""):
            h.update(block)
    return h.hexdigest()


def describe(model_dir: Path, *, digests: bool) -> dict[str, Any]:
    config = json.loads((model_dir / "config.json").read_text())
    files = {p.name: p.stat().st_size for p in sorted(model_dir.iterdir()) if p.is_file()}
    small = ("config.json", "chat_template.jinja", "tokenizer_config.json", "tokenizer.json")
    out: dict[str, Any] = {
        "directory_name": model_dir.name,
        "files": files,
        "license_or_card_present": any(
            n.lower().startswith(("license", "readme", "model_card")) for n in files
        ),
        "architecture": architecture(config),
        "quantization": quantization(config),
        "weights": tensor_bytes(model_dir),
        "sha256": {n: sha256_file(model_dir / n) for n in small if n in files},
    }
    if digests:
        out["sha256"] = {n: sha256_file(model_dir / n) for n in files}
    return out


def serving_probe(serve_python: str, model_type: str) -> dict[str, Any]:
    done = subprocess.run(  # noqa: S603
        [serve_python, "-I", "-c", PROBE, model_type],
        capture_output=True,
        text=True,
        timeout=120,
        env={"PATH": "/usr/bin:/bin", "HF_HUB_OFFLINE": "1", "HF_HUB_DISABLE_TELEMETRY": "1"},
        check=True,
    )
    return json.loads(done.stdout)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model-dir", type=Path, required=True)
    parser.add_argument("--reference-dir", type=Path, required=True)
    parser.add_argument("--serve-python", required=True)
    parser.add_argument("--thresholds", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--digests", action="store_true")
    args = parser.parse_args(argv)
    thresholds = memory.load_thresholds(args.thresholds)
    model = describe(args.model_dir, digests=args.digests)
    reference = describe(args.reference_dir, digests=False)
    serving = serving_probe(args.serve_python, model["architecture"]["model_type"])
    before = memory.sample(set(), thresholds["monitor"]["foreign_inference_rss_mib"])
    working_set_gib = serving["max_recommended_working_set_size"] / memory.GIB
    failures = []
    if not serving["model_module"]:
        failures.append("unsupported_model_type")
    failures += memory.preload_gate(
        before, model["weights"]["text_gib"], working_set_gib, thresholds
    )
    total_gib = serving["memory_size"] / memory.GIB
    result = {
        "schema": "p03-model-comparison-stage0/1",
        "date_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "thresholds_sha256": hashlib.sha256(args.thresholds.read_bytes()).hexdigest(),
        "model": model,
        "reference": reference,
        "serving": serving,
        "resources": before.public(),
        "projection": {
            "memory_gib": round(total_gib, 2),
            "recommended_working_set_gib": round(working_set_gib, 2),
            "required_reclaimable_gib": round(
                model["weights"]["text_gib"] + thresholds["preload"]["reclaimable_headroom_gib"], 2
            ),
            "left_for_everything_else_if_weights_resident_gib": round(
                total_gib - model["weights"]["text_gib"], 2
            ),
            "wired_now_gib": round(before.gib(before.wired), 2),
        },
        "gate": {"passed": not failures, "failures": failures},
    }
    args.out.write_text(json.dumps(result, indent=1, sort_keys=True) + "\n")
    print(json.dumps({"gate": result["gate"], "projection": result["projection"]}, indent=1))
    return 0 if not failures else 2


if __name__ == "__main__":
    raise SystemExit(main())
