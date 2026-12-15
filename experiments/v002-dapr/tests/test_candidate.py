"""Candidate harness helpers: capture classification and fail-closed image identity."""

import pytest
import run


@pytest.mark.parametrize(
    ("line", "dst"),
    [
        ("11:00:00.1 eth0 Out IP 10.89.0.5.40000 > 192.0.2.10.443: Flags [S]", "192.0.2.10"),
        ("11:00:00.1 eth0 In  IP 10.89.0.2.8080 > 10.89.0.5.40000: Flags [S.]", "10.89.0.5"),
        ("11:00:00.1 eth0 Out IP 10.89.0.5 > 192.0.2.10: ICMP echo request", "192.0.2.10"),
        ("11:00:00.1 eth0 Out ARP, Request who-has 10.89.0.1", ""),
    ],
)
def test_destination_parsing(line: str, dst: str) -> None:
    assert run._dst(line) == dst


def test_verify_images_fails_closed_on_mismatch(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(run, "podman", lambda *a, **k: "aaa" if "app" in a[2] else "bbb")
    monkeypatch.setattr(run, "EXPECT", {"app": "aaa", "daprd": "ccc"})
    monkeypatch.setitem(run.IMAGES, "daprd", "localhost/daprd:x")
    with pytest.raises(SystemExit, match="daprd image ID"):
        run.verify_images("localhost/app:y")


def test_verify_images_returns_ids_when_matching(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(run, "podman", lambda *a, **k: "aaa" if "app" in a[2] else "bbb")
    monkeypatch.setattr(run, "EXPECT", {"app": "aaa", "daprd": "bbb"})
    monkeypatch.setitem(run.IMAGES, "daprd", "localhost/daprd:x")
    assert run.verify_images("localhost/app:y") == {"app": "aaa", "daprd": "bbb"}


def test_image_id_prefix_is_normalised() -> None:
    assert run._image_id("sha256:abc") == "abc"
