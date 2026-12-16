"""Freeze manifest for #86: what the paired acceptance run is bound to, from one commit.

    python -m p03acceptance.freeze build  --commit COMMIT --out freeze/manifest.json
    python -m p03acceptance.freeze verify --manifest freeze/manifest.json [--tree]

``build`` reads every bound file from the git object store at COMMIT, not from the working
tree, and records its SHA-256 and git blob ID. It recomputes the configuration digests the
way ``p03agent.trial.load_config`` does and checks them against the #85 evidence. It reads
the candidate's interface constants from its syntax tree without importing it, because
importing the candidate changes the process environment.

``verify`` recomputes the manifest digest and, with ``--tree``, checks that the working
tree still holds the bound bytes. A run may start only when both pass.

The manifest also states the scoring and accounting rules for the acceptance run. They are
fixed here, before any fresh case exists and before any outcome is observed.
"""

import argparse
import ast
import hashlib
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[3]
MANIFEST_SCHEMA = "p03-acceptance-freeze/1"
AGENT = "experiments/p03-agent"
EVIDENCE = f"{AGENT}/evidence"

# Path -> role. Every file whose bytes the acceptance run depends on.
BOUND_FILES: dict[str, str] = {
    f"{AGENT}/configs/pydantic-ai-a.json": "configuration A",
    f"{AGENT}/configs/pydantic-ai-b.json": "configuration B",
    f"{AGENT}/configs/scripted.json": "model-free control",
    f"{AGENT}/configs/direct-b.json": "exit path for B (not a compared configuration)",
    f"{AGENT}/prompts/instructions-a-v1.md": "instructions A",
    f"{AGENT}/prompts/instructions-b-v1.md": "instructions B",
    f"{AGENT}/p03agent/candidate.py": (
        "candidate: facts interface text, messages, validator, 400-token cap, clients"
    ),
    f"{AGENT}/p03agent/host.py": "host: public tasks, runner loop, sandbox, host record",
    f"{AGENT}/p03agent/adapter.py": "adapter p03-agent-adapter/1: actions to DOM, facts",
    f"{AGENT}/p03agent/targetproc.py": "calibration target process (replaced, see mapping)",
    f"{AGENT}/p03agent/trial.py": "plan, rotation, seed schedule, trial record",
    f"{AGENT}/p03agent/paths.py": "prototype locations",
    f"{AGENT}/p03agent/preflight.py": "serving fingerprint, weight digests, probes",
    f"{AGENT}/evaluator/bridge.py": "bridge p03-agent-bridge-1",
    f"{AGENT}/evaluator/key-bridge-1.json": "calibration key; schema reference only",
    f"{AGENT}/pyproject.toml": "candidate and host environment",
    f"{AGENT}/uv.lock": "candidate and host lock",
    f"{AGENT}/serving/pyproject.toml": "serving environment",
    f"{AGENT}/serving/uv.lock": "serving lock",
    f"{EVIDENCE}/preflight-20261216.json": "model identity and serving fingerprint",
    f"{EVIDENCE}/paired-instructions-20261216.json": "calibration evidence, A and B",
    f"{EVIDENCE}/framework-direct-20261216.json": "calibration evidence, B and direct",
    "evaluation/p03/evaluator/scoring.py": "#90 account, withheld_gaps, vocabulary",
    "experiments/p03-browser/p03browser/targets.py": "target business rules (subclassed)",
    "experiments/p03-browser/p03browser/server.py": "target pages (unchanged)",
    "experiments/p03-browser/p03browser/host.py": "browser host",
    "experiments/p03-browser/p03browser/browser.py": "Playwright driver",
    "experiments/p03-browser/p03browser/httpdriver.py": "HTTP driver and page parser",
    "experiments/p03-browser/p03browser/procedures.py": "table reader",
    "experiments/p03-browser/p03browser/envelope.py": "DOM stream",
    "experiments/p03-browser/pyproject.toml": "browser environment",
    "experiments/p03-observability/correlation.py": "#84 allowlist",
}
# Directory trees bound as a whole, digested the way trial.source_digest does.
BOUND_TREES = {
    "experiments/p03-runner/python": "#81 runner v2 loop and contract",
}
# Configuration digests recorded by #85 (trial.load_config); the freeze must reproduce them.
EVIDENCE_CONFIG_SHA256 = {
    "scripted": "aeb6cdfc7ffa3008356a3a5a6d3c3bd91bf007668028ff489020f22359093001",
    "pydantic-ai-a": "5fbb9ea9f873e890cba2749a398113d34f64f7155e8a3369e6517a6588322de8",
    "pydantic-ai-b": "719573d95f2138c12119452fbc68bddd4077aef4bb1b67365befd200b98b9686",
    "direct-b": "73c6acef720c56199d2c82d85390bc7c8d9fbff90c49013e1084c4406eabbfca",
}
CANDIDATE_CONSTANTS = ("PROTOCOL", "MAX_OUTPUT_TOKENS", "REQUEST_CAP_S", "PROPERTIES", "ID")
CANDIDATE_TEXTS = ("INTERFACE", "ACTION_ARGS")
CANDIDATE_FUNCTIONS = ("validate_output", "parse_json_object", "messages", "failure_reason")


def canonical(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def git(*args: str) -> bytes:
    done = subprocess.run(  # noqa: S603
        ["git", *args], cwd=REPO, capture_output=True, timeout=30, check=False
    )
    if done.returncode != 0:
        raise LookupError(f"git {' '.join(args[:2])} failed")
    return done.stdout


def show(commit: str, path: str) -> bytes:
    return git("show", f"{commit}:{path}")


def blob_id(data: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(data) + data, usedforsecurity=False).hexdigest()


def tree_digest(files: dict[str, bytes]) -> str:
    """Same construction as ``p03agent.trial.source_digest`` over a mapping of files."""
    h = hashlib.sha256()
    for relative in sorted(files):
        h.update(relative.encode() + b"\0" + files[relative])
    return h.hexdigest()


def tree_files(commit: str, root: str) -> dict[str, bytes]:
    names = git("ls-tree", "-r", "--name-only", commit, "--", root).decode().splitlines()
    suffixes = (".py", ".json", ".md", ".toml")
    skipped = {"evidence", ".venv", "__pycache__"}
    return {
        name.removeprefix(root + "/"): show(commit, name)
        for name in names
        if name.endswith(suffixes) and not skipped & set(name.split("/"))
    }


def config_digest(raw: bytes, instructions: bytes) -> str:
    """``trial.load_config``: SHA-256 of the config bytes, NUL, the instruction text."""
    return sha256(raw + b"\0" + instructions)


def candidate_surface(source: bytes) -> dict[str, Any]:
    """Interface constants and the source of the functions that shape model input/output."""
    tree = ast.parse(source)
    text = source.decode()
    values: dict[str, Any] = {}
    texts: dict[str, str] = {}
    functions: dict[str, str] = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target = node.targets[0]
            name = target.id if isinstance(target, ast.Name) else ""
            if name in CANDIDATE_CONSTANTS and name != "ID":
                values[name] = ast.literal_eval(node.value)
            if name == "ID":
                values[name] = ast.get_source_segment(text, node.value)
            if name in CANDIDATE_TEXTS:
                texts[name] = sha256(canonical(ast.literal_eval(node.value)))
        if isinstance(node, ast.FunctionDef) and node.name in CANDIDATE_FUNCTIONS:
            segment = ast.get_source_segment(text, node) or ""
            functions[node.name] = sha256(segment.encode())
    values["PROPERTIES"] = {k: list(v) for k, v in values["PROPERTIES"].items()}
    return {"constants": values, "text_sha256": texts, "function_sha256": functions}


def model_identity(preflight: dict[str, Any]) -> dict[str, Any]:
    return {
        "description": "Qwen3.5-9B converted to MLX, 4-bit affine, group size 64",
        "weights_sha256": preflight["model_files_sha256"],
        "served_name": "default_model",
        "serving": {
            "mlx_lm": "0.32.2",
            "mlx": "0.32.5",
            "system_fingerprint": preflight["seed_probe"]["system_fingerprint"],
            "args": {
                "max_tokens": 512,
                "chat_template_args": {"enable_thinking": False},
                "prompt_cache_size": 1,
                "host": "127.0.0.1",
            },
            "env": {"HF_HUB_OFFLINE": "1", "HF_HUB_DISABLE_TELEMETRY": "1", "DO_NOT_TRACK": "1"},
            "network": "denied except its own loopback port",
        },
        "provenance_gap": (
            "Upstream source, conversion record and license of the weights are not "
            "established (#85 hand-off item 3). Acceptance results stay unusable beyond "
            "this experiment until they are."
        ),
    }


def scoring_rules() -> dict[str, Any]:
    """Frozen before any fresh case exists. Changes need a new manifest and a new run."""
    return {
        "verdicts": (
            "bridge p03-agent-bridge-1 score_run, unchanged and digest-checked, called once per "
            "run with a single-case key view built from the private key (see mapping)"
        ),
        "key_view": {
            "schema": "key-bridge-1 shape: revision, fixture_revision, provenance, cases, "
            "requested",
            "variant_label": "the case's category, except that every ambiguity case is "
            "labelled 'ambiguous' and no other case may be",
            "provenance": "withheld",
        },
        "completion": "target final snapshot only; claims and runner stop are compared",
        "support": "bridge-1 EVIDENCE table and order_total rule, unchanged",
        "counts": "bridge-1 counts and bridge_counts, unchanged",
        "accounting": {
            "per_configuration": "#90 account over all verdicts of the configuration",
            "per_category": "#90 account over the verdicts of each (configuration, category)",
            "held_out": "#90 withheld_gaps must be empty before any result is called held "
            "out; otherwise every result is reported as not held out",
            "paired": "for each (case, attempt) with both A and B verdicts accepted: equal or "
            "different on status, claim, finding identities, counts; listed per case, never "
            "summed into a score",
            "reconciliation_audit": "operation-level alignment of runner mutations with "
            "target effects; anomalies are listed per run and never change a verdict",
            "measurements": "requests, input and output tokens, request latency, case wall "
            "time, runner actions, interventions; cost unknown unless measured",
        },
        "no_threshold": "No score threshold, no aggregate pass rate, no ranking from "
        "unpaired runs, no promotion on aggregate score",
        "preserve": "Every run, rejection, error, skipped case and late result is kept",
        "repeats": 3,
        "rerun": "none automatic; a rerun after a host failure is a new labelled attempt",
    }


def plan_rules() -> dict[str, Any]:
    return {
        "configurations": ["pydantic-ai-a", "pydantic-ai-b"],
        "control": "scripted (reported separately; not part of the A/B pairing)",
        "repeats": 3,
        "order": "trial.plan_runs rotation: case order shifts by the repeat, configuration "
        "order rotates by (repeat + case index)",
        "seed_schedule": {
            "calibration": "p03-agent-seeds-1",
            "acceptance": "p03-acceptance-seeds-1",
            "seed_base": "int(sha256(f'{schedule}:{repeat}:{product}:{case_key}')[:7], 16)",
            "request_seed": "(seed_base * 1000 + request_index) mod 2**31",
            "note": "Same function as trial.plan_runs with the private case key in place of "
            "the calibration variant name; identical for A and B of one case and repeat",
        },
        "bounds": {
            "max_actions": 30,
            "max_elapsed_ms": 120_000,
            "browser_timeout_ms": 5000,
            "request_cap_s": 60,
            "max_output_tokens": 400,
            "one_at_a_time": "one browser, one candidate, one inference request",
        },
        "public_tasks": "host.public_task unchanged: identical for every case of a product",
    }


def build(commit: str) -> dict[str, Any]:
    full = git("rev-parse", f"{commit}^{{commit}}").decode().strip()
    files: dict[str, Any] = {}
    raw: dict[str, bytes] = {}
    for path, role in sorted(BOUND_FILES.items()):
        data = show(full, path)
        raw[path] = data
        files[path] = {"role": role, "sha256": sha256(data), "git_blob": blob_id(data)}
    trees = {
        root: {"role": role, "source_digest": tree_digest(tree_files(full, root))}
        for root, role in sorted(BOUND_TREES.items())
    }
    configurations: dict[str, Any] = {}
    for path in sorted(p for p in raw if "/configs/" in p):
        config = json.loads(raw[path])
        instructions = b""
        if config.get("instructions_file"):
            instructions = raw[f"{AGENT}/{config['instructions_file']}"]
        digest = config_digest(raw[path], instructions)
        expected = EVIDENCE_CONFIG_SHA256[config["id"]]
        if digest != expected:
            raise ValueError(f"configuration digest drift: {config['id']}")
        configurations[config["id"]] = {
            "file": path,
            "sha256": digest,
            "strategy": config["strategy"],
            "instructions_file": config["instructions_file"],
            "instructions_sha256": sha256(instructions) if instructions else None,
            "model": config["model"],
            "matches_85_evidence": True,
        }
    preflight = json.loads(raw[f"{EVIDENCE}/preflight-20261216.json"])
    key = json.loads(raw[f"{AGENT}/evaluator/key-bridge-1.json"])
    manifest = {
        "schema": MANIFEST_SCHEMA,
        "issue": 86,
        "commit": full,
        "scope": "P03 BC09 O101/O116 V001/V004/V005",
        "frozen_before": "any fresh case, any acceptance run",
        "files": files,
        "trees": trees,
        "configurations": configurations,
        "compared": ["pydantic-ai-a", "pydantic-ai-b"],
        "difference_between_compared": "instruction file only",
        "candidate": {
            "protocol": "p03-agent-candidate/1",
            "facts_interface": "adapter p03-agent-adapter/1 typed facts, at most 8 per "
            "observation; the model never sees page text",
            "validator": "validate_output, first JSON object, no repair, no output retry",
            "surface": candidate_surface(raw[f"{AGENT}/p03agent/candidate.py"]),
        },
        "host": {
            "record": "p03-agent-host-record/1",
            "adapter": "p03-agent-adapter/1",
            "runner": "p03.runner.v2",
            "sandbox": "macOS sandbox-exec profile from host.sandbox_profile; the private "
            "store is added to deny_read (see mapping)",
        },
        "bridge": {
            "version": "p03-agent-bridge-1",
            "verdict_schema": "p03-verdict-2",
            "calibration_key_revision": key["revision"],
            "calibration_key_canonical_sha256": sha256(
                json.dumps(key, sort_keys=True, separators=(",", ":")).encode()
            ),
        },
        "model": model_identity(preflight),
        "environment": {
            "python": "3.15.3",
            "pydantic_ai_slim": "2.80.0",
            "openai": "3.66.0",
            "playwright": "1.65.3",
            "browser": "Chrome Headless Shell 159.0.8154.6",
            "inference": {"temperature": 0.7, "top_p": 0.8, "top_k": 20},
        },
        "plan": plan_rules(),
        "scoring": scoring_rules(),
        "known_gaps": [
            "The #85 trials ran at 6114ee3 and 80b6be3. The candidate at this commit has the "
            "later failure-label fix and banner opt-out, and was not run on a real browser.",
            "Weights license and provenance are not established.",
            "Reconciliation reads recorder counts; the products have no operation-ID query.",
            "Relabel pages are outside adapter-1's fixed labels; see the acceptance page.",
        ],
    }
    manifest["manifest_sha256"] = sha256(canonical(manifest))
    return manifest


def manifest_problems(manifest: dict[str, Any], *, tree: bool) -> list[str]:
    problems = []
    body = {k: v for k, v in manifest.items() if k != "manifest_sha256"}
    if sha256(canonical(body)) != manifest.get("manifest_sha256"):
        problems.append("manifest_digest")
    if not tree:
        return problems
    for path, entry in manifest["files"].items():
        local = REPO / path
        if not local.is_file() or sha256(local.read_bytes()) != entry["sha256"]:
            problems.append(f"drift:{path}")
    for root, entry in manifest["trees"].items():
        base = REPO / root
        files = {
            p.relative_to(base).as_posix(): p.read_bytes()
            for p in base.rglob("*")
            if p.is_file()
            and p.suffix in (".py", ".json", ".md", ".toml")
            and not {"evidence", ".venv", "__pycache__"} & set(p.relative_to(base).parts)
        }
        if tree_digest(files) != entry["source_digest"]:
            problems.append(f"drift:{root}")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    b = sub.add_parser("build")
    b.add_argument("--commit", required=True)
    b.add_argument("--out", type=Path, required=True)
    v = sub.add_parser("verify")
    v.add_argument("--manifest", type=Path, required=True)
    v.add_argument("--tree", action="store_true")
    args = parser.parse_args(argv)
    if args.command == "build":
        manifest = build(args.commit)
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(manifest, indent=1, sort_keys=True) + "\n")
        print(manifest["manifest_sha256"])
        return 0
    problems = manifest_problems(json.loads(args.manifest.read_text()), tree=args.tree)
    print(json.dumps({"problems": problems}))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
