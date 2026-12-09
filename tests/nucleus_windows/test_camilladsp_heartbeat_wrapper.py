"""The heartbeat task wrapper: every template token replaced, and the live handover named."""

import pathlib
import re

import pytest

from nucleus_windows import service_entries

"""Public API of this test module (empty)."""
__all__ = ()


def test_the_wrapper_hands_over_to_the_svc_daemon(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A token left in the deployed script would run with a literal placeholder."""
    repo = pathlib.Path(service_entries.__file__).resolve().parents[2]
    monkeypatch.setattr(service_entries.log_management, "repo_root", lambda: repo)
    log_root = tmp_path / "logs"
    config = tmp_path / "config.yml"

    target = service_entries._heartbeat_wrapper(
        tmp_path / "home", {"--port": "1234", "--config-file": str(config)}, log_root
    )

    text = target.read_text()
    assert re.findall(r"__[A-Z_]+__", text) == []
    assert "Invoke-NucleusPythonHandover -Command 'svc' -Module 'nucleus_svc'" in text
    assert "'daemon', 'camilladsp-heartbeat', '--port', '1234'" in text
    assert f"'--config', '{config}'" in text
    assert str(repo) in text
