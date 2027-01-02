"""One behavioural test per macOS activation step."""

import json
import os
import re
import shutil
import subprocess
import sys
import time
from collections.abc import Sequence
from pathlib import Path

import pytest

from nucleus.core import process, stream
from nucleus_macos import (
    _support,
    build_ntfs3g,
    charge_limit,
    finder_sidebar,
    gui_env,
    icloud_exclusions,
    input_config,
    install_rosetta,
    launch_services,
    passwords_defaults,
    preflight_privacy,
    purge_preferences,
    raycast,
    relaunch_desktop_services,
    reload_dock,
    reload_user_preferences,
    safari_defaults,
    sf_symbols,
    spotlight,
    universal_access,
)
from tests.src.nucleus_macos._steps import answer, record

"""Public API of this test module (empty)."""
__all__ = ()

"""The macOS tools this suite drives, which only macOS has.

WHY: each test drives a MacBook activation step, and the tools those steps call
are the macOS ones: ``defaults``, ``plutil``, ``xattr``, ``mdfind``, and the
``/usr/local/bin`` farm. None of them exists on another host.
"""
pytestmark = pytest.mark.skipif(
    sys.platform != "darwin",
    reason="the step drives defaults, plutil, xattr, mdfind, and /usr/local/bin",
)


def _fake_mysides(tmp_path: Path) -> Path:
    """Write an executable stand-in so the availability check passes."""
    mysides = tmp_path / "mysides"
    mysides.write_text("", encoding="utf-8")
    mysides.chmod(0o755)
    return mysides


def test_raycast_creates_and_protects_aliases(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An alias is created once and the immutable flag is set."""
    monkeypatch.setenv("HOME", str(tmp_path))
    target = tmp_path / "Safari.app"
    target.mkdir()
    monkeypatch.setattr(raycast, "_ALIASES", (("Safari (English).app", str(target)),))
    recorded = record(monkeypatch)
    assert raycast.run(()) == 0
    link = tmp_path / "Applications/Nucleus App Aliases/Safari (English).app"
    assert link.is_symlink()
    assert recorded.calls == [(_support.CHFLAGS, "-h", "uchg", str(link))]
    assert raycast.run(()) == 0


def test_sf_symbols_writes_sorted_unique(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The generated list filters placeholders, sorts, and does not rewrite."""
    monkeypatch.setenv("NUCLEUS_USER_ROOT", str(tmp_path))
    responses = {
        "plutil": answer(
            ("plutil",),
            0,
            "zzz\n0.circle\n2F45143C03184F9D85936BB967922E8F\n",
        )
    }
    recorded = record(monkeypatch, responses)
    assert sf_symbols.run(("plutil", "grep", "sort", "cmp")) == 0
    output = tmp_path / "state/sf-symbols.txt"
    assert output.read_text(encoding="utf-8") == "0.circle\nzzz\n"
    assert len(recorded.calls) == 2
    first = output.stat().st_mtime_ns
    assert sf_symbols.run(("plutil", "grep", "sort", "cmp")) == 0
    assert output.stat().st_mtime_ns == first


def test_sf_symbols_extracts_each_bundle_directly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Both bundles are read with ``plutil -extract symbols raw``, never ``plutil -p``."""
    monkeypatch.setenv("NUCLEUS_USER_ROOT", str(tmp_path))
    recorded = record(monkeypatch, {"plutil": answer(("plutil",), 0, "")})
    assert sf_symbols.run(("plutil", "grep", "sort", "cmp")) == 0
    bundles = ("CoreGlyphs.bundle", "CoreGlyphsPrivate.bundle")
    assert len(recorded.calls) == len(bundles)
    for call, bundle in zip(recorded.calls, bundles, strict=True):
        assert call[:6] == ("plutil", "-extract", "symbols", "raw", "-o", "-")
        assert call[6].endswith(f"{bundle}/Contents/Resources/name_availability.plist")
        assert "-p" not in call


def test_sf_symbols_refuses_an_incomplete_tool_list(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A missing tool is a hard usage failure, and writes nothing."""
    monkeypatch.setenv("NUCLEUS_USER_ROOT", str(tmp_path))
    with pytest.raises(_support.ActivationError):
        sf_symbols.run(("plutil", "grep", "sort"))
    assert (
        "usage: macos-generate-sf-symbols <plutil> <grep> <sort> <cmp>"
        in capsys.readouterr().err
    )
    assert not (tmp_path / "state").exists()


def test_sf_symbols_extracts_the_installed_framework(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The live framework still answers the extraction with a large, clean list."""
    monkeypatch.setenv("NUCLEUS_USER_ROOT", str(tmp_path))
    tools = tuple(shutil.which(tool) or tool for tool in ("grep", "sort", "cmp"))
    assert sf_symbols.run((_support.PLUTIL, *tools)) == 0
    lines = (tmp_path / "state/sf-symbols.txt").read_text(encoding="utf-8").splitlines()
    assert len(lines) > 10000
    assert lines == sorted(set(lines))
    assert not any(re.match(r"^[0-9A-F]{32}", line) for line in lines)


def test_spotlight_marks_directories(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only directories whose name is configured get the marker."""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("SPOTLIGHT_EXCLUDED_DIR_NAMES", "node_modules")
    wanted = tmp_path / "dev" / "node_modules"
    other = tmp_path / "dev" / "src"
    wanted.mkdir(parents=True)
    other.mkdir()
    assert spotlight.run(()) == 0
    assert (wanted / ".metadata_never_index").is_file()
    assert not (other / ".metadata_never_index").exists()
    assert spotlight.run(()) == 0


def test_spotlight_explains_a_refused_marker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A refused marker write reaches the Full Disk Access guide and ``fail``."""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("SPOTLIGHT_EXCLUDED_DIR_NAMES", "node_modules")
    (tmp_path / "dev" / "node_modules").mkdir(parents=True)
    original = Path.touch

    def refuse(self: Path, mode: int = 0o666, exist_ok: bool = True) -> None:
        """Refuse the marker the way a missing grant does."""
        if self.name == ".metadata_never_index":
            raise PermissionError(1, "Operation not permitted", str(self))
        original(self, mode, exist_ok=exist_ok)

    monkeypatch.setattr(Path, "touch", refuse)
    with pytest.raises(_support.ActivationError):
        spotlight.run(())
    stderr = capsys.readouterr().err
    assert "Full Disk Access Required: Nucleus cannot write" in stderr
    assert "failed to create" in stderr


def test_icloud_exclusions_sets_xattr(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A matching directory is tagged and its children are not scanned."""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("NUCLEUS_LOG_DIR", str(tmp_path / "logs"))
    root = tmp_path / "Library/Mobile Documents/root"
    tagged = root / "skip"
    tagged.mkdir(parents=True)
    (tagged / "deep").mkdir()
    (root / "keep").mkdir()
    recorded = record(monkeypatch)
    document = json.dumps(["skip"])
    roots = json.dumps(["Library/Mobile Documents/root"])
    assert icloud_exclusions.run(("jq", "find", document, roots)) == 0
    assert recorded.calls == [
        (_support.XATTR, "-p", "com.apple.fileprovider.ignore#P", str(tagged)),
        (_support.XATTR, "-w", "com.apple.fileprovider.ignore#P", "1", str(tagged)),
    ]


def test_launch_services_registers_each_uti(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every UTI reaches ``duti`` in declared order."""
    recorded = record(monkeypatch)
    document = json.dumps([{"bundle_id": "com.example.viewer", "utis": ["a", "b"]}])
    assert launch_services.run(("duti", document)) == 0
    assert recorded.calls == [
        ("duti", "-s", "com.example.viewer", "a", "all"),
        ("duti", "-s", "com.example.viewer", "b", "all"),
    ]


def test_gui_env_composes_path_and_sets_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Managed entries are stripped, then prepend and append are joined once."""
    monkeypatch.setenv("PATH", "/managed:/usr/bin:/bin")
    monkeypatch.setattr(gui_env, "_REPO_ROOT_FILE", tmp_path / "repo-root")
    recorded = record(monkeypatch)
    assert gui_env.join_path(
        "/prepend", "/append", "/managed", "/managed:/usr/bin"
    ) == ("/prepend:/usr/bin:/append")
    assert gui_env.run(("/prepend", "/append", "/managed", "")) == 0
    assert recorded.calls == [
        ("/bin/launchctl", "getenv", "PATH"),
        ("/bin/launchctl", "setenv", "PATH", "/prepend:/usr/bin:/bin:/append"),
    ]


def test_gui_env_writes_the_persistent_user_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The activation's fifth argument updates the launchd user configuration."""
    monkeypatch.setattr(gui_env, "_REPO_ROOT_FILE", tmp_path / "repo-root")
    monkeypatch.setattr(_support, "console_user", lambda: None)
    recorded = record(
        monkeypatch,
        {"PlistBuddy": answer(("PlistBuddy",), 0, "/old\n")},
    )
    assert gui_env.run(("/prepend", "/append", "/managed", "", "/desired")) == 0
    assert recorded.calls[-1] == (
        "/bin/launchctl",
        "config",
        "user",
        "path",
        "/desired",
    )
    assert "REBOOT REQUIRED" in capsys.readouterr().out


def test_gui_env_leaves_an_up_to_date_user_path_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An already-converged persistent PATH is reported and not rewritten."""
    monkeypatch.setattr(gui_env, "_REPO_ROOT_FILE", tmp_path / "repo-root")
    recorded = record(
        monkeypatch,
        {"PlistBuddy": answer(("PlistBuddy",), 0, "/desired\n")},
    )
    assert gui_env.run(("/prepend", "/append", "/managed", "", "/desired")) == 0
    assert (
        "/bin/launchctl",
        "config",
        "user",
        "path",
        "/desired",
    ) not in recorded.calls


def test_reload_user_preferences_activates_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The preference reload is one activateSettings call."""
    recorded = record(monkeypatch)
    assert reload_user_preferences.run(()) == 0
    assert recorded.calls == [(_support.ACTIVATE_SETTINGS, "-u")]


def test_finder_sidebar_reconciles(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Managed favorites are added and the reported order is verified."""
    monkeypatch.setenv("HOME", str(tmp_path))
    mysides = _fake_mysides(tmp_path)
    document = json.dumps(
        [
            {"name": "Projects", "url": "file:///tmp/projects"},
            {"name": "Notes", "url": "file:///tmp/notes"},
        ]
    )
    recorded = record(monkeypatch, {"mysides": answer(("mysides",), 0, "")})
    assert (
        finder_sidebar.run((document, "jq", str(mysides), "Projects|Notes", "2")) == 0
    )
    assert (str(mysides), "add", "Projects", "file:///tmp/projects") in recorded.calls
    assert (str(mysides), "add", "Notes", "file:///tmp/notes") in recorded.calls
    assert [call for call in recorded.calls if call[:2] == (str(mysides), "list")] == [
        (str(mysides), "list")
    ]


def test_finder_sidebar_lists_once_and_applies_only_the_delta(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Existing favorites survive, extras are removed, and only missing ones are added."""
    monkeypatch.setenv("HOME", str(tmp_path))
    mysides = _fake_mysides(tmp_path)
    document = json.dumps(
        [
            {"name": "Projects", "url": "file:///tmp/projects"},
            {"name": "Notes", "url": "file:///tmp/notes"},
        ]
    )
    listing = (
        "Projects -> file:///tmp/projects/\n"
        "/ -> file:///\n"
        ".Trash -> file:///Users/tester/.Trash/\n"
    )
    recorded = record(monkeypatch, {"mysides": answer(("mysides",), 0, listing)})

    assert (
        finder_sidebar.run((document, "jq", str(mysides), "Projects|Notes", "2")) == 0
    )

    mysides_calls = [call for call in recorded.calls if call[0] == str(mysides)]
    assert [call for call in mysides_calls if call[1] == "list"] == [
        (str(mysides), "list")
    ]
    assert (str(mysides), "remove", "/") in mysides_calls
    assert (str(mysides), "remove", ".Trash") in mysides_calls
    assert (str(mysides), "add", "Notes", "file:///tmp/notes") in mysides_calls
    assert (
        str(mysides),
        "add",
        "Projects",
        "file:///tmp/projects",
    ) not in mysides_calls
    assert (str(mysides), "remove", "Projects") not in mysides_calls


def test_finder_sidebar_hides_every_mysides_probe_and_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A differing sidebar changes only the delta and every mysides child stays hidden."""
    monkeypatch.setenv("HOME", str(tmp_path))
    mysides = _fake_mysides(tmp_path)
    document = json.dumps(
        [
            {"name": "Projects", "url": "file:///tmp/projects"},
            {"name": "Notes", "url": "file:///tmp/notes"},
        ]
    )
    seen: list[tuple[tuple[str, ...], dict[str, object]]] = []

    def fake(argv: Sequence[str], **options: object) -> object:
        """Record one child invocation and answer a sidebar missing one favorite."""
        seen.append((tuple(argv), dict(options)))
        if tuple(argv[:2]) == (str(mysides), "list"):
            return answer(
                argv,
                0,
                "Projects -> file:///tmp/projects/\n/ -> file:///\n",
            )
        return answer(argv)

    monkeypatch.setattr(stream, "run", fake)
    assert (
        finder_sidebar.run((document, "jq", str(mysides), "Projects|Notes", "2")) == 0
    )
    mysides_calls = [
        (argv, options) for argv, options in seen if argv[0] == str(mysides)
    ]
    assert [argv for argv, _options in mysides_calls] == [
        (str(mysides), "list"),
        (str(mysides), "remove", "/"),
        (str(mysides), "add", "Notes", "file:///tmp/notes"),
    ]
    for _argv, options in mysides_calls:
        assert options["display"] is stream.Display.HIDDEN
        assert options["label"] == finder_sidebar.NAME
    captured = capsys.readouterr()
    assert "Could not find" not in captured.out + captured.err
    assert not any(
        "mysides:" in line for line in (captured.out + captured.err).splitlines()
    )


def test_finder_sidebar_reports_a_failed_listing_probe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A failed ``mysides list`` names its cause instead of an empty sidebar."""
    monkeypatch.setenv("HOME", str(tmp_path))
    mysides = _fake_mysides(tmp_path)
    document = json.dumps([{"name": "Projects", "url": "file:///tmp/projects"}])
    record(
        monkeypatch,
        {"mysides": answer(("mysides",), 3, "", "segmentation fault")},
    )
    with pytest.raises(_support.ActivationError):
        finder_sidebar.run((document, "jq", str(mysides), "Projects", "1"))
    assert "mysides list failed, exit 3: segmentation fault" in capsys.readouterr().err


def test_finder_sidebar_keeps_a_managed_user_named_favorite(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The post-add default cleanup never removes a managed favorite."""
    monkeypatch.setenv("HOME", str(tmp_path))
    mysides = _fake_mysides(tmp_path)
    document = json.dumps([{"name": "tester", "url": "file:///Users/tester"}])
    recorded = record(
        monkeypatch,
        {
            "mysides": answer(
                ("mysides",),
                0,
                "/ -> file:///\ntester -> file:///Users/tester/\n",
            )
        },
    )
    assert finder_sidebar.run((document, "jq", str(mysides), "tester", "1")) == 0
    assert (str(mysides), "remove", "/") in recorded.calls
    assert (str(mysides), "remove", "tester") not in recorded.calls
    assert (str(mysides), "add", "tester", "file:///Users/tester") not in recorded.calls


def test_finder_sidebar_rejects_a_bad_managed_count(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A non-numeric managed count fails with one error line, before any change."""
    monkeypatch.setenv("HOME", str(tmp_path))
    mysides = _fake_mysides(tmp_path)
    recorded = record(monkeypatch)
    document = json.dumps([{"name": "Projects", "url": "file:///tmp/projects"}])
    with pytest.raises(_support.ActivationError):
        finder_sidebar.run((document, "jq", str(mysides), "Projects", "two"))
    assert "managed-count must be a whole number" in capsys.readouterr().err
    assert recorded.calls == []


def test_finder_sidebar_explains_a_refused_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A refused directory write reaches the Full Disk Access guide and ``fail``."""
    monkeypatch.setenv("HOME", str(tmp_path))
    mysides = _fake_mysides(tmp_path)
    document = json.dumps(
        [{"name": "Documents", "url": "file:///Users/tester/Documents"}]
    )
    original = Path.mkdir

    def refuse(
        self: Path, mode: int = 0o777, parents: bool = False, exist_ok: bool = False
    ) -> None:
        """Refuse the managed directory the way a missing grant does."""
        if self == tmp_path / "Documents":
            raise PermissionError(1, "Operation not permitted", str(self))
        original(self, mode, parents=parents, exist_ok=exist_ok)

    monkeypatch.setattr(Path, "mkdir", refuse)
    with pytest.raises(_support.ActivationError):
        finder_sidebar.run((document, "jq", str(mysides), "Documents", "1"))
    stderr = capsys.readouterr().err
    assert "Full Disk Access Required: Nucleus cannot write" in stderr
    assert "failed to create" in stderr


def test_finder_sidebar_leaves_a_dangling_symlink_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A symlink whose target is missing is left in place, not created over."""
    monkeypatch.setenv("HOME", str(tmp_path))
    mysides = _fake_mysides(tmp_path)
    link = tmp_path / "dev"
    link.symlink_to(tmp_path / "missing")
    document = json.dumps([{"name": "dev", "url": "file:///Users/tester/dev"}])
    record(
        monkeypatch,
        {"mysides": answer(("mysides",), 0, "dev -> file:///Users/tester/dev\n")},
    )
    assert finder_sidebar.run((document, "jq", str(mysides), "dev", "1")) == 0
    assert link.is_symlink()


def test_relaunch_desktop_services_refreshes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The desktop services restart before the best-effort reconcile."""
    monkeypatch.setenv("HOME", str(tmp_path))
    mysides = _fake_mysides(tmp_path)
    recorded = record(
        monkeypatch, {"mysides": answer(("mysides",), 0, "Projects -> x\n")}
    )
    document = json.dumps([{"name": "Projects", "url": "file:///tmp/projects"}])
    assert relaunch_desktop_services.run((document, "jq", str(mysides))) == 0
    assert recorded.calls[0][0] == "/usr/bin/id"
    assert (str(mysides), "add", "Projects", "file:///tmp/projects") in recorded.calls


def test_relaunch_desktop_services_reports_a_failed_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A failing ``id -u`` becomes one error line, not a traceback."""
    monkeypatch.setenv("HOME", str(tmp_path))
    mysides = _fake_mysides(tmp_path)
    record(monkeypatch, {"id": answer(("id",), 1, "", "no such user")})
    document = json.dumps([])
    with pytest.raises(_support.ActivationError):
        relaunch_desktop_services.run((document, "jq", str(mysides)))
    assert "/usr/bin/id -u produced no value, exit 1: no such user" in (
        capsys.readouterr().err
    )


def test_purge_preferences_deletes_managed_domains(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A healthy store lets the purge remove each variant's plists."""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("NIX_STORE_BIN", "nix-store")
    monkeypatch.setenv("MANAGED_PREF_DOMAINS", "com.example NSGlobalDomain")
    preferences = tmp_path / "Library/Preferences"
    by_host = preferences / "ByHost"
    preferences.mkdir(parents=True)
    by_host.mkdir()
    (preferences / "com.example.plist").write_text("", encoding="utf-8")
    (preferences / ".GlobalPreferences.plist").write_text("", encoding="utf-8")
    (by_host / "NSGlobalDomain.abc.plist").write_text("", encoding="utf-8")
    recorded = record(monkeypatch)
    assert purge_preferences.run(()) == 0
    assert not (preferences / "com.example.plist").exists()
    assert not (preferences / ".GlobalPreferences.plist").exists()
    assert not (by_host / "NSGlobalDomain.abc.plist").exists()
    assert ("nix-store", "--verify", "--check-contents") in recorded.calls


def test_input_config_preserves_value_binding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An existing value binding survives and a missing entry is seeded."""
    plist = tmp_path / "full.plist"
    plist.write_text(_PLIST, encoding="utf-8")
    monkeypatch.setenv("NUCLEUS_HOTKEY_PLIST", str(plist))
    monkeypatch.setenv("NUCLEUS_HOTKEY_TMPDIR", str(tmp_path))
    input_config.enable_symbolic_hotkey("60", input_config._HOTKEYS[0][1])
    enabled = _plutil(plist, "AppleSymbolicHotKeys.60.enabled")
    kind = _plutil(plist, "AppleSymbolicHotKeys.60.value.type")
    assert enabled == "true"
    assert kind == "standard"


def test_passwords_defaults_writes_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every PassKit key is written with its explicit scalar type."""
    recorded = record(monkeypatch)
    assert passwords_defaults.run(()) == 0
    assert (
        _support.DEFAULTS,
        "write",
        "com.apple.PassKit.policy",
        "SetupVerificationCodesEnabled",
        "-bool",
        "true",
    ) in recorded.calls


def test_safari_defaults_writes_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every Safari key is written with its explicit scalar type."""
    recorded = record(monkeypatch)
    assert safari_defaults.run(()) == 0
    assert (
        _support.DEFAULTS,
        "write",
        "com.apple.Safari",
        "IncludeDevelopMenu",
        "-bool",
        "true",
    ) in recorded.calls


def test_universal_access_writes_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every Accessibility key is written with its explicit scalar type."""
    recorded = record(monkeypatch)
    assert universal_access.run(()) == 0
    assert (
        _support.DEFAULTS,
        "write",
        "com.apple.universalaccess",
        "cursorSize",
        "-float",
        "1.33",
    ) in recorded.calls


def test_preflight_privacy_probes_and_exits_cleanly(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The probe writes and deletes one throwaway key."""
    recorded = record(monkeypatch)
    assert preflight_privacy.run(("/repo",)) == 0
    assert (
        "/usr/bin/defaults",
        "write",
        "com.apple.universalaccess",
        "NucleusActivationProbe",
        "-bool",
        "false",
    ) in recorded.calls
    assert (
        "/usr/bin/defaults",
        "delete",
        "com.apple.universalaccess",
        "NucleusActivationProbe",
    ) in recorded.calls
    assert "checking macOS privacy permissions" in capsys.readouterr().out


def test_reload_dock_restarts_dock(monkeypatch: pytest.MonkeyPatch) -> None:
    """The Dock reload is one killall call."""
    recorded = record(monkeypatch)
    assert reload_dock.run(()) == 0
    assert recorded.calls == [(_support.KILLALL, "Dock")]


"""A symbolic-hotkey plist with one existing value binding."""
_PLIST = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>AppleSymbolicHotKeys</key>
  <dict>
    <key>60</key>
    <dict>
      <key>enabled</key><false/>
      <key>value</key>
      <dict>
        <key>parameters</key><array><integer>32</integer><integer>49</integer><integer>262144</integer></array>
        <key>type</key><string>standard</string>
      </dict>
    </dict>
  </dict>
</dict>
</plist>
"""


def _plutil(plist: Path, key: str) -> str:
    """Read one plist key with the real macOS tool."""
    completed = subprocess.run(
        ("/usr/bin/plutil", "-extract", key, "raw", str(plist)),
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0
    return completed.stdout.strip()


def test_charge_limit_skips_a_headless_session(monkeypatch: pytest.MonkeyPatch) -> None:
    """No console session warns and succeeds, because nothing is misconfigured."""
    monkeypatch.setattr(_support, "console_user", lambda: None)
    assert charge_limit.run(()) == 0


def test_charge_limit_reports_a_missing_tool(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A machine with neither the CLI nor the app warns instead of failing."""
    monkeypatch.setattr(
        _support, "console_user", lambda: _support.ConsoleUser("501", "someone")
    )
    monkeypatch.setattr(charge_limit, "_battery_cli", lambda: None)
    monkeypatch.setattr(charge_limit, "_BATTERY_APP", tmp_path / "absent.app")
    assert charge_limit.run(()) == 0
    assert "no supported battery charge-limit tool found" in capsys.readouterr().err


def test_charge_limit_runs_maintain_as_the_console_user(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The helper runs as the console user with -H and an inherited terminal."""
    cli = tmp_path / "battery"
    cli.write_text("", encoding="utf-8")
    monkeypatch.setattr(
        _support, "console_user", lambda: _support.ConsoleUser("501", "someone")
    )
    monkeypatch.setattr(charge_limit, "_battery_cli", lambda: cli)
    recorded: list[tuple[tuple[str, ...], dict[str, object]]] = []

    def fake_run(argv: Sequence[str], **options: object) -> process.Completed:
        """Record one child invocation and report success."""
        recorded.append((tuple(argv), options))
        return process.Completed(argv=tuple(argv), returncode=0, stdout="", stderr="")

    monkeypatch.setattr(charge_limit.stream, "run", fake_run)
    assert charge_limit.run(()) == 0
    assert len(recorded) == 1
    argv, options = recorded[0]
    assert argv == (
        "/usr/bin/sudo",
        "-H",
        "-u",
        "someone",
        str(cli),
        "maintain",
        "80",
    )
    assert options["display"] is stream.Display.LIVE
    assert options["label"] == "charge-limit"
    assert options["stdio"] is stream.Stdio.INHERIT
    assert options["check"] is False


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="The daemon-forking pipe regression uses POSIX process groups and signals.",
)
def test_charge_limit_grandchild_does_not_hang_return(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A daemon grandchild holding the terminal pipe cannot hang the return."""
    cli = tmp_path / "charge-limit"
    cli.write_text(
        "#!/bin/sh\n(sleep 12) &\nexit 0\n",
        encoding="utf-8",
    )
    cli.chmod(0o755)
    monkeypatch.setattr(
        _support, "console_user", lambda: _support.ConsoleUser("501", "someone")
    )
    monkeypatch.setattr(charge_limit, "_battery_cli", lambda: cli)
    real_run = charge_limit.stream.run

    def strip_sudo(argv: Sequence[str], **options: object) -> process.Completed:
        """Drop the sudo hop so the real nohup script runs as this test user."""
        assert argv[:5] == ("/usr/bin/sudo", "-H", "-u", "someone", str(cli))
        assert options == {
            "display": stream.Display.LIVE,
            "label": "charge-limit",
            "stdio": stream.Stdio.INHERIT,
            "check": False,
        }
        return real_run(
            argv[4:],
            display=stream.Display.LIVE,
            label="charge-limit",
            stdio=stream.Stdio.INHERIT,
            check=False,
        )

    monkeypatch.setattr(charge_limit.stream, "run", strip_sudo)
    started = time.monotonic()
    assert charge_limit.run(()) == 0
    elapsed = time.monotonic() - started
    assert elapsed < 10.0, f"charge-limit waited {elapsed:.1f}s on the grandchild"


def test_ntfs3g_gui_env_rosetta_commands_stream(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """NTFS, GUI environment, and Rosetta children stream live with labels."""
    log = tmp_path / "build.log"
    assert (
        build_ntfs3g._exec(
            (sys.executable, "-c", "print('stage-marker')"),
            tmp_path,
            dict(os.environ),
            log,
        )
        == 0
    )
    captured = capsys.readouterr()
    assert captured.err == ""
    assert "ntfs-3g: stage-marker\n" in captured.out
    assert log.read_text(encoding="utf-8") == "ntfs-3g: stage-marker\n"

    assert gui_env.run_all_vars("echo gui-env-marker") is None
    captured = capsys.readouterr()
    assert captured.err == ""
    assert "gui-env: gui-env-marker\n" in captured.out

    softwareupdate = tmp_path / "softwareupdate"
    softwareupdate.write_text(
        "#!/bin/sh\nprintf 'rosetta-marker\\n'\n", encoding="utf-8"
    )
    softwareupdate.chmod(0o755)
    monkeypatch.setattr(install_rosetta, "SOFTWAREUPDATE", str(softwareupdate))
    monkeypatch.setattr(
        install_rosetta._support,
        "run",
        lambda _argv, **_options: process.Completed(
            argv=("/usr/sbin/pkgutil",), returncode=1, stdout="", stderr="No receipt"
        ),
    )
    assert install_rosetta.run(()) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    assert "rosetta: rosetta-marker\n" in captured.out
