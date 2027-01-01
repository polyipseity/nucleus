"""Tests for the step identity record and the step label formatter."""

import re

import pytest

from nucleus.core import identity as identity_module
from nucleus.core.steps import report
from nucleus_check.checks import registered as registered_checks
from nucleus_test.checks import registered as registered_tests
from tests.scripts_support import REPO_ROOT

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


def test_validate_name_accepts_a_display_name() -> None:
    """A lower-case display name with a proper noun passes the public validator."""
    identity_module.validate_name("schema validation for JSON and YAML")


def test_validate_name_refuses_a_title_case_name() -> None:
    """A Title Case name is refused by the public validator."""
    with pytest.raises(identity_module.IdentityError):
        identity_module.validate_name("Schema Validation")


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


def test_every_label_literal_is_a_display_name() -> None:
    """Every F1 label literal in ``src/`` is a display name, never a namespaced prefix."""
    pattern = re.compile(r'\blabel="([^"]*)"')
    for path in sorted((REPO_ROOT / "src").rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        for match in pattern.finditer(text):
            value = match.group(1)
            # WHY empty is allowed: an empty label asks stream.run for no source prefix,
            # so the child text passes through bare and is not a display name.
            if value == "":
                continue
            assert not value.startswith("nucleus:"), f"{path.name}: {value!r}"
            identity_module.validate_name(value)
