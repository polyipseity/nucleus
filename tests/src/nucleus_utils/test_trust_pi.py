"""Importability and shared path parsing of ``nucleus_utils.trust_pi``."""

import json
from pathlib import Path

import pytest

from nucleus_utils import trust_pi

"""Public API of this test module (empty)."""
__all__ = ()

"""The repository root inferred from this test module's path."""
_REPO_ROOT = Path(__file__).resolve().parents[3]

"""The package-owned shared trust path list, relative to the checkout."""
_TRUST_PATHS = Path("src") / "nucleus_utils" / "configs" / "trust-paths.json"


def test_the_trust_pi_module_is_importable_and_exposes_the_api() -> None:
    """The module lives in nucleus_utils and exports its command and helpers."""
    assert Path(trust_pi.__file__).resolve() == (
        _REPO_ROOT / "src" / "nucleus_utils" / "trust_pi.py"
    )
    assert isinstance(trust_pi.__all__, tuple)
    assert trust_pi.TRUST_PATHS == _TRUST_PATHS
    assert trust_pi.TRUST_PATHS_FILE == _REPO_ROOT / _TRUST_PATHS
    assert trust_pi.TRUST_PATHS_FILE.is_file()
    assert callable(trust_pi.expand_home)
    assert callable(trust_pi.load_trust_paths)
    assert callable(trust_pi.main)


def test_load_trust_paths_reads_the_shared_list(tmp_path: Path) -> None:
    """The shared reader returns the string entries the JSON document declares."""
    config = tmp_path / "trust-paths.json"
    config.write_text(json.dumps({"paths": ["~/dev", "/opt/shared"]}), encoding="utf-8")

    assert trust_pi.load_trust_paths(config) == ("~/dev", "/opt/shared")


def test_main_trusts_each_listed_directory(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The POSIX entry point writes canonical trusted entries and reports them."""
    home = tmp_path / "home"
    project = home / "dev"
    project.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    config = tmp_path / "trust-paths.json"
    config.write_text(json.dumps({"paths": ["~/dev"]}), encoding="utf-8")
    monkeypatch.setattr(trust_pi, "TRUST_PATHS_FILE", config)

    assert trust_pi.main(()) == 0

    trust_file = home / ".pi" / "agent" / "trust.json"
    assert json.loads(trust_file.read_text(encoding="utf-8")) == {
        str(project.resolve()): True
    }
    assert "pi-trust: trusted 1 path(s) in" in capsys.readouterr().err
