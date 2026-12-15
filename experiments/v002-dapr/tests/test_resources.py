"""Regression: cleanup must touch only the exact run's resources and surface failures."""

import json
import subprocess

import pytest
import resources as r

RUN = "r12151200abcd"
OTHER = "r12151100beef"
PFX = f"v002dapr-{RUN}-"


class FakePodman:
    """Minimal in-memory Podman for listing, existence and removal commands."""

    def __init__(self) -> None:
        self.items: list[dict[str, str]] = []
        self.calls: list[list[str]] = []
        self.fail: set[str] = set()

    def add(self, kind: str, name: str, label: str | None, pod: str = "") -> None:
        self.items.append(
            {"kind": kind, "name": name, "label": label or "", "id": f"id-{name}", "pod": pod}
        )

    def names(self, kind: str) -> set[str]:
        return {i["name"] for i in self.items if i["kind"] == kind}

    def __call__(self, args: list[str]) -> subprocess.CompletedProcess[str]:
        self.calls.append(args)
        key = " ".join(args[:2])
        if key in self.fail or args[0] in self.fail:
            return subprocess.CompletedProcess(args, 125, "", f"{key}: injected failure")
        if args[:2] == ["pod", "inspect"]:
            members = [{"Id": i["id"]} for i in self.items if i.get("pod") == args[2]]
            return subprocess.CompletedProcess(args, 0, json.dumps([{"Containers": members}]), "")
        kind = {
            "pod": "pod",
            "ps": "container",
            "volume": "volume",
            "network": "network",
            "rm": "container",
            "container": "container",
        }[args[0]]
        if "--filter" in args:
            want = args[args.index("--filter") + 1].split("=", 1)[1]
            found = [
                i for i in self.items if i["kind"] == kind and f"{r.LABEL}={i['label']}" == want
            ]
            return subprocess.CompletedProcess(
                args, 0, json.dumps([self._json(i) for i in found]), ""
            )
        if "exists" in args:
            hit = args[-1] in self.names(kind)
            return subprocess.CompletedProcess(args, 0 if hit else 1, "", "")
        target = args[-1]
        before = len(self.items)
        self.items = [i for i in self.items if not (i["kind"] == kind and i["id"] == target)]
        if len(self.items) == before:
            return subprocess.CompletedProcess(args, 1, "", "Error: no such object")
        return subprocess.CompletedProcess(args, 0, "", "")

    @staticmethod
    def _json(i: dict[str, str]) -> dict[str, object]:
        labels = {r.LABEL: i["label"]} if i["label"] else {}
        if i["kind"] == "container":
            return {"Id": i["id"], "Names": [i["name"]], "Labels": labels}
        if i["kind"] == "network":
            return {"id": i["id"], "name": i["name"], "labels": labels}
        return {"Id": i["id"], "Name": i["name"], "Labels": labels}


@pytest.fixture
def fake() -> FakePodman:
    f = FakePodman()
    for kind in ("pod", "container", "volume", "network"):
        f.add(kind, f"{PFX}{kind}", RUN)  # owned
        f.add(kind, f"v002dapr-{OTHER}-{kind}", OTHER)  # another run
        f.add(kind, f"v002dapr-legacy-{kind}", "legacy")  # earlier harness style
        f.add(kind, f"{PFX}unlabelled-{kind}", None)  # our prefix, no label
    f.add("container", "user-database", None)  # unrelated
    return f


def test_teardown_removes_only_owned_and_preserves_foreign(fake: FakePodman) -> None:
    report = r.teardown(RUN, fake)
    assert report["ok"], report
    for kind in ("pod", "container", "volume", "network"):
        assert f"{PFX}{kind}" not in fake.names(kind)
        assert f"v002dapr-{OTHER}-{kind}" in fake.names(kind)
        assert f"v002dapr-legacy-{kind}" in fake.names(kind)
        assert f"{PFX}unlabelled-{kind}" in fake.names(kind)
    assert "user-database" in fake.names("container")
    removals = [c for c in fake.calls if "rm" in c]
    assert all(c[-1].startswith(f"id-{PFX}") for c in removals)


def test_label_for_run_with_foreign_name_is_skipped_and_reported(fake: FakePodman) -> None:
    fake.add("container", "someone-elses-db", RUN)
    report = r.teardown(RUN, fake)
    assert not report["ok"]
    assert [s["name"] for s in report["skipped"]] == ["someone-elses-db"]
    assert "someone-elses-db" in fake.names("container")


def test_listing_failure_is_visible_and_removes_nothing(fake: FakePodman) -> None:
    fake.fail.add("volume ls")
    before = list(fake.items)
    report = r.teardown(RUN, fake)
    assert not report["ok"] and "listing volumes failed" in report["errors"][0]
    assert fake.items == before


def test_removal_failure_is_reported(fake: FakePodman) -> None:
    fake.fail.add("volume rm")
    report = r.teardown(RUN, fake)
    assert not report["ok"]
    assert any(e.startswith(f"volume:{PFX}volume") for e in report["errors"])
    assert report["remaining"] == [f"volume:{PFX}volume"]


def test_preflight_fails_closed_without_removing(fake: FakePodman) -> None:
    before = list(fake.items)
    with pytest.raises(r.ResourceError, match="already has labelled resources"):
        r.preflight(RUN, [f"{PFX}net"], fake)
    fresh = "r12151300cafe"
    with pytest.raises(r.ResourceError, match="already exists"):
        fake.add("network", f"v002dapr-{fresh}-net", None)
        r.preflight(fresh, [f"v002dapr-{fresh}-net"], fake)
    with pytest.raises(r.ResourceError, match="outside run prefix"):
        r.preflight("r12151400f00d", ["v002dapr-statedb"], fake)
    assert all(i in fake.items for i in before)
    assert not [c for c in fake.calls if "rm" in c]


@pytest.mark.parametrize(
    "bad", ["", "all", "r1215", "r12151200abcd; rm -rf /", "../r1", "R12151200ABCD"]
)
def test_run_id_is_validated(bad: str) -> None:
    with pytest.raises(r.ResourceError, match="invalid run id"):
        r.name_prefix(bad)
    fake = FakePodman()
    report = r.teardown(bad, fake)
    assert not report["ok"] and "invalid run id" in report["errors"][0]
    assert fake.calls == []


def test_pod_with_foreign_member_is_kept_and_reported(fake: FakePodman) -> None:
    fake.add("container", "intruder", None, pod=f"id-{PFX}pod")
    report = r.teardown(RUN, fake)
    assert not report["ok"]
    assert f"{PFX}pod" in fake.names("pod") and "intruder" in fake.names("container")
    assert any("foreign members" in e for e in report["errors"])


def test_volume_and_network_are_never_force_removed(fake: FakePodman) -> None:
    r.teardown(RUN, fake)
    for call in fake.calls:
        if call[0] in ("volume", "network") and call[1] == "rm":
            assert "-f" not in call
