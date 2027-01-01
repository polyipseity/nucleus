"""The ``nucleus utils dev-repos`` verb: its surface and its one document."""

import json
from pathlib import Path

import pytest

from nucleus_utils import dev_repos
from tests.src.nucleus_utils.support import invoke_utils

"""Public API of this test module (empty)."""
__all__: tuple[str, ...] = ()


def _document(value: object) -> str:
    """Return ``value`` as the JSON document argument the verb takes."""
    return json.dumps(value)


def test_help_prints_the_verb_surface(capsys: pytest.CaptureFixture[str]) -> None:
    """A bare invocation and ``--help`` are discoverable and harmless."""
    assert invoke_utils(dev_repos, ()) == 0
    assert invoke_utils(dev_repos, ("--help",)) == 0
    assert "provision" in capsys.readouterr().out


def test_an_unknown_verb_is_refused(capsys: pytest.CaptureFixture[str]) -> None:
    """An unknown verb names itself and exits non-zero."""
    assert invoke_utils(dev_repos, ("nope",)) == 2
    assert "unknown command 'nope'" in capsys.readouterr().err


def test_an_argument_count_mismatch_prints_usage(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The verb takes exactly four arguments and says so."""
    assert invoke_utils(dev_repos, ("provision", "home")) == 2
    assert "usage: nucleus utils dev-repos provision" in capsys.readouterr().err


def test_a_document_that_is_not_an_object_is_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A JSON array is not a devRepos document."""
    outcome = invoke_utils(
        dev_repos,
        ("provision", str(tmp_path), "/usr/bin/git", "", "[]"),
    )

    assert outcome == 1
    assert "expected a JSON object" in capsys.readouterr().err


def test_a_disabled_document_provisions_nothing(tmp_path: Path) -> None:
    """``enable: false`` returns before the dev directory is created."""
    document = _document({"enable": False, "repositories": [{"target": "dev/x"}]})

    outcome = invoke_utils(
        dev_repos, ("provision", str(tmp_path), "/usr/bin/git", "", document)
    )

    assert outcome == 0
    assert not (tmp_path / "dev").exists()


def test_every_reported_failure_reaches_the_closing_warning(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A declaration the verb cannot provision is reported, counted, and non-fatal."""
    document = _document(
        {
            "enable": True,
            "repositories": [{"name": "r", "target": "dev/r"}],
            "submoduleDirectories": [{"path": "dev/absent"}],
        }
    )

    outcome = invoke_utils(
        dev_repos, ("provision", str(tmp_path), "/usr/bin/git", "", document)
    )

    captured = capsys.readouterr()
    assert outcome == 0
    assert "'r' has neither symlink nor url configured" in captured.err
    assert "'dev/absent' does not exist" in captured.err
    assert "completed with non-fatal errors: 2, see messages above." in captured.err
    assert "completed provisioning dev repositories and submodules" in captured.out


def test_a_row_that_is_not_an_object_is_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A repository row must be an object rather than a string."""
    document = _document({"enable": True, "repositories": ["dev/x"]})

    outcome = invoke_utils(
        dev_repos, ("provision", str(tmp_path), "/usr/bin/git", "", document)
    )

    assert outcome == 1
    assert "'repositories' entry must be a JSON object" in capsys.readouterr().err


def test_a_repository_list_that_is_not_a_list_is_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``repositories`` must be an array rather than an object."""
    document = _document({"enable": True, "repositories": {"a": 1}})

    outcome = invoke_utils(
        dev_repos, ("provision", str(tmp_path), "/usr/bin/git", "", document)
    )

    assert outcome == 1
    assert "'repositories' must be a JSON array" in capsys.readouterr().err


def test_the_git_effect_keeps_both_streams(tmp_path: Path) -> None:
    """A failing git command reports its diagnostic rather than an empty string."""
    effects = dev_repos._effects("git", "")

    result = effects.git(("-C", str(tmp_path / "absent"), "status"))

    assert not result.ok
    assert result.output
