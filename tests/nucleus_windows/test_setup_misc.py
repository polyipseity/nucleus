"""The dev root and the prek hooks: both answer without a Windows host."""

from pathlib import Path

import pytest

from nucleus_windows import setup_misc

"""Public API of this module."""
__all__: tuple[str, ...] = ()


def _exists(present):
    """Return an existence predicate answering True for the given paths."""

    def predicate(path):
        """Answer whether ``path`` is one of the present entries."""
        return Path(path) in present or str(path) in {str(p) for p in present}

    return predicate


def test_the_dev_directory_is_created_once(tmp_path):
    """A fresh home gains ``dev``, and a second run leaves it alone."""
    assert setup_misc.dev_directory(tmp_path, enabled=True) == tmp_path / "dev"
    assert (tmp_path / "dev").is_dir()
    assert setup_misc.dev_directory(tmp_path, enabled=True) is None


def test_a_disabled_dev_step_touches_nothing(tmp_path):
    """Disable is a no-op rather than a removal."""
    assert setup_misc.dev_directory(tmp_path, enabled=False) is None
    assert not (tmp_path / "dev").exists()


def test_prek_skips_a_repository_without_the_marker(tmp_path):
    """A checkout that never opted in is left alone, with no executable probe."""
    assert not setup_misc.prek_hook(
        tmp_path,
        exists=_exists({tmp_path}),
        run=lambda program, arguments, cwd: pytest.fail("prek must not run"),
    )


def test_prek_installs_the_hooks(tmp_path):
    """The declared repository runs ``install --quiet`` from its root."""
    marker = tmp_path / "prek.toml"
    marker.write_text("")
    calls: list[tuple[str, tuple[str, ...], str]] = []

    def run(program, arguments, cwd):
        """Record the invocation and answer success."""
        calls.append((program, arguments, str(cwd)))
        return setup_misc._Result(ok=True, returncode=0)

    assert setup_misc.prek_hook(
        tmp_path, executable="C:/prek.exe", exists=_exists({tmp_path, marker}), run=run
    )
    assert calls == [("C:/prek.exe", ("install", "--quiet"), str(tmp_path))]


def test_a_missing_repository_is_an_error(tmp_path):
    """A path that is not there cannot receive hooks."""
    with pytest.raises(setup_misc.SetupError, match="repository root not found"):
        setup_misc.prek_hook(
            tmp_path, exists=lambda path: False, run=lambda *a: pytest.fail("never")
        )


def test_a_missing_executable_is_an_error_rather_than_a_skip(tmp_path, monkeypatch):
    """The hooks must not be lost silently when prek cannot be resolved."""
    marker = tmp_path / "prek.toml"
    marker.write_text("")
    monkeypatch.setattr(setup_misc.shutil, "which", lambda name: None)
    with pytest.raises(setup_misc.SetupError, match="prek executable not found"):
        setup_misc.prek_hook(
            tmp_path,
            exists=_exists({tmp_path, marker}),
            run=lambda *a: pytest.fail("never"),
        )


def test_a_failing_install_is_an_error(tmp_path):
    """A non-zero exit stops the step instead of being swallowed."""
    marker = tmp_path / "prek.toml"
    marker.write_text("")
    with pytest.raises(setup_misc.SetupError, match="exit code 3"):
        setup_misc.prek_hook(
            tmp_path,
            executable="C:/prek.exe",
            exists=_exists({tmp_path, marker}),
            run=lambda *a: setup_misc._Result(ok=False, returncode=3),
        )


def test_the_executable_probe_prefers_the_dot_exe_name(tmp_path, monkeypatch):
    """The original looked for ``prek.exe`` before ``prek``."""
    seen: list[str] = []

    def which(name):
        """Answer only for the second name, recording the probe order."""
        seen.append(name)
        return "C:/prek" if name == "prek" else None

    monkeypatch.setattr(setup_misc.shutil, "which", which)
    assert setup_misc._resolve(None, exists=lambda path: True) == "C:/prek"
    assert seen == ["prek.exe", "prek"]
