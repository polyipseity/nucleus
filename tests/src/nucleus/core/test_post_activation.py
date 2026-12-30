"""Pin the shared post-activation job runner: argv, environment, stdin, failures."""

import json
import os
import subprocess
import sys
from dataclasses import FrozenInstanceError
from pathlib import Path
from types import ModuleType

import pytest

from nucleus.core import post_activation

"""Public API of this test module (empty: no symbols are exported)."""
__all__: tuple[str, ...] = ()

"""The package name the recording child answers to."""
_PACKAGE = "post_activation_probe"

"""The environment variable naming the file the recording child appends to."""
_RECORD_ENV = "POST_ACTIVATION_RECORD"

"""The exit status each module name answers, so a job can fail on demand."""
_STATUS = {"broken": 3, "unavailable": 4}

"""The recording child, run as ``-m post_activation_probe <module> <args>``.

WHY a ``__main__``: the runner invokes a package module, so the child records
what it received exactly as the runner delivered it, then exits with the status
its module name maps to.
"""
_MAIN = (
    "import json\n"
    "import os\n"
    "import pathlib\n"
    "import sys\n"
    f"_STATUS = {_STATUS!r}\n"
    "module = sys.argv[1] if len(sys.argv) > 1 else ''\n"
    "entry = {\n"
    "    'module': module,\n"
    "    'args': sys.argv[2:],\n"
    "    'stdin': sys.stdin.read(),\n"
    "    'pythonpath': os.environ.get('PYTHONPATH', ''),\n"
    "    'executable': sys.executable,\n"
    "}\n"
    "record = os.environ['POST_ACTIVATION_RECORD']\n"
    "with pathlib.Path(record).open('a', encoding='utf-8') as handle:\n"
    "    handle.write(json.dumps(entry) + '\\n')\n"
    "sys.exit(_STATUS.get(module, 0))\n"
)

"""The probe that runs one stdin-reading job while its own stdin stays open."""
_PROBE = (
    "import importlib\n"
    "from nucleus.core import post_activation\n"
    "importlib.import_module('post_activation_probe')\n"
    "post_activation.run(\n"
    "    (post_activation.Job(name='reader', module='read'),),\n"
    "    package='post_activation_probe',\n"
    ")\n"
    "print('probe: finished', flush=True)\n"
)

"""The repository's ``src`` directory, so a child finds the package under test."""
_REPO_SRC = str(Path(__file__).resolve().parents[4] / "src")


def _install(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Write the recording package, register it, and return the record file.

    The package is registered in ``sys.modules`` with a real ``__file__``, so the
    runner resolves it exactly as it resolves an installed package while the
    child imports the same directory from disk.
    """
    root = tmp_path / "repo-src"
    package = root / _PACKAGE
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "__main__.py").write_text(_MAIN, encoding="utf-8")
    module = ModuleType(_PACKAGE)
    module.__file__ = str(package / "__init__.py")
    monkeypatch.setitem(sys.modules, _PACKAGE, module)
    records = tmp_path / "records.jsonl"
    monkeypatch.setenv(_RECORD_ENV, str(records))
    return records


def _records(records: Path) -> list[dict[str, object]]:
    """Return every record the recording child appended, in run order."""
    if not records.is_file():
        return []
    return [
        json.loads(line)
        for line in records.read_text(encoding="utf-8").splitlines()
        if line
    ]


def _environment(src_root: Path) -> dict[str, str]:
    """Return the environment that lets ``src_root`` and this repository import."""
    inherited = os.environ.get("PYTHONPATH", "")
    path = os.pathsep.join(
        entry for entry in (_REPO_SRC, str(src_root), inherited) if entry
    )
    return {**os.environ, "PYTHONPATH": path}


def test_the_job_runs_as_a_package_module_under_this_interpreter(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The argv is this interpreter, ``-m``, the package, the module, then its args."""
    records = _install(tmp_path, monkeypatch)
    post_activation.run(
        (
            post_activation.Job(
                name="report", module="job", args=("--flag", "two words")
            ),
        ),
        package=_PACKAGE,
    )
    entry = _records(records)[0]
    assert entry["executable"] == sys.executable
    assert entry["module"] == "job"
    assert entry["args"] == ["--flag", "two words"]


def test_an_argument_never_passes_through_a_shell(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A shell metacharacter reaches the job verbatim, as one argument."""
    records = _install(tmp_path, monkeypatch)
    hostile = "; echo pwned"
    post_activation.run(
        (post_activation.Job(name="hostile", module="job", args=(hostile,)),),
        package=_PACKAGE,
    )
    entries = _records(records)
    assert [entry["args"] for entry in entries] == [[hostile]]


def test_pythonpath_carries_the_directory_that_imports_the_package(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The child's ``PYTHONPATH`` starts with the parent of the package directory."""
    records = _install(tmp_path, monkeypatch)
    post_activation.run(
        (post_activation.Job(name="path", module="job"),), package=_PACKAGE
    )
    entry = _records(records)[0]
    first = str(entry["pythonpath"]).split(os.pathsep)[0]
    assert first == str(tmp_path / "repo-src")


def test_a_job_reading_stdin_sees_eof_under_a_held_open_stdin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A job sees end-of-file at once, even while the caller's stdin stays open."""
    records = _install(tmp_path, monkeypatch)
    probe = subprocess.Popen(
        (sys.executable, "-c", _PROBE),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=_environment(tmp_path / "repo-src"),
    )
    try:
        status = probe.wait(timeout=120)
    except subprocess.TimeoutExpired:
        probe.kill()
        probe.wait()
        raise
    finally:
        if probe.stdin is not None:
            probe.stdin.close()
    assert probe.stdout is not None and probe.stderr is not None
    out = probe.stdout.read()
    err = probe.stderr.read()
    for handle in (probe.stdout, probe.stderr):
        handle.close()
    assert status == 0, err
    assert "probe: finished" in out
    assert _records(records)[0]["stdin"] == ""


def test_a_failed_job_does_not_stop_the_later_ones(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The job after a failure still runs, and the failure is raised at the end."""
    records = _install(tmp_path, monkeypatch)
    with pytest.raises(post_activation.PostActivationError):
        post_activation.run(
            (
                post_activation.Job(name="first", module="broken"),
                post_activation.Job(name="second", module="job"),
            ),
            package=_PACKAGE,
        )
    assert [entry["module"] for entry in _records(records)] == ["broken", "job"]


def test_the_error_names_every_failed_job_and_its_status(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each failed job and its exit status appear in the raised error."""
    _install(tmp_path, monkeypatch)
    with pytest.raises(post_activation.PostActivationError) as raised:
        post_activation.run(
            (
                post_activation.Job(name="alpha", module="broken"),
                post_activation.Job(name="beta", module="unavailable"),
            ),
            package=_PACKAGE,
        )
    message = str(raised.value)
    assert "alpha exited 3" in message
    assert "beta exited 4" in message
    assert dict(raised.value.failures) == {"alpha": 3, "beta": 4}


def test_the_count_line_reports_how_many_jobs_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The run opens with the exact count of post-activation user jobs."""
    _install(tmp_path, monkeypatch)
    post_activation.run(
        (
            post_activation.Job(name="one", module="job"),
            post_activation.Job(name="two", module="job"),
        ),
        package=_PACKAGE,
    )
    assert capsys.readouterr().out == (
        "post-activation-user-jobs: 2 post-activation user job(s)\n"
    )


def test_a_host_without_jobs_reports_it_and_succeeds(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An empty tuple reports the host has no job, succeeds, and resolves nothing."""
    post_activation.run((), package="a_package_that_is_not_importable")
    assert capsys.readouterr().out == (
        "post-activation-user-jobs: no job for this host\n"
    )


def test_declared_order_is_preserved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Jobs run in the order the host declares them."""
    records = _install(tmp_path, monkeypatch)
    post_activation.run(
        tuple(
            post_activation.Job(name=name, module=name)
            for name in ("one", "two", "three")
        ),
        package=_PACKAGE,
    )
    assert [entry["module"] for entry in _records(records)] == [
        "one",
        "two",
        "three",
    ]


def test_an_unimportable_package_is_a_hard_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A job list whose package cannot be resolved fails instead of guessing."""
    monkeypatch.delitem(sys.modules, "a_package_that_is_not_importable", raising=False)
    with pytest.raises(post_activation.PostActivationError) as raised:
        post_activation.run(
            (post_activation.Job(name="orphan", module="job"),),
            package="a_package_that_is_not_importable",
        )
    assert "a_package_that_is_not_importable" in str(raised.value)


def test_job_is_frozen_and_hashable() -> None:
    """A job is an immutable, hashable record with an empty default arg tuple."""
    job = post_activation.Job(name="one", module="module")
    assert job.args == ()
    assert job == post_activation.Job(name="one", module="module")
    assert len({job, post_activation.Job(name="one", module="module")}) == 1
    for attribute in ("name", "module", "args"):
        with pytest.raises(FrozenInstanceError):
            setattr(job, attribute, ())
