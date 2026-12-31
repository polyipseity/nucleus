"""The shared dev-root creation and prek hook installation steps."""

from pathlib import Path

import pytest

from nucleus_apply import setup_misc
from nucleus_logs import activity

"""Public API of this module."""
__all__: tuple[str, ...] = ()

"""The temporary log root name each test points ``NUCLEUS_LOG_DIR`` at."""
_LOG_DIR = "logs"

"""The git hook plain log identity."""
_PLAIN_IDENTITY = "shell-git-hook-installation"

"""The git hook plain log file name."""
_PLAIN_LOG = "shell-git-hook-installation.log"


@pytest.fixture(autouse=True)
def _isolated_logs(monkeypatch, tmp_path):
    """Point the USER activity log root at the test's temporary directory."""
    monkeypatch.setenv("NUCLEUS_LOG_DIR", str(tmp_path / _LOG_DIR))


def _plain_records(tmp_path):
    """Decode every plain activity line written to the git hook log."""
    path = tmp_path / _LOG_DIR / _PLAIN_LOG
    if not path.exists():
        return []
    return [
        activity.decode_plain(_PLAIN_IDENTITY, line, path=str(path), line_number=index)
        for index, line in enumerate(
            path.read_text(encoding="utf-8").splitlines(), start=1
        )
    ]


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


def test_an_existing_dev_directory_keeps_its_contents(tmp_path, capsys):
    """A second run reports the existing directory and writes nothing."""
    home = tmp_path / "home"
    dev = home / "dev"
    dev.mkdir(parents=True)
    (dev / "keep.txt").write_text("x", encoding="utf-8")

    assert setup_misc.dev_directory(home, enabled=True) is None
    assert (dev / "keep.txt").read_text(encoding="utf-8") == "x"
    assert capsys.readouterr().out == (
        f"provision-devdirectory: {dev} already exists, skipping\n"
    )


def test_the_dev_directory_reports_its_creation(tmp_path, capsys):
    """The first run names the directory it created."""
    home = tmp_path / "home"
    setup_misc.dev_directory(home, enabled=True)
    assert capsys.readouterr().out == (
        f"provision-devdirectory: created {home / 'dev'}\n"
    )


def test_a_disabled_dev_step_touches_nothing(tmp_path, capsys):
    """Disable is a no-op rather than a removal."""
    assert setup_misc.dev_directory(tmp_path, enabled=False) is None
    assert not (tmp_path / "dev").exists()
    assert capsys.readouterr().out == "provision-devdirectory: disabled, skipping\n"


def test_prek_skips_a_repository_without_the_marker(tmp_path):
    """A checkout that never opted in is left alone, with no executable probe."""
    assert not setup_misc.prek_hook(
        tmp_path,
        exists=_exists({tmp_path}),
        run=lambda program, arguments, cwd: pytest.fail("prek must not run"),
    )


def test_prek_installs_the_hooks(tmp_path, capsys):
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
    captured = capsys.readouterr()
    message = f"installed the Git hooks declared by {marker}"
    assert captured.out == f"nucleus: git-hook-installation: {message}\n"
    assert captured.err == ""
    plain = _plain_records(tmp_path)
    assert [(record.level, record.message) for record in plain] == [("notice", message)]


def test_a_missing_repository_is_an_error(tmp_path):
    """A path that is not there cannot receive hooks."""
    with pytest.raises(setup_misc.SetupError) as raised:
        setup_misc.prek_hook(
            tmp_path, exists=lambda path: False, run=lambda *a: pytest.fail("never")
        )
    assert str(raised.value) == f"repository root not found: {tmp_path}"


def test_a_missing_executable_is_an_error_rather_than_a_skip(tmp_path, monkeypatch):
    """The hooks must not be lost silently when prek cannot be resolved."""
    marker = tmp_path / "prek.toml"
    marker.write_text("")
    monkeypatch.setattr(setup_misc.shutil, "which", lambda name: None)
    with pytest.raises(setup_misc.SetupError) as raised:
        setup_misc.prek_hook(
            tmp_path,
            exists=_exists({tmp_path, marker}),
            run=lambda *a: pytest.fail("never"),
        )
    assert str(raised.value) == (
        f"prek executable not found; cannot install the Git hooks declared by {marker}"
    )


def test_a_blank_executable_falls_back_to_the_path_probe(tmp_path, monkeypatch):
    """A blank explicit path is not a resolution, so the probe still runs."""
    marker = tmp_path / "prek.toml"
    marker.write_text("")
    calls: list[tuple[str, ...]] = []

    def run(program, arguments, cwd):
        """Record the invocation and answer success."""
        calls.append((program, arguments))
        return setup_misc._Result(ok=True, returncode=0)

    monkeypatch.setattr(
        setup_misc,
        "_which",
        lambda name: "C:/prek/prek.exe" if name == "prek" else None,
    )
    present = _exists({tmp_path, marker, "C:/prek/prek.exe"})
    assert setup_misc.prek_hook(tmp_path, executable="  ", exists=present, run=run)
    assert calls == [("C:/prek/prek.exe", ("install", "--quiet"))]


def test_explicit_executable_paths_are_trimmed(tmp_path):
    """Surrounding whitespace must not become part of the program path."""
    marker = tmp_path / "prek.toml"
    marker.write_text("")
    calls: list[tuple[str, tuple[str, ...]]] = []

    def run(program, arguments, cwd):
        """Record the invocation and answer success."""
        calls.append((program, arguments))
        return setup_misc._Result(ok=True, returncode=0)

    assert setup_misc.prek_hook(
        tmp_path,
        executable=" C:/prek.exe ",
        exists=_exists({tmp_path, marker}),
        run=run,
    )
    assert calls == [("C:/prek.exe", ("install", "--quiet"))]


def test_a_failing_install_is_an_error(tmp_path):
    """A non-zero exit stops the step instead of being swallowed."""
    marker = tmp_path / "prek.toml"
    marker.write_text("")
    with pytest.raises(setup_misc.SetupError) as raised:
        setup_misc.prek_hook(
            tmp_path,
            executable="C:/prek.exe",
            exists=_exists({tmp_path, marker}),
            run=lambda *a: setup_misc._Result(ok=False, returncode=3),
        )
    assert str(raised.value) == "prek install failed with exit code 3"


def test_the_executable_probe_prefers_the_dot_exe_name(tmp_path, monkeypatch):
    """The probe looks for ``prek.exe`` before ``prek``."""
    seen: list[str] = []

    def which(name):
        """Answer only for the second name, recording the probe order."""
        seen.append(name)
        return "C:/prek" if name == "prek" else None

    monkeypatch.setattr(setup_misc.shutil, "which", which)
    assert setup_misc._resolve(None, exists=lambda path: True) == "C:/prek"
    assert seen == ["prek.exe", "prek"]
