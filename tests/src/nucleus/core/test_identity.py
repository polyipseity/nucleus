"""Tests for the step identity record and the step label formatter."""

import pytest

from nucleus.core import identity as identity_module
from nucleus.core.steps import report

"""Public API of this test module (empty)."""
__all__ = ()


def test_identity_accepts_a_kebab_id_and_a_lower_case_name() -> None:
    """An identity keeps its kebab id and its lower-case display name."""
    identity = identity_module.Identity(id="caddy-trust", name="caddy trust")
    assert identity.id == "caddy-trust"
    assert identity.name == "caddy trust"


@pytest.mark.parametrize(
    ("id_value", "name_value"),
    [
        ("Caddy-Trust", "caddy trust"),
        ("caddy_trust", "caddy trust"),
        ("caddy-trust", "Caddy Trust"),
        ("caddy-trust", "nucleus: caddy trust"),
        ("caddy-trust", ""),
    ],
)
def test_identity_refuses_a_bad_id_or_name(id_value: str, name_value: str) -> None:
    """An id outside kebab case and a name outside the display grammar are refused."""
    with pytest.raises(identity_module.IdentityError):
        identity_module.Identity(id=id_value, name=name_value)


def test_a_proper_noun_may_be_capitalised_after_the_first_word() -> None:
    """A proper noun or acronym keeps its capitalisation inside a display name."""
    names = ("jellyfin sync", "macos settings")
    identities = (
        identity_module.Identity(id="jellyfin-sync", name=names[0]),
        identity_module.Identity(id="macos-settings", name=names[1]),
    )
    assert tuple(identity.name for identity in identities) == names


@pytest.mark.parametrize(
    "name",
    ("Nix tests", "PowerShell syntax", "schema validation for JSON and YAML"),
)
def test_a_mixed_case_display_name_outside_title_case_is_accepted(name: str) -> None:
    """Capitalised proper nouns and acronyms pass while a Title Case name is refused."""
    identity = identity_module.Identity(id="schema-validation", name=name)
    assert identity.name == name


def test_step_label_prints_the_display_name_and_number() -> None:
    """The step label carries the command, the two-digit number, and the display name."""
    identity = identity_module.Identity(
        id="schema-validation", name="schema validation"
    )
    assert report.label("check", 7, identity) == "check[07 schema validation]"


def test_the_shared_command_identities_carry_their_display_names() -> None:
    """The shell and git hook identities name their commands for the console and log."""
    assert identity_module.SHELL == identity_module.Identity(
        "shell", "shell integration"
    )
    assert identity_module.GIT_HOOKS == identity_module.Identity(
        "git-hook-installation", "git hook installation"
    )
