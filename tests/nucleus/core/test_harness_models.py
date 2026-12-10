"""The harness model slots: path resolution, then the merge that owns the shape."""

import pytest

from nucleus.core import harness_models, process

"""Public API of this module."""
__all__: tuple[str, ...] = ()


def _registry(*rows):
    """Return a registry document carrying ``rows``."""
    return {"harnesses": list(rows)}


def test_a_string_path_applies_to_every_host(tmp_path):
    """A plain string is not host-split."""
    resolved = harness_models.config_paths(
        _registry({"harness": "pi", "path": "~/.pi/models.json"}), "Windows", tmp_path
    )
    assert resolved == (
        harness_models.Harness(name="pi", path=tmp_path / ".pi" / "models.json"),
    )


def test_a_host_object_is_split_by_the_named_host(tmp_path):
    """A host-split path picks the entry for this host."""
    row = {"harness": "codex", "path": {"Windows": "C:/a.toml", "MacBook": "/b.toml"}}
    resolved = harness_models.config_paths(_registry(row), "Windows", tmp_path)
    assert resolved[0].path.as_posix() == "C:/a.toml"


def test_a_missing_host_entry_is_an_error(tmp_path):
    """A host the row does not name is refused rather than skipped."""
    row = {"harness": "codex", "path": {"MacBook": "/b.toml"}}
    with pytest.raises(
        harness_models.HarnessModelsError, match="no config path for host"
    ):
        harness_models.config_paths(_registry(row), "Windows", tmp_path)


def test_a_row_without_a_harness_id_is_an_error(tmp_path):
    """Every row must say which harness it describes."""
    with pytest.raises(harness_models.HarnessModelsError, match="no harness id"):
        harness_models.config_paths(_registry({"path": "~/x"}), "Windows", tmp_path)


def test_a_relative_path_is_refused(tmp_path):
    """A relative registry path would resolve against the cwd."""
    with pytest.raises(harness_models.HarnessModelsError, match="neither absolute"):
        harness_models.config_paths(
            _registry({"harness": "pi", "path": "relative/models.json"}),
            "Windows",
            tmp_path,
        )


def _repo(tmp_path):
    """Return a repo root carrying the registry and the merge tool."""
    repo = tmp_path / "repo"
    (repo / "src" / "modules" / "configs").mkdir(parents=True)
    (repo / "src" / "modules" / "configs" / "harness-models.json").write_text(
        '{"harnesses": [{"harness": "pi", "path": "~/.pi/models.json"}]}'
    )
    (repo / "src" / "scripts" / "agents").mkdir(parents=True)
    (repo / "src" / "scripts" / "agents" / "merge-harness-models.py").write_text(
        "# tool\n"
    )
    interpreter = tmp_path / "python.exe"
    interpreter.write_text("")
    return repo, interpreter


def test_the_merge_runs_once_with_every_harness(tmp_path):
    """The merge gets one ``--harness`` per resolved row."""
    repo, interpreter = _repo(tmp_path)
    seen: list[list[str]] = []

    def run(argv):
        """Record the merge argv and succeed."""
        seen.append(list(argv))
        return process.Completed(argv=tuple(argv), returncode=0, stdout="", stderr="")

    harness_models.converge(
        repo,
        "Windows",
        tmp_path / "home",
        enabled=True,
        python=interpreter,
        run=run,
    )
    assert seen[0][-2:] == ["--harness", "pi"]
    assert "--host" in seen[0]


def test_a_missing_config_directory_is_created(tmp_path):
    """The registry row is intent, so a missing directory never downgrades it."""
    repo, interpreter = _repo(tmp_path)
    home = tmp_path / "home"
    harness_models.converge(
        repo,
        "Windows",
        home,
        enabled=True,
        python=interpreter,
        run=lambda argv: process.Completed(
            argv=tuple(argv), returncode=0, stdout="", stderr=""
        ),
    )
    assert (home / ".pi").is_dir()


def test_a_failed_merge_is_an_error(tmp_path):
    """A non-zero merge stops the apply."""
    repo, interpreter = _repo(tmp_path)
    with pytest.raises(harness_models.HarnessModelsError, match="exited 3"):
        harness_models.converge(
            repo,
            "Windows",
            tmp_path / "home",
            enabled=True,
            python=interpreter,
            run=lambda argv: process.Completed(
                argv=tuple(argv), returncode=3, stdout="", stderr=""
            ),
        )


def test_a_missing_registry_is_an_error(tmp_path):
    """A registry that is not there is reported, never silently skipped."""
    interpreter = tmp_path / "python.exe"
    interpreter.write_text("")
    with pytest.raises(harness_models.HarnessModelsError, match="registry not found"):
        harness_models.converge(
            tmp_path / "repo",
            "Windows",
            tmp_path / "home",
            enabled=True,
            python=interpreter,
        )


def test_a_missing_interpreter_is_an_error(tmp_path):
    """The merge cannot run without an interpreter."""
    repo, _ = _repo(tmp_path)
    with pytest.raises(
        harness_models.HarnessModelsError, match="interpreter not found"
    ):
        harness_models.converge(
            repo,
            "Windows",
            tmp_path / "home",
            enabled=True,
            python=tmp_path / "absent.exe",
        )


def test_disable_reports_and_runs_nothing(tmp_path):
    """The disabled path neither reads the registry nor merges."""
    harness_models.converge(
        tmp_path / "repo",
        "Windows",
        tmp_path / "home",
        enabled=False,
        python=tmp_path / "unused",
        run=lambda argv: pytest.fail("must not merge"),
    )
