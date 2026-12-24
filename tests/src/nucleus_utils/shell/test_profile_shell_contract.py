"""The PowerShell profile bootstrap completion follows the apply subcommand split."""

from tests.scripts_support import REPO_ROOT

"""Public API of this test module (empty)."""
__all__ = ()

"""The shared profile template rendered for each host."""
_PROFILE = REPO_ROOT / "src/nucleus_utils/shell/profile.ps1.in"


def _bootstrap_case(text: str) -> str:
    """Return the bootstrap completer case body."""
    marker = "    'bootstrap' {"
    start = text.index(marker)
    end = text.index("\n    'vm' {", start)
    return text[start:end]


def test_bootstrap_completion_offers_bootstrap_flags_before_apply() -> None:
    """Before ``apply`` the completer offers the subcommand and bootstrap flags."""
    case = _bootstrap_case(_PROFILE.read_text(encoding="utf-8"))
    assert "@('apply') | Where-Object { $_ -like \"$wordToComplete*\" }" in case
    assert (
        '$nucleusBootstrapFlags | Where-Object { $_ -like "$wordToComplete*" }' in case
    )


def test_bootstrap_completion_offers_apply_flags_after_apply() -> None:
    """After ``apply`` the completer offers the apply command's flags."""
    case = _bootstrap_case(_PROFILE.read_text(encoding="utf-8"))
    assert "if ($tokens -contains 'apply') {" in case
    assert '$nucleusApplyFlags | Where-Object { $_ -like "$wordToComplete*" }' in case


def test_bootstrap_flag_inventory_is_only_shared_flags() -> None:
    """The generated bootstrap flag inventory keeps only the shared flags."""
    text = _PROFILE.read_text(encoding="utf-8")
    start = text.index("$nucleusBootstrapFlags = @(")
    end = text.index(")", start)
    block = text[start:end]
    assert "'--force-admin'" in block
    assert "'--help'" in block
    assert "'--with-check-deps'" in block
    assert "'--apply'" not in block
    assert "'--ai-sync'" not in block
    assert "'--target-user'" not in block
