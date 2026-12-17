"""Pin the sccache cache port and the pre-flight tool check."""

from collections.abc import Sequence
from pathlib import Path

import pytest

from nucleus.core import process
from nucleus_windows import tooling

"""Public API of this test module (empty)."""
__all__ = ()

"""The cache directory the defaults resolve to."""
_CACHE = "C:\\Users\\admin\\AppData\\Local\\Mozilla\\sccache"

"""The missing-tool line the original wrote before exiting with status 1."""
_MISSING = (
    "check: error: {name} is required but was not found. "
    "Run bootstrap or nucleus-apply to install it.\n"
)


def _completed(stdout: str = "") -> process.Completed:
    """Return a canned child result."""
    return process.Completed(argv=(), returncode=0, stdout=stdout, stderr="")


def _children(
    monkeypatch: pytest.MonkeyPatch,
    *,
    sccache: str | None = None,
    stdout: str = "",
) -> list[tuple[str, ...]]:
    """Answer the ``PATH`` probe and record every child argv."""
    monkeypatch.setattr(tooling.shutil, "which", lambda _name: sccache)
    calls: list[tuple[str, ...]] = []

    def run(argv: Sequence[str], **_options: object) -> process.Completed:
        """Record ``argv`` and answer the canned result."""
        calls.append(tuple(argv))
        return _completed(stdout)

    monkeypatch.setattr(process, "run", run)
    return calls


def test_a_configured_cache_dir_wins() -> None:
    """``SCCACHE_DIR`` is returned exactly as the environment spells it."""
    assert (
        tooling.sccache_cache_dir({"SCCACHE_DIR": "D:\\cache", "LOCALAPPDATA": "C:\\x"})
        == "D:\\cache"
    )


def test_a_blank_cache_dir_falls_through_to_the_default() -> None:
    """A blank ``SCCACHE_DIR`` is falsy, so the default is joined instead."""
    assert tooling.sccache_cache_dir({"SCCACHE_DIR": "", "LOCALAPPDATA": "C:\\x"}) == (
        "C:\\x\\Mozilla\\sccache"
    )


def test_the_default_cache_dir_joins_below_local_app_data() -> None:
    """``Join-Path`` put ``Mozilla\\sccache`` below ``%LOCALAPPDATA%``."""
    assert (
        tooling.sccache_cache_dir({"LOCALAPPDATA": "C:\\Users\\admin\\AppData\\Local"})
        == _CACHE
    )


def test_an_unset_local_app_data_raises_the_join_path_text() -> None:
    """A null ``-Path`` threw, so the null is named."""
    with pytest.raises(tooling.ToolingError) as raised:
        tooling.sccache_cache_dir({})
    assert str(raised.value) == (
        "Cannot bind argument to parameter 'Path' because it is null."
    )


def test_a_blank_local_app_data_raises_the_join_path_text() -> None:
    """A blank value is the same failure, named as an empty string."""
    with pytest.raises(tooling.ToolingError) as raised:
        tooling.sccache_cache_dir({"LOCALAPPDATA": ""})
    assert str(raised.value) == (
        "Cannot bind argument to parameter 'Path' because it is an empty string."
    )


def test_a_missing_sccache_warns_and_skips(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An uninstalled tool has no cache, so nothing is stopped or deleted."""
    calls = _children(monkeypatch)
    tooling.clear_sccache_cache({})
    assert calls == []
    assert capsys.readouterr().err == (
        "sccache: warning: sccache not installed; skipping sccache cache gc\n"
    )


def test_clearing_stops_the_server_then_deletes_the_cache_contents(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The stop precedes the delete, and the cache directory itself survives."""
    cache = tmp_path / "sccache"
    (cache / "nested").mkdir(parents=True)
    (cache / "nested" / "blob").write_bytes(b"cached")
    (cache / "entry").write_bytes(b"cached")
    calls = _children(monkeypatch, sccache="/bin/sccache")
    tooling.clear_sccache_cache(
        {"SCCACHE_DIR": str(cache), "LOCALAPPDATA": str(tmp_path)}
    )
    assert calls == [("/bin/sccache", "--stop-server")]
    assert cache.is_dir()
    assert list(cache.iterdir()) == []
    assert capsys.readouterr().out == "sccache: clearing cache\n"


def test_a_stop_that_fails_still_deletes_the_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The original never read ``$LASTEXITCODE``, so a refused stop changes nothing."""

    def run(argv: Sequence[str], **_options: object) -> process.Completed:
        """Refuse the stop the way a host with no running server does."""
        assert argv[0] == "/bin/sccache"
        return process.Completed(argv=tuple(argv), returncode=1, stdout="", stderr="")

    monkeypatch.setattr(tooling.shutil, "which", lambda _name: "/bin/sccache")
    monkeypatch.setattr(process, "run", run)
    cache = tmp_path / "sccache"
    cache.mkdir()
    (cache / "entry").write_bytes(b"cached")
    tooling.clear_sccache_cache({"SCCACHE_DIR": str(cache)})
    assert list(cache.iterdir()) == []


def test_an_absent_cache_dir_is_not_created(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``Test-Path -PathType Container`` gated the delete, so nothing appears."""
    _children(monkeypatch, sccache="/bin/sccache")
    cache = tmp_path / "absent"
    tooling.clear_sccache_cache({"SCCACHE_DIR": str(cache)})
    assert not cache.exists()


def test_a_present_command_reports_nothing(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A resolved tool writes no line and raises nothing."""
    calls = _children(monkeypatch, sccache="/bin/packer")
    tooling.assert_tool_available("packer")
    assert calls == []
    assert capsys.readouterr().out == ""


def test_a_missing_command_prints_the_hint_and_exits_one(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The line is unprefixed, because it carries its own ``check: error:``."""
    _children(monkeypatch)
    with pytest.raises(SystemExit) as raised:
        tooling.assert_tool_available("packer")
    assert raised.value.code == 1
    assert capsys.readouterr().out == _MISSING.format(name="packer")


def test_a_present_module_is_listed_by_pwsh(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``Module`` probes ``Get-Module -ListAvailable`` in one PowerShell child."""
    calls = _children(monkeypatch, stdout="found\n")
    tooling.assert_tool_available("powershell-yaml", "Module")
    assert calls == [
        (
            process.executable("pwsh"),
            "-NoProfile",
            "-Command",
            (
                "if (Get-Module -ListAvailable -Name 'powershell-yaml') "
                "{ Write-Output 'found' }"
            ),
        )
    ]
    assert capsys.readouterr().out == ""


def test_a_missing_module_prints_the_hint_and_exits_one(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An empty listing is the missing tool, with the same text as a command."""
    _children(monkeypatch, stdout="\n")
    with pytest.raises(SystemExit) as raised:
        tooling.assert_tool_available("powershell-yaml", "Module")
    assert raised.value.code == 1
    assert capsys.readouterr().out == _MISSING.format(name="powershell-yaml")


def test_the_type_is_matched_without_case(monkeypatch: pytest.MonkeyPatch) -> None:
    """``ValidateSet`` ignored case, so ``module`` selects the module probe."""
    calls = _children(monkeypatch, stdout="found")
    tooling.assert_tool_available("powershell-yaml", "module")
    assert [call[0] for call in calls] == [process.executable("pwsh")]


def test_another_type_raises_the_parameter_binding_text() -> None:
    """A value outside the set is refused before any probe runs."""
    with pytest.raises(tooling.ToolingError) as raised:
        tooling.assert_tool_available("packer", "Package")
    assert str(raised.value) == (
        "Cannot validate argument on parameter 'Type'. "
        'The argument "Package" does not match the "Command,Module" pattern. '
        'Supply an argument that matches "Command,Module" and try the command again.'
    )
