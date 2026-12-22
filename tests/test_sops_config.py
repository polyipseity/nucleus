"""Focused tests for the sops configuration anchors, recipients, and path regexes.

The name and alias checks are text-only because no executable enforcement
point reads the anchor names: YAML resolves the aliases inside sops, and no
other test or check asserts them. Those matches anchor to YAML anchor/alias
syntax, the literal marker line, or literal recipient and path_regex values,
not prose or formatting. Anchor shapes are parsed with PyYAML so a scalar
cannot pass as a sequence. Each failure names the declaration that is wrong.
"""

from collections.abc import Mapping
from typing import cast

import yaml

from tests.scripts_support import REPO_ROOT

"""Public API of this test module (empty)."""
__all__ = ()

"""The repository sops configuration."""
_SOPS_CONFIG = REPO_ROOT / ".sops.yaml"

"""The machine key insertion marker line."""
_MARKER = "    # -- machine keys end; personal SSH backup key below --"

"""The device age recipient pinned by the config."""
_DEVICE_AGE_RECIPIENT = "age1sx4st6vwpgd56500379qjt3tnvnc5j9q5hmcuehxelu65q6ytvesmh06dk"

"""The backup SSH age recipient pinned by the config."""
_BACKUP_AGE_RECIPIENT = "age19swk9khuy2t2t7z6u5j7krj87l2t6t5m9wk7r7dnp6p4xcwz9ucq8zlxp7"

"""The primary PGP recipient pinned by the config."""
_PRIMARY_PGP_RECIPIENT = (
    "F45098829935F40E47717018FBA5C89B3E700B7339A67CD0E1AD1361C25E7CFD"
)

"""The wallpaper path_regex line pinned by the config."""
_WALLPAPER_PATH_REGEX = (
    r"path_regex: src[/\\]users[/\\].*[/\\]wallpapers[/\\]encrypted[/\\].*"
    r"\.(gif|jpeg|jpg|png|sops|webp)$"
)

"""The secrets path_regex line pinned by the config."""
_SECRETS_PATH_REGEX = r"path_regex: src[/\\]secrets[/\\].*\.yml$"


def _sops_text() -> str:
    """Return the repository sops configuration text."""
    return _SOPS_CONFIG.read_text(encoding="utf-8")


def _expect_count(label: str, literal: str, expected: int) -> None:
    """Assert the config has ``expected`` lines containing ``literal``."""
    actual = sum(1 for line in _sops_text().splitlines() if literal in line)
    assert actual == expected, (
        f"{label}: expected {expected} occurrence(s) of '{literal}', found {actual}"
    )


def _anchor_kind(anchor: str) -> str:
    """Return the YAML type name of ``keys.<anchor>``, or ``missing``."""
    loaded: object = yaml.safe_load(_sops_text())
    if not isinstance(loaded, Mapping):
        return "missing"
    keys = cast("Mapping[str, object]", loaded).get("keys")
    if not isinstance(keys, Mapping):
        return "missing"
    keyed = cast("Mapping[str, object]", keys)
    if anchor not in keyed:
        return "missing"
    return type(keyed[anchor]).__name__


def _expect_sequence(label: str, anchor: str) -> None:
    """Assert the YAML anchor ``keys.<anchor>`` resolves to a sequence."""
    kind = _anchor_kind(anchor)
    assert kind == "list", (
        f"{label}: expected a sequence at keys.{anchor}, found {kind}"
    )


def test_sops_config_exists() -> None:
    """The sops configuration exists at the repository root."""
    assert _SOPS_CONFIG.is_file(), (
        f"the sops config exists at {_SOPS_CONFIG}: file is absent"
    )


def test_both_creation_rules_use_the_age_primary_alias() -> None:
    """Both creation_rules use the *age_primary alias."""
    _expect_count("both creation_rules use the *age_primary alias", "*age_primary", 2)


def test_both_creation_rules_use_the_pgp_primary_alias() -> None:
    """Both creation_rules use the *pgp_primary alias."""
    _expect_count("both creation_rules use the *pgp_primary alias", "*pgp_primary", 2)


def test_both_creation_rules_dereference_the_pgp_sequence_directly() -> None:
    """Both creation_rules dereference the pgp sequence directly."""
    _expect_count(
        "both creation_rules dereference the pgp sequence directly",
        "pgp: *pgp_primary",
        2,
    )


def test_age_primary_mapping_key_and_anchor_are_declared_once() -> None:
    """The age_primary mapping key and anchor are declared once."""
    _expect_count(
        "the age_primary mapping key and anchor are declared once",
        "age_primary: &age_primary",
        1,
    )


def test_pgp_primary_mapping_key_and_anchor_are_declared_once() -> None:
    """The pgp_primary mapping key and anchor are declared once."""
    _expect_count(
        "the pgp_primary mapping key and anchor are declared once",
        "pgp_primary: &pgp_primary",
        1,
    )


def test_age_primary_anchor_holds_a_sequence() -> None:
    """The age_primary anchor holds a sequence."""
    _expect_sequence("the age_primary anchor holds a sequence", "age_primary")


def test_pgp_primary_anchor_holds_a_sequence() -> None:
    """The pgp_primary anchor holds a sequence."""
    _expect_sequence("the pgp_primary anchor holds a sequence", "pgp_primary")


def test_old_age_devices_anchor_name_is_gone() -> None:
    """The old age_devices anchor name is gone."""
    _expect_count("the old age_devices anchor name is gone", "age_devices", 0)


def test_old_primary_gpg_anchor_name_is_gone() -> None:
    """The old primary_gpg anchor name is gone."""
    _expect_count("the old primary_gpg anchor name is gone", "primary_gpg", 0)


def test_machine_key_insertion_marker_survives_exactly_once() -> None:
    """The machine key insertion marker survives exactly once."""
    _expect_count("the machine key insertion marker survives exactly once", _MARKER, 1)


def test_device_age_recipient_is_unchanged() -> None:
    """The device age recipient is unchanged."""
    _expect_count("the device age recipient is unchanged", _DEVICE_AGE_RECIPIENT, 1)


def test_backup_ssh_age_recipient_is_unchanged() -> None:
    """The backup SSH age recipient is unchanged."""
    _expect_count("the backup SSH age recipient is unchanged", _BACKUP_AGE_RECIPIENT, 1)


def test_primary_pgp_recipient_is_unchanged() -> None:
    """The primary PGP recipient is unchanged."""
    _expect_count("the primary PGP recipient is unchanged", _PRIMARY_PGP_RECIPIENT, 1)


def test_wallpaper_path_regex_is_unchanged() -> None:
    """The wallpaper path_regex is unchanged."""
    _expect_count("the wallpaper path_regex is unchanged", _WALLPAPER_PATH_REGEX, 1)


def test_secrets_path_regex_is_unchanged() -> None:
    """The secrets path_regex is unchanged."""
    _expect_count("the secrets path_regex is unchanged", _SECRETS_PATH_REGEX, 1)
