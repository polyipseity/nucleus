"""Pin the harness Python venv port."""

import json
import os
from collections.abc import Sequence
from pathlib import Path

import pytest

from nucleus.core import process
from nucleus_windows import setup_harness_python

"""Public API of this test module (empty)."""
__all__ = ()

"""The pin the synthetic lockfiles carry."""
_PIN = "6.0.3"


def _completed(
    returncode: int, stdout: str = "", stderr: str = ""
) -> process.Completed:
    """Return a canned child result."""
    return process.Completed(
        argv=(), returncode=returncode, stdout=stdout, stderr=stderr
    )


def _root(tmp_path: Path) -> str:
    """Return a USER root the test owns."""
    return str(tmp_path / "root")


def _venv_dir(tmp_path: Path) -> str:
    """Return the venv directory the managed paths name for this root."""
    return f"{_root(tmp_path)}\\envs\\harness-python"


def _venv_python(tmp_path: Path) -> str:
    """Return the venv interpreter the managed paths name for this root."""
    return f"{_venv_dir(tmp_path)}\\Scripts\\python.exe"


def _venv_scripts(tmp_path: Path) -> str:
    """Return the venv ``Scripts`` directory the managed paths name for this root."""
    return f"{_venv_dir(tmp_path)}\\Scripts"


def _lockfile(tmp_path: Path, *, pins: object = _PIN) -> Path:
    """Write a synthetic lockfile carrying ``pins`` under ``uv.pyyaml``."""
    path = tmp_path / "lockfile.json"
    path.write_text(json.dumps({"uv": {"pyyaml": pins}}), encoding="utf-8")
    return path


def _shim(tmp_path: Path) -> Path:
    """Write a recording uv shim file the override can point at."""
    shim = tmp_path / "shim" / "uv"
    shim.parent.mkdir(parents=True)
    shim.write_text("", encoding="utf-8")
    return shim


def _install_python(tmp_path: Path) -> Path:
    """Create the venv interpreter the managed paths name, as a created venv would."""
    interpreter = Path(_venv_python(tmp_path))
    interpreter.parent.mkdir(parents=True, exist_ok=True)
    interpreter.write_text("", encoding="utf-8")
    return interpreter


def _fake_uv(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    *,
    failures: dict[str, int] | None = None,
    creates_python: bool = True,
) -> tuple[list[tuple[str, ...]], Path]:
    """Answer every uv child, recording it and creating the interpreter on ``venv``."""
    calls: list[tuple[str, ...]] = []

    def run(argv: Sequence[str], **_options: object) -> process.Completed:
        """Record the command, create the interpreter, and answer from the table."""
        command = tuple(argv)
        calls.append(command)
        action = " ".join(command[1:])
        if action.startswith("venv ") and creates_python:
            running = Path(f"{command[2]}\\Scripts\\python.exe")
            running.parent.mkdir(parents=True, exist_ok=True)
            running.write_text("", encoding="utf-8")
        return _completed((failures or {}).get(action, 0))

    monkeypatch.setattr(process, "run", run)
    return calls, _shim(tmp_path)


def _actions(calls: Sequence[tuple[str, ...]]) -> list[str]:
    """Return the uv sub-command of every recorded child."""
    return [" ".join(call[1:]) for call in calls]


def test_the_venv_is_created_and_its_pinned_pyyaml_installed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A missing interpreter makes the venv, and the lockfile pin is the only package."""
    calls, uv = _fake_uv(monkeypatch, tmp_path)
    result = setup_harness_python.setup_harness_python(
        lockfile_path=_lockfile(tmp_path),
        user_root=_root(tmp_path),
        uv_path=str(uv),
    )
    python = _venv_python(tmp_path)
    assert _actions(calls) == [
        f"venv {_venv_dir(tmp_path)}",
        f"pip install --python {python} pyyaml=={_PIN}",
    ]
    assert result.venv_python == python
    assert result.venv_scripts_dir == _venv_scripts(tmp_path)
    assert result.pyyaml_version == _PIN
    assert capsys.readouterr().out == ""


def test_an_existing_interpreter_is_not_recreated(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The venv step is skipped once the interpreter is there, but the install is not."""
    calls, uv = _fake_uv(monkeypatch, tmp_path)
    _install_python(tmp_path)
    setup_harness_python.setup_harness_python(
        lockfile_path=_lockfile(tmp_path),
        user_root=_root(tmp_path),
        uv_path=str(uv),
    )
    assert _actions(calls) == [
        f"pip install --python {_venv_python(tmp_path)} pyyaml=={_PIN}"
    ]


def test_the_venv_scripts_directory_is_prepended_to_the_session_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The venv ``Scripts`` directory comes before whatever PATH held."""
    _calls, uv = _fake_uv(monkeypatch, tmp_path)
    monkeypatch.setenv("PATH", "/usr/bin")
    setup_harness_python.setup_harness_python(
        lockfile_path=_lockfile(tmp_path),
        user_root=_root(tmp_path),
        uv_path=str(uv),
    )
    assert os.environ["PATH"] == f"{_venv_scripts(tmp_path)}{os.pathsep}/usr/bin"


def test_a_present_scripts_directory_is_not_added_twice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The presence test is the case-insensitive substring ``-notlike`` performed."""
    _calls, uv = _fake_uv(monkeypatch, tmp_path)
    present = _venv_scripts(tmp_path).upper()
    monkeypatch.setenv("PATH", f"/usr/bin{os.pathsep}{present}")
    setup_harness_python.setup_harness_python(
        lockfile_path=_lockfile(tmp_path),
        user_root=_root(tmp_path),
        uv_path=str(uv),
    )
    assert os.environ["PATH"] == f"/usr/bin{os.pathsep}{present}"


def test_an_absent_lockfile_reports_and_raises(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A lockfile that is not there is named with its path."""
    path = tmp_path / "lockfile.json"
    with pytest.raises(
        setup_harness_python.HarnessPythonSetupError, match="lockfile not found at"
    ):
        setup_harness_python.setup_harness_python(
            lockfile_path=path, user_root=_root(tmp_path)
        )
    assert capsys.readouterr().err == (
        f"Invoke-HarnessPythonSetup: error: lockfile not found at '{path}'\n"
    )


def test_a_missing_pyyaml_pin_reports_and_raises(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A lockfile without the pin names the pin and the file, and spawns nothing."""
    monkeypatch.setattr(
        process, "run", lambda *_a, **_o: pytest.fail("nothing may run")
    )
    path = _lockfile(tmp_path, pins=None)
    with pytest.raises(
        setup_harness_python.HarnessPythonSetupError,
        match=r"lockfile uv\.pyyaml pin is missing",
    ):
        setup_harness_python.setup_harness_python(
            lockfile_path=path, user_root=_root(tmp_path)
        )
    assert capsys.readouterr().err == (
        f"Invoke-HarnessPythonSetup: error: lockfile uv.pyyaml pin is missing at "
        f"'{path}'\n"
    )


def test_a_blank_pyyaml_pin_reports_the_same_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A whitespace pin failed the original's whitespace test, so it is that error."""
    path = _lockfile(tmp_path, pins="  ")
    with pytest.raises(
        setup_harness_python.HarnessPythonSetupError,
        match=r"lockfile uv\.pyyaml pin is missing",
    ):
        setup_harness_python.setup_harness_python(
            lockfile_path=path, user_root=_root(tmp_path)
        )
    assert f"lockfile uv.pyyaml pin is missing at '{path}'" in capsys.readouterr().err


def test_an_explicit_uv_path_that_is_absent_reports_and_raises(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An override naming no file stops before any child runs."""
    path = _lockfile(tmp_path)
    uv = tmp_path / "uv"
    with pytest.raises(
        setup_harness_python.HarnessPythonSetupError,
        match="uv executable not found at",
    ):
        setup_harness_python.setup_harness_python(
            lockfile_path=path, user_root=_root(tmp_path), uv_path=str(uv)
        )
    assert capsys.readouterr().err == (
        f"Invoke-HarnessPythonSetup: error: uv executable not found at '{uv}'\n"
    )


def test_a_missing_uv_on_path_reports_and_raises(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """No uv on PATH is a hard error, never a system interpreter fallback."""
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    monkeypatch.setattr(
        process, "run", lambda *_a, **_o: pytest.fail("nothing may run")
    )
    with pytest.raises(
        setup_harness_python.HarnessPythonSetupError, match="uv not found on PATH"
    ):
        setup_harness_python.setup_harness_python(
            lockfile_path=_lockfile(tmp_path), user_root=_root(tmp_path)
        )
    assert capsys.readouterr().err == (
        "Invoke-HarnessPythonSetup: error: uv not found on PATH; install uv before "
        "setting up the harness Python venv\n"
    )


def test_uv_is_probed_on_path_itself(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without an override the probe walks PATH and spawns the file it found."""
    calls, uv = _fake_uv(monkeypatch, tmp_path)
    monkeypatch.setenv("PATH", f"{tmp_path / 'empty'}{os.pathsep}{uv.parent}")
    setup_harness_python.setup_harness_python(
        lockfile_path=_lockfile(tmp_path), user_root=_root(tmp_path)
    )
    assert calls[0][0] == str(uv)


def test_a_failed_venv_reports_and_raises(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A non-zero ``uv venv`` names the command and its exit status."""
    venv_dir = _venv_dir(tmp_path)
    _calls, uv = _fake_uv(monkeypatch, tmp_path, failures={f"venv {venv_dir}": 5})
    with pytest.raises(
        setup_harness_python.HarnessPythonSetupError, match=r"failed \(exit 5\)"
    ):
        setup_harness_python.setup_harness_python(
            lockfile_path=_lockfile(tmp_path),
            user_root=_root(tmp_path),
            uv_path=str(uv),
        )
    assert capsys.readouterr().err == (
        f"uv: error: 'uv venv {venv_dir}' failed (exit 5)\n"
    )


def test_a_venv_that_creates_no_interpreter_reports_and_raises(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A silent ``uv venv`` is reported once the interpreter is still missing."""
    _calls, uv = _fake_uv(monkeypatch, tmp_path, creates_python=False)
    with pytest.raises(
        setup_harness_python.HarnessPythonSetupError, match="uv venv did not create"
    ):
        setup_harness_python.setup_harness_python(
            lockfile_path=_lockfile(tmp_path),
            user_root=_root(tmp_path),
            uv_path=str(uv),
        )
    python = _venv_python(tmp_path)
    assert capsys.readouterr().err == (
        f"Invoke-HarnessPythonSetup: error: uv venv did not create '{python}'\n"
    )


def test_a_failed_pip_install_reports_and_raises(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A non-zero install names the install command and its exit status."""
    action = f"pip install --python {_venv_python(tmp_path)} pyyaml=={_PIN}"
    _calls, uv = _fake_uv(monkeypatch, tmp_path, failures={action: 7})
    with pytest.raises(
        setup_harness_python.HarnessPythonSetupError, match=r"failed \(exit 7\)"
    ):
        setup_harness_python.setup_harness_python(
            lockfile_path=_lockfile(tmp_path),
            user_root=_root(tmp_path),
            uv_path=str(uv),
        )
    assert capsys.readouterr().err == f"uv: error: 'uv {action}' failed (exit 7)\n"


def test_a_malformed_lockfile_raises(tmp_path: Path) -> None:
    """Malformed JSON is the original ``ConvertFrom-Json`` failure, propagated."""
    path = tmp_path / "lockfile.json"
    path.write_text("{", encoding="utf-8")
    with pytest.raises(ValueError):
        setup_harness_python.setup_harness_python(
            lockfile_path=path, user_root=_root(tmp_path)
        )


def test_the_pin_is_the_only_distribution_requested(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The venv holds pyyaml alone, at exactly its lockfile pin, as designed."""
    calls, uv = _fake_uv(monkeypatch, tmp_path)
    setup_harness_python.setup_harness_python(
        lockfile_path=_lockfile(tmp_path),
        user_root=_root(tmp_path),
        uv_path=str(uv),
    )
    installs = [call for call in calls if call[1] == "pip"]
    assert [call[-1] for call in installs] == [
        f"{setup_harness_python._PACKAGE}=={_PIN}"
    ]
    assert setup_harness_python._PACKAGE == "pyyaml"


def test_a_blank_user_root_reports_the_managed_path_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An empty ``-UserRoot`` was an empty ``Join-Path -Path``, which threw."""
    _calls, uv = _fake_uv(monkeypatch, tmp_path)
    with pytest.raises(Exception, match="because it is an empty string"):
        setup_harness_python.setup_harness_python(
            lockfile_path=_lockfile(tmp_path), user_root="", uv_path=str(uv)
        )


def test_an_absent_lockfile_override_resolves_the_repository_lockfile(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No override is the original's ``$PSScriptRoot`` walk, two directories up."""
    monkeypatch.delenv("NUCLEUS_REPO_ROOT", raising=False)
    expected = (
        Path(__file__).resolve().parents[2] / "src" / "lockfiles" / "lockfile.json"
    )
    assert setup_harness_python._lockfile(None) == expected


def test_the_repository_root_environment_variable_wins_over_the_walk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``NUCLEUS_REPO_ROOT`` named the checkout before the walk did."""
    monkeypatch.setenv("NUCLEUS_REPO_ROOT", str(tmp_path))
    assert setup_harness_python._lockfile(None) == (
        tmp_path / "src" / "lockfiles" / "lockfile.json"
    )
