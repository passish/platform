"""Offline tests of fail-closed teardown with a fake container engine (no Podman used)."""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import ops
import ownership
import pytest
from ownership import KIND_LABEL, RUN_LABEL, Ledger, Refused

RUN = "r12151500abcd"


class FakePodman:
    """Tiny in-memory model of the podman commands the ownership module uses."""

    def __init__(self) -> None:
        self.containers: dict[str, dict[str, Any]] = {}
        self.networks: dict[str, dict[str, Any]] = {}
        self.volumes: dict[str, dict[str, Any]] = {}
        self.calls: list[list[str]] = []
        self.fail: list[tuple[str, ...]] = []  # command prefixes that return rc 125

    # fixtures
    def add_container(
        self,
        cid: str,
        name: str,
        labels: dict[str, str],
        vols: Sequence[str] = (),
        nets: Sequence[str] = (),
    ) -> None:
        self.containers[cid] = {
            "Id": cid,
            "Name": name,
            "Config": {"Labels": labels},
            "Mounts": [{"Type": "volume", "Name": v} for v in vols],
            "nets": list(nets),
        }

    def add_network(self, nid: str, name: str, labels: dict[str, str]) -> None:
        self.networks[nid] = {"id": nid, "name": name, "labels": labels}

    def add_volume(self, name: str, labels: dict[str, str]) -> None:
        self.volumes[name] = {"Name": name, "Labels": labels}

    # engine
    def _find(self, store: dict[str, dict[str, Any]], ref: str) -> str | None:
        for key, obj in store.items():
            if ref == key or key.startswith(ref) or ref == ownership._name(obj):
                return key
        return None

    def run(self, args: Sequence[str], timeout: float = 120) -> tuple[int, str, str]:
        a = list(args)
        self.calls.append(a)
        if any(tuple(a[: len(p)]) == p for p in self.fail):
            return 125, "", "injected failure"
        assert a[0] == "podman"
        stores = {"container": self.containers, "network": self.networks, "volume": self.volumes}
        if a[1] in stores and a[2] == "exists":
            return (0 if self._find(stores[a[1]], a[3]) else 1), "", ""
        if a[1] in stores and a[2] == "inspect":
            key = self._find(stores[a[1]], a[3])
            return (0, json.dumps([stores[a[1]][key]]), "") if key else (125, "", "no such")
        if a[1] == "ps":
            flt = a[a.index("--filter") + 1]
            kind, _, value = flt.partition("=")
            out = []
            for cid, c in self.containers.items():
                labels = c["Config"]["Labels"]
                if kind == "label":
                    k, _, v = value.partition("=")
                    hit = labels.get(k) == v
                elif kind == "volume":
                    hit = any(m["Name"] == value for m in c["Mounts"])
                else:  # network
                    hit = value in c["nets"]
                if hit:
                    out.append(cid)
            return 0, "\n".join(out), ""
        if a[1:3] == ["volume", "ls"]:
            k, _, v = a[a.index("--filter") + 1].removeprefix("label=").partition("=")
            return 0, "\n".join(n for n, o in self.volumes.items() if o["Labels"].get(k) == v), ""
        if a[1] == "stop":
            return (0, "", "") if a[-1] in self.containers else (125, "", "no such")
        if a[1] == "rm":
            assert "-f" not in a and "--force" not in a
            return (0, "", "") if self.containers.pop(a[-1], None) else (125, "", "no such")
        if a[1:3] in (["volume", "rm"], ["network", "rm"]):
            assert "-f" not in a and "--force" not in a
            store = stores[a[1]]
            return (0, "", "") if store.pop(a[3], None) else (125, "", "no such")
        raise AssertionError(f"unexpected command {a}")

    def deletions(self) -> list[list[str]]:
        return [c for c in self.calls if c[1] in ("stop", "rm") or c[2:3] == ["rm"]]


@pytest.fixture
def n(tmp_path: Path) -> ownership.Names:
    return ownership.names(RUN, tmp_path)


def create_run(fake: FakePodman, n: ownership.Names, ca: bool = True) -> Ledger:
    """Simulate a fully created run: preflight, network, kind node, volume, kubeconfig, CA."""
    ledger = ownership.preflight(fake, n)
    fake.add_network("net" + "1" * 61, n.network, {RUN_LABEL: RUN})
    ownership.record_network(fake, n, ledger)
    ledger.kind_attempted = True
    fake.add_volume("vol-own", {KIND_LABEL: n.cluster})
    fake.add_container(
        "c" + "a" * 63, n.node, {KIND_LABEL: n.cluster}, vols=["vol-own"], nets=["net" + "1" * 61]
    )
    ownership.record_cluster(fake, n, ledger)
    n.kubeconfig.write_text("synthetic")
    if ca:
        d = n.run_dir / "ca" / "ca1"
        d.mkdir(parents=True)
        for f in ("ca.crt", "ca.key", "issuer.key"):
            (d / f).write_text("synthetic")
        ledger.ca_dirs.append("ca1")
        ledger.save(n)
    return ledger


def test_happy_path_removes_exactly_the_recorded_resources(n: ownership.Names) -> None:
    fake = FakePodman()
    fake.add_container("f" * 64, "someone-else", {"app": "x"}, vols=["shared"])
    fake.add_volume("shared", {})
    fake.add_network("n" * 64, "shared-net", {})
    create_run(fake, n)
    report = ownership.teardown(fake, n)
    assert report.clean, report.as_dict()
    assert set(fake.containers) == {"f" * 64}
    assert set(fake.volumes) == {"shared"}
    assert set(fake.networks) == {"n" * 64}
    assert not n.kubeconfig.exists()
    assert not (n.run_dir / "ca" / "ca1").exists()


def test_preflight_refuses_foreign_resources_with_the_same_names(n: ownership.Names) -> None:
    for setup in (
        lambda f: f.add_network("x" * 64, n.network, {}),
        lambda f: f.add_container("y" * 64, n.node, {}),
        lambda f: f.add_container("z" * 64, "other", {KIND_LABEL: n.cluster}),
        lambda f: f.add_volume("v", {KIND_LABEL: n.cluster}),
    ):
        fake = FakePodman()
        setup(fake)
        with pytest.raises(Refused, match="collision"):
            ownership.preflight(fake, n)
        assert not n.ledger_path.exists()
        assert not fake.deletions()


def test_preflight_fails_closed_when_listing_fails(n: ownership.Names) -> None:
    fake = FakePodman()
    fake.fail.append(("podman", "network", "exists"))
    with pytest.raises(Refused, match="cannot list"):
        ownership.preflight(fake, n)
    assert not n.ledger_path.exists()


def test_replacement_with_same_name_and_label_is_never_adopted(n: ownership.Names) -> None:
    fake = FakePodman()
    create_run(fake, n)
    original = next(iter(fake.containers))
    replacement = fake.containers.pop(original) | {"Id": "d" * 64}
    fake.containers["d" * 64] = replacement
    report = ownership.teardown(fake, n)
    assert not report.clean and report.manual
    assert "d" * 64 in fake.containers  # untouched
    assert not fake.deletions()
    assert n.network in [o["name"] for o in fake.networks.values()]  # nothing else removed


def test_capture_happens_once(n: ownership.Names) -> None:
    fake = FakePodman()
    ledger = create_run(fake, n)
    with pytest.raises(Refused, match="once"):
        ownership.record_cluster(fake, n, ledger)


def test_partial_create_without_capture_refuses_labelled_node(n: ownership.Names) -> None:
    fake = FakePodman()
    ledger = ownership.preflight(fake, n)
    fake.add_network("net" + "2" * 61, n.network, {RUN_LABEL: RUN})
    ownership.record_network(fake, n, ledger)
    ledger.kind_attempted = True
    ledger.save(n)
    # killed after `kind create` made the node but before the capture
    fake.add_container("e" * 64, n.node, {KIND_LABEL: n.cluster}, nets=["net" + "2" * 61])
    report = ownership.teardown(fake, n)
    assert not report.clean and report.manual
    assert "e" * 64 in fake.containers and fake.networks
    assert not fake.deletions()


def test_partial_create_with_network_only_is_cleaned(n: ownership.Names) -> None:
    fake = FakePodman()
    ledger = ownership.preflight(fake, n)
    fake.add_network("net" + "3" * 61, n.network, {RUN_LABEL: RUN})
    ownership.record_network(fake, n, ledger)
    report = ownership.teardown(fake, n)
    assert report.clean, report.as_dict()
    assert not fake.networks


def test_failed_setup_before_anything_created_is_clean(n: ownership.Names) -> None:
    fake = FakePodman()
    ownership.preflight(fake, n)
    report = ownership.teardown(fake, n)
    assert report.clean and not fake.deletions()


def test_listing_failure_during_teardown_deletes_nothing(n: ownership.Names) -> None:
    fake = FakePodman()
    create_run(fake, n)
    fake.fail.append(("podman", "ps"))
    report = ownership.teardown(fake, n)
    assert not report.clean and report.manual
    assert not fake.deletions()


def test_network_with_foreign_dependent_is_kept(n: ownership.Names) -> None:
    fake = FakePodman()
    create_run(fake, n)
    fake.add_container("b" * 64, "foreign", {}, nets=["net" + "1" * 61])
    report = ownership.teardown(fake, n)
    assert not report.clean
    assert "net" + "1" * 61 in fake.networks
    assert "b" * 64 in fake.containers


def test_volume_used_by_foreign_container_or_relabelled_is_kept(n: ownership.Names) -> None:
    fake = FakePodman()
    create_run(fake, n)
    fake.add_container("b" * 64, "foreign", {}, vols=["vol-own"])
    report = ownership.teardown(fake, n)
    assert not report.clean and "vol-own" in fake.volumes


def test_relabelled_volume_is_kept(tmp_path: Path) -> None:
    n = ownership.names(RUN, tmp_path)
    fake = FakePodman()
    create_run(fake, n)
    fake.volumes["vol-own"]["Labels"] = {KIND_LABEL: "someone-else"}
    report = ownership.teardown(fake, n)
    assert not report.clean and "vol-own" in fake.volumes


def test_missing_ledger_refuses_without_listing_or_deleting(n: ownership.Names) -> None:
    fake = FakePodman()
    fake.add_network("x" * 64, n.network, {RUN_LABEL: RUN})
    report = ownership.teardown(fake, n)
    assert not report.clean and report.manual
    assert not fake.calls and fake.networks


def test_verification_listing_failure_is_not_clean(n: ownership.Names) -> None:
    fake = FakePodman()
    create_run(fake, n)
    original_run = fake.run

    def flaky(args: Sequence[str], timeout: float = 120) -> tuple[int, str, str]:
        if list(args[:3]) == ["podman", "volume", "exists"] and not fake.containers:
            return 125, "", "injected"
        return original_run(args, timeout)

    fake.run = flaky  # type: ignore[method-assign]
    report = ownership.teardown(fake, n)
    assert not report.clean and report.unknown


def test_ca_removal_keeps_unrelated_files(n: ownership.Names) -> None:
    fake = FakePodman()
    create_run(fake, n)
    unrelated = n.run_dir / "ca" / "ca1" / "notes.txt"
    unrelated.write_text("keep")
    ownership.teardown(fake, n)
    assert unrelated.read_text() == "keep"
    assert not (n.run_dir / "ca" / "ca1" / "ca.key").exists()


def test_invalid_run_id_is_refused(tmp_path: Path) -> None:
    for bad in ("v002ops", "r1", "../r12151500abcd", "R12151500ABCD"):
        with pytest.raises(Refused):
            ownership.names(bad, tmp_path)


def test_stage_refuses_non_empty_stage_or_existing_app_image(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ops, "STAGE", tmp_path)
    (tmp_path / "partial.tar").write_text("left over")
    with pytest.raises(Refused, match="not empty"):
        ops.stage()
    (tmp_path / "partial.tar").unlink()
    monkeypatch.setattr(ops, "image_exists", lambda image: image == ops.APP_IMAGE)
    with pytest.raises(Refused, match="not rebuilding"):
        ops.stage()
    assert list(tmp_path.iterdir()) == []


def test_run_refuses_partial_or_changed_stage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ops, "STAGE", tmp_path)
    with pytest.raises(Refused, match="no manifest"):
        ops.verify_stage()
    files = {}
    for name in ops.required_files():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(f"synthetic {name}")
        files[name] = ops.sha256(tmp_path / name)
    (tmp_path / "manifest.json").write_text(json.dumps({"files": files}))
    assert ops.verify_stage()["files"] == files
    missing = ops.required_files()[0]
    (tmp_path / missing).unlink()  # a partial stage
    with pytest.raises(Refused, match="missing"):
        ops.verify_stage()
    (tmp_path / missing).write_text(f"synthetic {missing}")
    partial = dict(files)
    partial.pop(missing)  # manifest of a partial stage
    (tmp_path / "manifest.json").write_text(json.dumps({"files": partial}))
    with pytest.raises(Refused, match="missing"):
        ops.verify_stage()
    (tmp_path / "manifest.json").write_text(json.dumps({"files": files}))
    (tmp_path / "images" / "extra.tar").write_text("untracked partial archive")
    with pytest.raises(Refused, match="differ"):
        ops.verify_stage()
    (tmp_path / "images" / "extra.tar").unlink()
    (tmp_path / "helm").write_text("changed")
    with pytest.raises(Refused, match="changed"):
        ops.verify_stage()


def test_exit_status_never_zero_when_cleanup_is_unclean_or_kept() -> None:
    assert ops.final_status(0, {"clean": True}) == (0, "clean")
    assert ops.final_status(2, {"clean": True}) == (2, "clean")
    assert ops.final_status(0, {"clean": False}) == (ops.EXIT_UNCLEAN, "unclean")
    assert ops.final_status(2, {"clean": False}) == (ops.EXIT_UNCLEAN, "unclean")
    assert ops.final_status(0, {"error": "boom"}) == (ops.EXIT_UNCLEAN, "unclean")
    assert ops.final_status(0, {"kept": True, "clean": False}) == (ops.EXIT_KEPT, "kept")
    assert ops.final_status(2, {"kept": True, "clean": False}) == (2, "kept")


def test_cli_has_no_image_removal_and_down_needs_a_run_id() -> None:
    with pytest.raises(SystemExit):
        ops.main(["unstage"])
    with pytest.raises(SystemExit):
        ops.main(["down"])


def test_unrecorded_network_after_failed_record_is_left_and_reported(
    n: ownership.Names,
) -> None:
    fake = FakePodman()
    ledger = ownership.preflight(fake, n)
    fake.add_network("net" + "4" * 61, n.network, {})  # created, but label missing
    with pytest.raises(Refused, match="lacks"):
        ownership.record_network(fake, n, ledger)
    report = ownership.teardown(fake, n)
    assert not report.clean and report.manual
    assert fake.networks and not fake.deletions()


def test_unrecorded_kind_labelled_volume_is_left_and_reported(n: ownership.Names) -> None:
    fake = FakePodman()
    create_run(fake, n)
    fake.add_volume("vol-stray", {KIND_LABEL: n.cluster})
    report = ownership.teardown(fake, n)
    assert not report.clean and report.manual
    assert "vol-stray" in fake.volumes
    assert ["podman", "volume", "rm", "vol-stray"] not in fake.calls


def _prepared(fake: FakePodman, n: ownership.Names) -> Ledger:
    ledger = ownership.preflight(fake, n)
    fake.add_network("net" + "5" * 61, n.network, {RUN_LABEL: RUN})
    ownership.record_network(fake, n, ledger)
    return ledger


def test_create_and_capture_records_the_node(n: ownership.Names) -> None:
    fake = FakePodman()
    ledger = _prepared(fake, n)
    ownership.create_and_capture(
        fake, n, ledger, lambda: fake.add_container("a1" * 32, n.node, {KIND_LABEL: n.cluster})
    )
    assert list(ledger.containers) == ["a1" * 32] and ledger.cluster_captured


def test_create_success_without_node_fails_setup(n: ownership.Names) -> None:
    fake = FakePodman()
    ledger = _prepared(fake, n)
    with pytest.raises(Refused, match="no node"):
        ownership.create_and_capture(fake, n, ledger, lambda: None)


def test_create_success_with_unverifiable_node_fails_setup(n: ownership.Names) -> None:
    fake = FakePodman()
    ledger = _prepared(fake, n)
    with pytest.raises(Refused, match="not this run's node"):
        ownership.create_and_capture(
            fake,
            n,
            ledger,
            lambda: fake.add_container("a2" * 32, "other-name", {KIND_LABEL: n.cluster}),
        )
    assert not ledger.containers
    report = ownership.teardown(fake, n)
    assert not report.clean and "a2" * 32 in fake.containers


def test_failed_create_captures_partial_node_and_keeps_the_error(n: ownership.Names) -> None:
    fake = FakePodman()
    ledger = _prepared(fake, n)

    def create() -> None:
        fake.add_container("a3" * 32, n.node, {KIND_LABEL: n.cluster}, nets=["net" + "5" * 61])
        raise RuntimeError("kind failed")

    with pytest.raises(RuntimeError, match="kind failed"):
        ownership.create_and_capture(fake, n, ledger, create)
    assert "a3" * 32 in ledger.containers
    assert ownership.teardown(fake, n).clean
    assert not fake.containers and not fake.networks


def test_failed_create_with_refused_capture_keeps_original_error(n: ownership.Names) -> None:
    fake = FakePodman()
    ledger = _prepared(fake, n)
    fake.fail.append(("podman", "ps"))

    def create() -> None:
        raise RuntimeError("kind failed")

    with pytest.raises(RuntimeError, match="kind failed"):
        ownership.create_and_capture(fake, n, ledger, create)
