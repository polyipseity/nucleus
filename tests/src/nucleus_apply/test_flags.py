"""Tests for the apply flag parser: every accepted form and every refusal."""

import pytest

from nucleus import Invocation
from nucleus_apply import cli

"""Public API of this test module (empty)."""
__all__ = ()


def _parse(*args: str) -> cli._Options:
    """Return the options ``args`` resolve to."""
    return cli._parse_apply(args)


@pytest.mark.parametrize(
    ("token", "attribute", "expected"),
    (
        ("--ai-sync", "ai_sync", True),
        ("--no-ai-sync", "ai_sync", False),
        ("--replica-sync", "replica_sync", True),
        ("--no-replica-sync", "replica_sync", False),
        ("--vm-sync", "vm_sync", True),
        ("--no-vm-sync", "vm_sync", False),
        ("--vm-setup", "vm_setup", True),
        ("--no-vm-setup", "vm_setup", False),
        ("--store-audit", "store_audit", True),
        ("--no-store-audit", "store_audit", False),
        ("--health-check", "health_check", True),
        ("--no-health-check", "health_check", False),
    ),
)
def test_boolean_flags_set_their_field(
    token: str, attribute: str, expected: bool
) -> None:
    """Each boolean flag writes its own field and nothing else."""
    assert getattr(_parse(token), attribute) is expected


def test_defaults_are_the_documented_values() -> None:
    """A bare apply adopts the documented defaults."""
    options = _parse()
    assert options.ai_sync is True
    assert options.replica_sync is False
    assert options.vm_sync is True
    assert options.vm_setup is False
    assert options.store_audit is False
    assert options.health_check is True
    assert options.min_free_bytes == ""
    assert options.target_user == ""


@pytest.mark.parametrize("token", ("--min-free-bytes", "--target-user", "--username"))
def test_value_flags_accept_both_spellings(token: str) -> None:
    """The separated and ``=`` forms carry the same value."""
    separated = _parse(token, "42")
    joined = _parse(f"{token}=42")
    field = token.removeprefix("--").replace("-", "_")
    assert getattr(separated, field) == "42"
    assert getattr(joined, field) == "42"


@pytest.mark.parametrize(("value", "expected"), (("0", "0"), ("007", "7")))
def test_min_free_accepts_nonnegative_integer_values(value: str, expected: str) -> None:
    """Zero and leading zeros are accepted and normalized to plain digits."""
    assert _parse("--min-free-bytes", value).min_free_bytes == expected
    assert _parse(f"--min-free-bytes={value}").min_free_bytes == expected


@pytest.mark.parametrize(
    ("args", "message", "status"),
    (
        (
            ("--min-free-bytes",),
            "--min-free-bytes requires a nonnegative integer value in bytes\n",
            2,
        ),
        (
            ("--min-free-bytes", "-1"),
            "--min-free-bytes requires a nonnegative integer value in bytes\n",
            2,
        ),
        (
            ("--min-free-bytes", "1.5"),
            "--min-free-bytes requires a nonnegative integer value in bytes\n",
            2,
        ),
        (
            ("--min-free-bytes=",),
            "--min-free-bytes requires a nonnegative integer value in bytes\n",
            2,
        ),
        (("--target-user=",), "--target-user requires a non-empty value\n", 1),
        (("--username", ""), "--username requires a non-empty value\n", 1),
    ),
)
def test_bad_values_report_an_error(
    args: tuple[str, ...],
    message: str,
    status: int,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Each refusal reports one F1 error line and ends with its status."""
    assert cli.main(Invocation("apply", args, frozenset(), {})) == status
    assert capsys.readouterr().err.endswith(f"apply: error: {message}")


def test_store_audit_environment_turns_the_audit_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``NUCLEUS_HEALTH_CHECK_STORE_AUDIT=1`` turns the audit on."""
    monkeypatch.setenv("NUCLEUS_HEALTH_CHECK_STORE_AUDIT", "1")
    assert _parse().store_audit is True
    monkeypatch.setenv("NUCLEUS_HEALTH_CHECK_STORE_AUDIT", "0")
    assert _parse().store_audit is False
