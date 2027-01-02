"""Tests for the step identity record and its natural-casing validator."""

import pytest

from nucleus.core import identity as identity_module
from nucleus.core.steps import report
from nucleus_check.checks import registered as registered_checks
from nucleus_test.checks import registered as registered_tests

"""Public API of this test module (empty)."""
__all__ = ()


def test_identity_accepts_a_kebab_id_and_a_canonical_name() -> None:
    """An identity keeps its kebab id and its canonical display name."""
    identity = identity_module.Identity(id="caddy", name="Caddy")
    assert identity.id == "caddy"
    assert identity.name == "Caddy"


@pytest.mark.parametrize(
    ("id_value", "name_value"),
    [
        ("Caddy", "Caddy"),
        ("caddy_trust", "Caddy"),
        ("caddy", "Caddy Trust"),
        ("caddy", "nucleus: Caddy"),
        ("caddy", ""),
    ],
)
def test_identity_refuses_a_bad_id_or_name(id_value: str, name_value: str) -> None:
    """An id outside kebab case and a name outside the display grammar are refused."""
    with pytest.raises(identity_module.IdentityError):
        identity_module.Identity(id=id_value, name=name_value)


def test_a_proper_noun_may_be_capitalised_after_the_first_word() -> None:
    """A proper noun or acronym keeps its canonical capitalisation inside a display name."""
    names = ("Jellyfin sync", "macOS settings")
    identities = (
        identity_module.Identity(id="jellyfin-sync", name=names[0]),
        identity_module.Identity(id="macos-settings", name=names[1]),
    )
    assert tuple(identity.name for identity in identities) == names


@pytest.mark.parametrize(
    ("id_value", "name_value"),
    [
        ("post-activation-user-jobs", "post-activation user jobs"),
        ("jellyfin", "Jellyfin"),
        ("ai", "AI"),
        ("gc", "GC"),
        ("caddy", "Caddy"),
        ("nix-artifacts", "Nix artifacts"),
        ("vm", "VM"),
        ("sops", "SOPS"),
        ("nix-tests", "Nix tests"),
        ("powershell-syntax", "PowerShell syntax"),
        ("ai-models", "AI models"),
        ("store-gc", "store GC"),
        ("schema-validation", "schema validation for JSON and YAML"),
    ],
)
def test_validate_name_accepts_natural_sentence_case(
    id_value: str, name_value: str
) -> None:
    """A lower-case display name with canonical proper nouns passes the validator."""
    assert identity_module.Identity(id=id_value, name=name_value).name == name_value


@pytest.mark.parametrize(
    "name",
    [
        "Post-activation user jobs",
        "Post-Activation User Jobs",
        "Schema Validation",
        "schema Validation",
        "macOS Settings",
        "jellyfin",
        "ai",
        "gc",
        "caddy",
        "nix artifacts",
        "vm",
        "sops",
        "Nix Tests",
        "schema validation for json and yaml",
        "ai-based sync",
        "nix-based sync",
        "store gc",
    ],
)
def test_validate_name_refuses_wrong_casing(name: str) -> None:
    """Auto-capitalised, Title Case, hyphenated, and wrong-case spellings are refused."""
    with pytest.raises(identity_module.IdentityError):
        identity_module.validate_name(name)


def test_the_title_case_error_names_the_casing_rule() -> None:
    """A Title Case name reports that only proper nouns and acronyms are capitalised."""
    with pytest.raises(identity_module.IdentityError, match="Title Case"):
        identity_module.validate_name("Schema Validation")


def test_the_first_word_error_names_the_lower_case_rule() -> None:
    """An auto-capitalised first word reports that ordinary words stay lower-case."""
    with pytest.raises(identity_module.IdentityError, match="first word"):
        identity_module.validate_name("Post-activation user jobs")


def test_the_proper_noun_error_names_the_canonical_spelling() -> None:
    """A wrong-case proper noun reports the canonical spelling it must use."""
    with pytest.raises(identity_module.IdentityError, match="'Jellyfin'"):
        identity_module.validate_name("jellyfin sync")


def test_step_label_prints_the_display_name_and_number() -> None:
    """The step label carries the command, the two-digit number, and the display name."""
    identity = identity_module.Identity(
        id="schema-validation", name="schema validation"
    )
    assert report.label("check", 7, identity) == "check[07 schema validation]"


def test_the_shared_command_identities_carry_their_display_names() -> None:
    """The shared identities name their concepts for the console and log."""
    assert identity_module.SHELL == identity_module.Identity(
        "shell", "shell integration"
    )
    assert identity_module.GIT_HOOKS == identity_module.Identity(
        "git-hook-installation", "git hook installation"
    )
    assert identity_module.USER_JOBS == identity_module.Identity(
        "post-activation-user-jobs", "post-activation user jobs"
    )
    assert identity_module.AI == identity_module.Identity("ai", "AI")
    assert identity_module.CADDY == identity_module.Identity("caddy", "Caddy")
    assert identity_module.GC == identity_module.Identity("gc", "GC")
    assert identity_module.SOPS == identity_module.Identity("sops", "SOPS")
    assert identity_module.SVC == identity_module.Identity("svc", "svc")
    assert identity_module.VM == identity_module.Identity("vm", "VM")


def test_every_check_step_has_a_kebab_id_and_a_display_name() -> None:
    """Every registered check step carries a kebab id and a display-name name."""
    for step in registered_checks():
        identity_module.validate_name(step.name)
        identity_module.Identity(step.id, step.name)


def test_every_test_step_has_a_kebab_id_and_a_display_name() -> None:
    """Every registered test step carries a kebab id and a display-name name."""
    for step in registered_tests():
        identity_module.validate_name(step.name)
        identity_module.Identity(step.id, step.name)
