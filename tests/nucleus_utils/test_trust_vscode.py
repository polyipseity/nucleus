"""Importability and shared path parsing of ``nucleus_utils.trust_vscode``."""

from pathlib import Path

from nucleus_utils import trust_vscode

"""Public API of this test module (empty)."""
__all__ = ()

"""The repository root inferred from this test module's path."""
_REPO_ROOT = Path(__file__).resolve().parents[2]

"""The package-owned shared trust path list, relative to the checkout."""
_TRUST_PATHS = Path("src") / "nucleus_utils" / "configs" / "trust-paths.json"


def test_the_trust_vscode_module_is_importable_and_exposes_the_api() -> None:
    """The module lives in nucleus_utils and exports its command and helpers."""
    assert Path(trust_vscode.__file__).resolve() == (
        _REPO_ROOT / "src" / "nucleus_utils" / "trust_vscode.py"
    )
    assert isinstance(trust_vscode.__all__, tuple)
    assert trust_vscode.TRUST_PATHS == _TRUST_PATHS
    assert trust_vscode.TRUST_PATHS_FILE == _REPO_ROOT / _TRUST_PATHS
    assert trust_vscode.TRUST_PATHS_FILE.is_file()
    assert callable(trust_vscode.expand_home)
    assert callable(trust_vscode.load_trust_paths)
    assert callable(trust_vscode.main)


def test_uri_path_lowercases_the_drive_letter() -> None:
    """VS Code spells a Windows path as a lowercase drive letter and forward slashes."""
    assert trust_vscode.uri_path(Path("C:/Users/me/dev")) == "/c:/Users/me/dev"
