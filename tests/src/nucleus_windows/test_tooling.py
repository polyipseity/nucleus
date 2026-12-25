"""Pin the sccache cache and the pre-flight tool check."""

from collections.abc import Sequence
from pathlib import Path

import pytest

from nucleus.core import jsonio, process, stream
from nucleus_windows import tooling

"""Public API of this test module (empty)."""
__all__ = ()

"""The cache directory the defaults resolve to."""
_CACHE = "C:\\Users\\admin\\AppData\\Local\\Mozilla\\sccache"

"""The missing-tool line printed before exiting with status 1."""
_MISSING = (
    "check: error: {name} is required but was not found. "
    "Run bootstrap or nucleus apply to install it.\n"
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

    monkeypatch.setattr(stream, "run", run)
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
    """The default cache directory joins ``Mozilla\\sccache`` below ``%LOCALAPPDATA%``."""
    assert (
        tooling.sccache_cache_dir({"LOCALAPPDATA": "C:\\Users\\admin\\AppData\\Local"})
        == _CACHE
    )


def test_an_unset_local_app_data_raises_the_null_path_text() -> None:
    """An unset ``LOCALAPPDATA`` raises an error naming the null path."""
    with pytest.raises(tooling.ToolingError) as raised:
        tooling.sccache_cache_dir({})
    assert str(raised.value) == (
        "Cannot bind argument to parameter 'Path' because it is null."
    )


def test_a_blank_local_app_data_raises_the_empty_path_text() -> None:
    """A blank value raises the same error, naming an empty string."""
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
    """A refused stop changes nothing, so the cache is still cleared."""

    def run(argv: Sequence[str], **_options: object) -> process.Completed:
        """Refuse the stop the way a host with no running server does."""
        assert argv[0] == "/bin/sccache"
        return process.Completed(argv=tuple(argv), returncode=1, stdout="", stderr="")

    monkeypatch.setattr(tooling.shutil, "which", lambda _name: "/bin/sccache")
    monkeypatch.setattr(stream, "run", run)
    cache = tmp_path / "sccache"
    cache.mkdir()
    (cache / "entry").write_bytes(b"cached")
    tooling.clear_sccache_cache({"SCCACHE_DIR": str(cache)})
    assert list(cache.iterdir()) == []


def test_an_absent_cache_dir_is_not_created(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An absent cache directory is not created."""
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
    """The type is matched without case, so ``module`` selects the module probe."""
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


def _declaration(root: Path) -> Path:
    """Return the WinGet package declaration path below ``root``."""
    return root / tooling._WINGET_PACKAGES


def test_the_package_registry_narrows_the_emitted_set(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The declared package ids reach WinGet as the enabled list."""
    declaration = _declaration(tmp_path)
    declaration.parent.mkdir(parents=True)
    jsonio.write_atomic(declaration, {"packages": ["A.A", "B.B", "A.A"]})
    assert tooling.enabled_packages(tmp_path, "apply") == ("A.A", "B.B")
    assert capsys.readouterr().out == (
        "apply: loaded 2 enabled WinGet packages from winget-packages.json\n"
    )


def test_an_absent_package_registry_keeps_every_package(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A missing declaration degrades to the full set and warns under the command."""
    declaration = _declaration(tmp_path)
    assert tooling.enabled_packages(tmp_path, "apply") == ()
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == (
        f"apply: warning: winget-packages.json not found at {declaration}, "
        "emitting all packages\n"
    )


def test_an_unreadable_package_registry_keeps_every_package(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A malformed declaration degrades the same way, and says so."""
    declaration = _declaration(tmp_path)
    declaration.parent.mkdir(parents=True)
    declaration.write_text("{", encoding="utf-8")
    assert tooling.enabled_packages(tmp_path, "apply") == ()
    assert capsys.readouterr().err == (
        "apply: warning: winget-packages.json parse failed, emitting all packages\n"
    )


def test_a_packages_document_without_a_list_keeps_every_package(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A document that parses but carries no array is still unreadable for this."""
    declaration = _declaration(tmp_path)
    declaration.parent.mkdir(parents=True)
    jsonio.write_atomic(declaration, {"packages": "A.A"})
    assert tooling.enabled_packages(tmp_path, "apply") == ()
    assert "emitting all packages" in capsys.readouterr().err


def test_the_newest_matching_winget_package_wins(tmp_path: Path) -> None:
    """The reverse-sorted match selects the newest package directory."""
    packages = tmp_path / "Microsoft" / "WinGet" / "Packages"
    (packages / "Vendor.Tool_1.0").mkdir(parents=True)
    (packages / "Vendor.Tool_2.0").mkdir()
    (packages / "Other_9.0").mkdir()
    assert tooling.newest_winget_package(
        "Vendor.Tool_*", {"LOCALAPPDATA": str(tmp_path)}
    ) == (packages / "Vendor.Tool_2.0")


def test_an_absent_winget_package_answers_none(tmp_path: Path) -> None:
    """No matching package directory is not an error to the lookup."""
    assert (
        tooling.newest_winget_package("Vendor.Tool_*", {"LOCALAPPDATA": str(tmp_path)})
        is None
    )


def test_winget_lookup_without_local_app_data_is_a_hard_error() -> None:
    """An unset ``LOCALAPPDATA`` is refused instead of reading a relative path."""
    with pytest.raises(tooling.ToolingError, match="LOCALAPPDATA"):
        tooling.newest_winget_package("Vendor.Tool_*", {})


def test_a_winget_package_file_is_found_only_as_a_file(tmp_path: Path) -> None:
    """The lookup answers only an existing file inside the newest package."""
    package = tmp_path / "Microsoft" / "WinGet" / "Packages" / "Vendor.Tool_1.0"
    (package / "subdir").mkdir(parents=True)
    executable_file = package / "tool.exe"
    executable_file.write_text("", encoding="utf-8")
    environ = {"LOCALAPPDATA": str(tmp_path)}
    assert tooling.winget_package_file("Vendor.Tool_*", "tool.exe", environ) == str(
        executable_file
    )
    assert tooling.winget_package_file("Vendor.Tool_*", "missing.exe", environ) == ""
    assert tooling.winget_package_file("Vendor.Tool_*", "subdir", environ) == ""
    assert tooling.winget_package_file("Absent_*", "tool.exe", environ) == ""
