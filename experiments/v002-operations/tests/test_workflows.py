import pytest
from v002ops.workflows import VARIANTS, prepare_activity


def test_v1_always_uses_original_activity() -> None:
    assert prepare_activity("v1", patched=False) == "effect"
    assert prepare_activity("v1", patched=True) == "effect"


def test_v2_keeps_original_branch_for_unpatched_histories() -> None:
    assert prepare_activity("v2", patched=False) == "effect"
    assert prepare_activity("v2", patched=True) == "effect_v2"


def test_unsafe_variant_drops_original_branch() -> None:
    assert prepare_activity("v2unsafe", patched=False) == "effect_v2"


def test_unknown_variant_is_rejected() -> None:
    with pytest.raises(ValueError):
        prepare_activity("v3", patched=True)


def test_declared_variants_are_routable() -> None:
    for variant in VARIANTS:
        assert prepare_activity(variant, patched=False) in {"effect", "effect_v2"}
