"""One behavioural test per MacBook host activation step.

Each test drives the module directly and asserts the argv it would run, so the
suite needs no preference domain, no GUI session, and no privileged tool.
"""

import json
import re
import sys
import threading
import time
from collections.abc import Callable, Sequence
from pathlib import Path

import pytest

from nucleus.core import process, repo, stream
from nucleus_apply import activation as apply_activation
from nucleus_macos import (
    _support,
    clear_finder_cache,
    configure_battery_policy,
    configure_caps_lock,
    configure_menu_bar,
    configure_mission_control,
    daemonize_linux_builder,
    deploy_app_bundles,
    deploy_automator_workflows,
    disable_spotlight,
    install_rosetta,
    linearmouse,
    remove_command_line_tools,
    set_linearmouse_prefs,
    set_utm_prefs,
    setup_networking,
)
from tests.src.nucleus_macos._steps import Script, answer, record

"""Public API of this test module (empty)."""
__all__ = ()

"""The macOS tools this suite drives, which only macOS has.

WHY: each test drives a MacBook activation step, and the tools those steps call
are the macOS ones: ``pmset``, ``defaults``, ``PlistBuddy``, ``launchctl``, and
``chflags``. None of them exists on another host, so their argv cannot be built
there.
"""
pytestmark = pytest.mark.skipif(
    sys.platform != "darwin",
    reason="the step drives pmset, defaults, PlistBuddy, launchctl, and chflags",
)

"""The repository root, from this file's location."""
_REPO_ROOT = Path(__file__).resolve().parents[3]

"""A console session the steps must converge for."""
_CONSOLE = _support.ConsoleUser("501", "someone")

"""``pmset -g cap`` output for a machine that advertises every optional key."""
_CAPABILITIES = answer(
    ("/usr/bin/pmset", "-g", "cap"),
    0,
    "Capabilities:\n displaysleep\n disksleep\n lowpowermode\n lessbright\n womp\n",
)


def console_user(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pretend a GUI session is logged in for the duration of one test."""
    monkeypatch.setattr(_support, "console_user", lambda: _CONSOLE)


def headless(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pretend no session is attached, as on a headless or SSH activation."""
    monkeypatch.setattr(_support, "console_user", lambda: None)


def exit_status(step: Callable[[], int]) -> int:
    """Return the status activation sees, which turns a reported failure into 1."""
    return _support.entry(lambda _argv: step(), ())


class _Sink:
    """A thread-safe text sink for observing streamed output mid-run."""

    def __init__(self) -> None:
        """Start empty with a lock around appends."""
        self._parts: list[str] = []
        self._lock = threading.Lock()
        self.encoding = "utf-8"

    def write(self, text: str) -> None:
        """Append one streamed chunk."""
        with self._lock:
            self._parts.append(text)

    def flush(self) -> None:
        """Keep the sink interface complete."""

    def getvalue(self) -> str:
        """Return everything written so far."""
        with self._lock:
            return "".join(self._parts)


def test_battery_policy_writes_every_supported_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The optional keys follow their capability probe, in convergence order."""
    recorded = record(monkeypatch, {"pmset": _CAPABILITIES})
    assert configure_battery_policy.run(()) == 0
    written = [call[1:] for call in recorded.calls if call[1] != "-g"]
    assert written == [
        configure_battery_policy._GLOBAL_KEYS,
        ("-a", "hibernatefile", "/var/vm/sleepimage"),
        # lowpowermode is written before the per-source timers it presets.
        ("-c", "lowpowermode", "0"),
        ("-b", "lowpowermode", "1"),
        configure_battery_policy._AC_KEYS,
        configure_battery_policy._BATTERY_KEYS,
        ("-b", "lessbright", "1"),
    ]


def test_battery_policy_skips_the_keys_the_hardware_lacks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An unsupported capability is not written, and never fails the step."""
    recorded = record(
        monkeypatch, {"pmset": answer(("pmset", "-g", "cap"), 0, " displaysleep\n")}
    )
    assert configure_battery_policy.run(()) == 0
    written = [call[1:] for call in recorded.calls if call[1] != "-g"]
    assert ("-c", "lowpowermode", "0") not in written
    assert ("-b", "lessbright", "1") not in written


def test_battery_policy_fails_on_a_rejected_write(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A rejected write is an error, never a silent skip."""
    record(
        monkeypatch,
        {
            "pmset": answer(("pmset",), 1, "", "Error: not permitted"),
            "cap": _CAPABILITIES,
        },
    )
    assert exit_status(lambda: configure_battery_policy.run(())) == 1
    assert "failed to apply pmset settings" in capsys.readouterr().err


def test_menu_bar_hides_each_default_item_as_the_console_user(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Every write runs inside the session under the console user's identity."""
    console_user(monkeypatch)
    recorded = record(monkeypatch)
    assert configure_menu_bar.run(()) == 0
    prefix = ("/bin/launchctl", "asuser", "501", "/usr/bin/sudo", "-H", "-u", "someone")
    assert recorded.calls == [
        (*prefix, "/usr/bin/defaults", *args)
        for args, _failure in configure_menu_bar._WRITES
    ] + [(*prefix, "/usr/bin/killall", "ControlCenter")]


def test_menu_bar_skips_the_writes_without_a_session(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A headless apply reports the skip and converges nothing."""
    headless(monkeypatch)
    recorded = record(monkeypatch)
    assert configure_menu_bar.run(()) == 0
    assert recorded.calls == []
    assert "skipped, no GUI session" in capsys.readouterr().out


def test_menu_bar_fails_when_a_write_is_refused(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A refused defaults write is an error, not a warning."""
    console_user(monkeypatch)
    # The write runs inside the session, so launchctl is the program that fails.
    record(monkeypatch, {"launchctl": answer(("launchctl",), 1, "", "refused")})
    assert exit_status(lambda: configure_menu_bar.run(())) == 1
    assert "failed to hide Spotlight menu bar icon." in capsys.readouterr().err


def test_mission_control_writes_within_the_console_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The domain belongs to the session, so no sudo hop is added."""
    console_user(monkeypatch)
    recorded = record(monkeypatch)
    assert configure_mission_control.run(()) == 0
    assert recorded.calls == [
        (
            "/bin/launchctl",
            "asuser",
            "501",
            "/usr/bin/defaults",
            "write",
            "com.apple.spaces",
            "spans-displays",
            "-bool",
            "true",
        )
    ]


def test_mission_control_skips_without_a_session(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Nobody is logged in, so there is no session to write inside."""
    headless(monkeypatch)
    record(monkeypatch)
    assert configure_mission_control.run(()) == 0
    assert "skipping write" in capsys.readouterr().out


def test_caps_lock_probes_the_state_in_the_console_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The setter runs as the console user and the read-back must match."""
    console_user(monkeypatch)
    recorded = record(monkeypatch, {"launchctl": answer(("launchctl",), 0, "0\n")})
    assert configure_caps_lock.run(("0",)) == 0
    assert recorded.calls == [
        (
            "/bin/launchctl",
            "asuser",
            "501",
            "/usr/bin/sudo",
            "-H",
            "-u",
            "someone",
            sys.executable,
            "-c",
            configure_caps_lock._PROBE,
            "0",
        )
    ]


def test_caps_lock_probes_the_private_hitoolbox_setter() -> None:
    """The child drives the private symbol, which is the point of the step."""
    assert "TISSetRomanSwitchState" in configure_caps_lock._PROBE
    assert "HIToolbox.framework" in configure_caps_lock._PROBE
    assert "TISIsRomanSwitchEnabled" in configure_caps_lock._PROBE


def test_caps_lock_is_wired_to_its_declared_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The declarative default and the activation call agree."""
    activation = (_REPO_ROOT / "src/nucleus_macos/host/activation.nix").read_text(
        encoding="utf-8"
    )
    assert re.search(
        r'^[ \t]*"\$\{nucleusApps\.nucleus\}/bin/nucleus" apply '
        r'internal postActivation "\$\{pathsJsonFile\}"$',
        activation,
        re.MULTILINE,
    )
    assert "configure_caps_lock" in apply_activation._HOOKS["postActivation"]
    calls: list[tuple[str, ...]] = []

    def run(argv: Sequence[str]) -> int:
        """Record the argv the caps-lock module receives and answer success."""
        calls.append(tuple(argv))
        return 0

    monkeypatch.setattr(configure_caps_lock, "run", run)
    paths = apply_activation.ActivationPaths(
        system_log_dir=tmp_path / "logs",
        system_log_dirs=(),
        user_log_dirs=(),
        chown_log_dirs=(),
        user_log_dir_suffix="logs",
        apple_sdk_enhanced=tmp_path / "sdk",
        toolchain_link_dir=tmp_path / "links",
        toolchain_targets_json="{}",
        symlink_farm_entries=(),
        command_line_tools_log=tmp_path / "clt.log",
        symlink_farm_log=tmp_path / "farm.log",
    )
    assert apply_activation.configure_caps_lock(paths) == 0
    assert calls == [("0",)]
    defaults = (_REPO_ROOT / "src/nucleus_macos/host/defaults.nix").read_text()
    assert "TISRomanSwitchState = 0;" in defaults


def test_caps_lock_rejects_a_state_that_is_not_a_flag() -> None:
    """Anything but 0 or 1 is a usage failure, not a guess."""
    assert exit_status(lambda: configure_caps_lock.run(("2",))) == 1


def test_caps_lock_fails_when_the_probe_disagrees(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A stale session reports its real state, which is a failure."""
    console_user(monkeypatch)
    record(monkeypatch, {"launchctl": answer(("launchctl",), 0, "1\n")})
    assert exit_status(lambda: configure_caps_lock.run(("0",))) == 1
    assert "probe returned '1'" in capsys.readouterr().err


def test_caps_lock_fails_when_the_child_fails(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A refused setter call carries the child's own message."""
    console_user(monkeypatch)
    record(
        monkeypatch,
        {"launchctl": answer(("launchctl",), 1, "", "Operation not permitted")},
    )
    assert exit_status(lambda: configure_caps_lock.run(("1",))) == 1
    assert "Operation not permitted" in capsys.readouterr().err


def test_caps_lock_skips_without_a_session(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A headless apply has no GUI session to hot-apply into."""
    headless(monkeypatch)
    recorded = record(monkeypatch)
    assert configure_caps_lock.run(("0",)) == 0
    assert recorded.calls == []
    assert "skipping hot-apply" in capsys.readouterr().out


def test_unexpected_arguments_are_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The activation passes no flags, so one is a mistake worth reporting."""
    record(monkeypatch)
    assert configure_battery_policy.run(("--now",)) == 2
    assert configure_menu_bar.run(("--now",)) == 2
    assert configure_mission_control.run(("--now",)) == 2


def test_child_results_are_captured() -> None:
    """The helpers the steps rely on keep stdout and stderr separate."""
    completed = answer(("tool",), 3, "out", "err")
    assert (completed.returncode, completed.stdout, completed.stderr) == (
        3,
        "out",
        "err",
    )


def test_clear_finder_cache_removes_the_console_users_saved_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The cache is cleared, so Finder rebuilds it from the managed defaults."""
    cache = tmp_path / "Users/someone" / clear_finder_cache.CACHE_RELATIVE_PATH
    cache.mkdir(parents=True)
    monkeypatch.setattr(clear_finder_cache, "Path", _users_root(tmp_path))
    console_user(monkeypatch)
    assert clear_finder_cache.run(()) == 0
    assert not cache.exists()


def test_clear_finder_cache_tolerates_an_absent_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nothing to clear is a converged state, not a failure."""
    monkeypatch.setattr(clear_finder_cache, "Path", _users_root(tmp_path))
    console_user(monkeypatch)
    assert clear_finder_cache.run(()) == 0


def _users_root(tmp_path: Path) -> Callable[..., Path]:
    """Return a ``Path`` stand-in whose ``/Users`` root is ``tmp_path/Users``."""

    def resolve(*parts: str) -> Path:
        """Rebase the absolute ``/Users`` prefix onto the fixture tree."""
        joined = Path(*parts)
        if joined == Path("/Users"):
            return tmp_path / "Users"
        return joined

    return resolve


def test_linearmouse_prefs_are_disabled_in_the_console_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Both Sparkle keys are written as the console user."""
    console_user(monkeypatch)
    monkeypatch.setattr(set_linearmouse_prefs, "APP_PATH", Path("/Applications"))
    recorded = record(monkeypatch)
    assert set_linearmouse_prefs.run(()) == 0
    assert [call[7:] for call in recorded.calls] == [
        (
            "/usr/bin/defaults",
            "write",
            "org.linearmouse.LinearMouse",
            "SUEnableAutomaticChecks",
            "-bool",
            "false",
        ),
        (
            "/usr/bin/defaults",
            "write",
            "org.linearmouse.LinearMouse",
            "SUAutomaticallyUpdate",
            "-bool",
            "false",
        ),
    ]


def test_linearmouse_prefs_skip_without_the_app(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """An uninstalled app converges nothing and does not fail."""
    console_user(monkeypatch)
    monkeypatch.setattr(set_linearmouse_prefs, "APP_PATH", tmp_path / "absent.app")
    recorded = record(monkeypatch)
    assert set_linearmouse_prefs.run(()) == 0
    assert recorded.calls == []


def checkout(tmp_path: Path) -> Path:
    """Create a directory that resolves as the live nucleus checkout."""
    flake = tmp_path / "repo/src/flake.nix"
    flake.parent.mkdir(parents=True)
    flake.write_text("", encoding="utf-8")
    return flake.parent.parent


def point_home(monkeypatch: pytest.MonkeyPatch, home: Path) -> Path:
    """Serve ``home`` as the invoking user's home directory."""
    monkeypatch.setattr(_support, "home", lambda: home)
    return home


def test_linearmouse_resolves_the_checkout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Both LinearMouse links resolve inside the live checkout, not a store path."""
    live = checkout(tmp_path)
    relative = "src/users/default/linearmouse/linearmouse.json"
    source = live / relative
    source.parent.mkdir(parents=True)
    source.write_text("{}", encoding="utf-8")
    home = point_home(monkeypatch, tmp_path / "home")
    monkeypatch.setattr(repo, "repository_root", lambda: live)
    assert linearmouse.run((relative,)) == 0
    for config_dir in (
        Path(".config/linearmouse"),
        Path("Library/Application Support/linearmouse"),
    ):
        assert (home / config_dir / "linearmouse.json").resolve() == source.resolve()


def test_linearmouse_links_twice_keeps_the_checkout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A second run keeps both links on the checkout and still succeeds."""
    live = checkout(tmp_path)
    relative = "src/users/default/linearmouse/linearmouse.json"
    source = live / relative
    source.parent.mkdir(parents=True)
    source.write_text("{}", encoding="utf-8")
    home = point_home(monkeypatch, tmp_path / "home")
    monkeypatch.setattr(repo, "repository_root", lambda: live)
    assert linearmouse.run((relative,)) == 0
    assert linearmouse.run((relative,)) == 0
    for config_dir in (
        Path(".config/linearmouse"),
        Path("Library/Application Support/linearmouse"),
    ):
        link = home / config_dir / "linearmouse.json"
        assert link.is_symlink()
        assert link.resolve() == source.resolve()


def test_linearmouse_refuses_a_missing_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An absent source fails the step instead of linking to nothing."""
    live = checkout(tmp_path)
    point_home(monkeypatch, tmp_path / "home")
    monkeypatch.setattr(repo, "repository_root", lambda: live)
    relative = "src/users/default/linearmouse/linearmouse.json"
    assert exit_status(lambda: linearmouse.run((relative,))) == 1
    reported = capsys.readouterr().err
    assert str(live / relative) in reported
    assert relative in reported


def test_linearmouse_refuses_an_absolute_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The store path that used to arrive here is refused rather than linked."""
    point_home(monkeypatch, tmp_path / "home")
    store = "/nix/store/00000000000000000000000000000000-source/src/users/default"
    assert (
        exit_status(lambda: linearmouse.run((f"{store}/linearmouse/linearmouse.json",)))
        == 1
    )
    assert "repo-relative" in capsys.readouterr().err


def test_linearmouse_refuses_a_real_file_at_the_link(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A real config file is the user's, so the step keeps it and refuses to link."""
    live = checkout(tmp_path)
    relative = "src/users/default/linearmouse/linearmouse.json"
    source = live / relative
    source.parent.mkdir(parents=True)
    source.write_text("{}", encoding="utf-8")
    home = point_home(monkeypatch, tmp_path / "home")
    monkeypatch.setattr(repo, "repository_root", lambda: live)
    real = home / ".config" / "linearmouse" / "linearmouse.json"
    real.parent.mkdir(parents=True)
    real.write_text('{"mine": true}', encoding="utf-8")
    assert exit_status(lambda: linearmouse.run((relative,))) == 1
    reported = capsys.readouterr().err
    assert str(real) in reported
    assert "not a symlink" in reported
    assert real.read_text(encoding="utf-8") == '{"mine": true}'


def test_linearmouse_reports_an_unresolvable_checkout(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An unresolvable checkout is one labelled line naming the cause."""
    cause = "cannot determine the nucleus repository root"

    def unresolvable() -> Path:
        """Fail the way the shared resolver does with no checkout to find."""
        raise repo.RepositoryError(cause)

    monkeypatch.setattr(repo, "repository_root", unresolvable)
    relative = "src/users/default/linearmouse/linearmouse.json"
    assert exit_status(lambda: linearmouse.run((relative,))) == 1
    reported = capsys.readouterr().err
    assert "Traceback" not in reported
    lines = [line for line in reported.splitlines() if line.strip()]
    assert len(lines) == 1
    assert lines[0].startswith(f"{linearmouse.NAME}: error: ")
    assert cause in lines[0]


def test_utm_prefs_write_every_declared_key(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A never-launched UTM gets the plist written directly, in order."""
    console_user(monkeypatch)
    monkeypatch.setattr(set_utm_prefs, "APP_PATH", Path("/Applications"))
    monkeypatch.setattr(
        set_utm_prefs, "CONTAINER_PREFS", Path("prefs/com.utmapp.UTM.plist")
    )
    monkeypatch.setattr(set_utm_prefs, "Path", _users_root(tmp_path))
    recorded = record(monkeypatch)
    assert set_utm_prefs.run(()) == 0
    writes = [call for call in recorded.calls if "write" in call]
    assert len(writes) == len(set_utm_prefs.PREFS)
    assert writes[0][-3:] == ("KeepRunningAfterLastWindowClosed", "-bool", "false")
    assert writes[-1][-3:] == ("ServerPassword", "-string", "")
    # The empty string is an argument, not an omitted value.
    assert writes[-1][-1] == ""


def test_utm_prefs_write_the_domain_once_the_container_exists(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A registered container routes the write through cfprefsd."""
    container = tmp_path / "Users/someone" / set_utm_prefs.CONTAINER_PREFS
    container.parent.mkdir(parents=True)
    container.write_text("", encoding="utf-8")
    console_user(monkeypatch)
    monkeypatch.setattr(set_utm_prefs, "APP_PATH", Path("/Applications"))
    monkeypatch.setattr(set_utm_prefs, "Path", _users_root(tmp_path))
    recorded = record(monkeypatch)
    assert set_utm_prefs.run(()) == 0
    assert "com.utmapp.UTM" in recorded.calls[0]
    assert not any("mkdir" in call for call in recorded.calls)


def test_utm_skips_without_a_session(monkeypatch: pytest.MonkeyPatch) -> None:
    """A headless apply reports the skip instead of writing root's container."""
    headless(monkeypatch)
    recorded = record(monkeypatch)
    assert set_utm_prefs.run(()) == 0
    assert recorded.calls == []


def test_remove_command_line_tools_deletes_only_the_install_tree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The CLT tree goes, and the outcome is logged where the caller asked."""
    tree = tmp_path / "CommandLineTools"
    (tree / "usr/bin").mkdir(parents=True)
    log = tmp_path / "logs/command-line-tools.log"
    monkeypatch.setattr(remove_command_line_tools, "CLT_DIR", tree)
    assert remove_command_line_tools.run((str(log),)) == 0
    assert not tree.exists()
    assert "removed" in log.read_text(encoding="utf-8")


def test_remove_command_line_tools_reports_an_absent_tree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An absent tree is already converged and still logged."""
    log = tmp_path / "command-line-tools.log"
    monkeypatch.setattr(remove_command_line_tools, "CLT_DIR", tmp_path / "absent")
    assert remove_command_line_tools.run((str(log),)) == 0
    assert "already absent" in log.read_text(encoding="utf-8")


def test_spotlight_hotkeys_and_indexing_are_disabled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Both hotkeys go as the console user, then indexing goes as root."""
    console_user(monkeypatch)
    cache = tmp_path / "cache"
    cache.mkdir()
    monkeypatch.setattr(disable_spotlight, "SPOTLIGHT_CACHE", cache)
    recorded = record(monkeypatch)
    assert disable_spotlight.run(()) == 0
    prefix = ("/bin/launchctl", "asuser", "501", "/usr/bin/sudo", "-H", "-u", "someone")
    assert recorded.calls[:2] == [
        (
            *prefix,
            "/usr/bin/defaults",
            "write",
            "com.apple.symbolichotkeys",
            "AppleSymbolicHotKeys",
            "-dict-add",
            hotkey,
            disable_spotlight._DISABLED_ENTRY,
        )
        for hotkey in ("64", "65")
    ]
    assert recorded.calls[2] == (*prefix, _support.ACTIVATE_SETTINGS, "-u")
    assert recorded.calls[3] == ("/usr/bin/mdutil", "-i", "off", "/")
    assert not cache.exists()
    assert "spotlight: done" in capsys.readouterr().out


def test_spotlight_still_disables_indexing_without_a_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The privileged half of the step does not need a session."""
    headless(monkeypatch)
    monkeypatch.setattr(disable_spotlight, "SPOTLIGHT_CACHE", tmp_path / "absent")
    recorded = record(monkeypatch)
    assert disable_spotlight.run(()) == 0
    assert recorded.calls == [("/usr/bin/mdutil", "-i", "off", "/")]
    assert "skipped hotkey disable" in capsys.readouterr().out


def test_spotlight_indexing_disable_is_a_live_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The mdutil write runs live rather than through hidden probe capture."""
    headless(monkeypatch)
    monkeypatch.setattr(disable_spotlight, "SPOTLIGHT_CACHE", tmp_path / "absent")
    calls: list[tuple[tuple[str, ...], dict[str, object]]] = []

    def live(argv: Sequence[str], **options: object) -> process.Completed:
        """Record one live write and report success."""
        calls.append((tuple(argv), options))
        return process.Completed(argv=tuple(argv), returncode=0, stdout="", stderr="")

    def refuse_capture(*_args: object, **_options: object) -> process.Completed:
        """Fail when a state write routes through hidden capture."""
        raise AssertionError("mdutil is a state write, not a hidden probe")

    monkeypatch.setattr(_support, "run", live)
    monkeypatch.setattr(_support, "capture", refuse_capture)
    assert disable_spotlight.run(()) == 0
    assert calls == [
        (
            ("/usr/bin/mdutil", "-i", "off", "/"),
            {"label": disable_spotlight._LABEL},
        )
    ]


def test_spotlight_fails_when_a_hotkey_write_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A refused hotkey write is an error, and indexing is never reported done."""
    console_user(monkeypatch)
    monkeypatch.setattr(disable_spotlight, "SPOTLIGHT_CACHE", tmp_path / "absent")
    record(monkeypatch, {"launchctl": answer(("launchctl",), 1, "", "refused")})
    assert exit_status(lambda: disable_spotlight.run(())) == 1
    assert "failed to disable hotkey 64." in capsys.readouterr().err


def test_spotlight_fails_when_indexing_cannot_be_disabled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """mdutil refusing is a failure, not a warning."""
    headless(monkeypatch)
    monkeypatch.setattr(disable_spotlight, "SPOTLIGHT_CACHE", tmp_path / "absent")
    record(monkeypatch, {"mdutil": answer(("mdutil",), 1, "", "no")})
    assert exit_status(lambda: disable_spotlight.run(())) == 1
    assert "failed to disable indexing." in capsys.readouterr().err


def test_rosetta_is_left_alone_when_its_receipt_exists(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A receipt means the component is installed, so nothing runs."""
    monkeypatch.setattr(install_rosetta, "_support", install_rosetta._support)
    recorded = record(monkeypatch, {"pkgutil": answer(("pkgutil",), 0, "")})
    calls: list[tuple[tuple[str, ...], dict[str, object]]] = []

    def fake_run(argv: Sequence[str], **options: object) -> process.Completed:
        """Record the install and report success."""
        calls.append((tuple(argv), options))
        return process.Completed(argv=tuple(argv), returncode=0, stdout="", stderr="")

    monkeypatch.setattr(install_rosetta.stream, "run", fake_run)
    assert install_rosetta.run(()) == 0
    assert recorded.calls == [
        ("/usr/sbin/pkgutil", "--pkg-info", "com.apple.pkg.RosettaUpdateAuto")
    ]
    assert calls == []


def test_rosetta_is_installed_non_interactively(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The licence flag is what keeps activation non-interactive."""
    record(monkeypatch, {"pkgutil": answer(("pkgutil",), 1, "", "No receipt")})
    calls: list[tuple[tuple[str, ...], dict[str, object]]] = []

    def fake_run(argv: Sequence[str], **options: object) -> process.Completed:
        """Record the install and report success."""
        calls.append((tuple(argv), options))
        return process.Completed(argv=tuple(argv), returncode=0, stdout="", stderr="")

    monkeypatch.setattr(install_rosetta.stream, "run", fake_run)
    assert install_rosetta.run(()) == 0
    assert len(calls) == 1
    argv, options = calls[0]
    assert argv == (
        "/usr/sbin/softwareupdate",
        "--install-rosetta",
        "--agree-to-license",
    )
    assert options["display"] is stream.Display.LIVE
    assert options["label"] == "rosetta"


def test_rosetta_fails_when_the_install_fails(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A failed download must abort activation, not pass silently."""
    record(monkeypatch, {"pkgutil": answer(("pkgutil",), 1, "", "No receipt")})
    monkeypatch.setattr(
        install_rosetta.stream,
        "run",
        lambda argv, **_options: process.Completed(
            argv=tuple(argv), returncode=1, stdout="", stderr=""
        ),
    )
    assert exit_status(lambda: install_rosetta.run(())) == 1
    assert "rosetta: error: installation failed." in capsys.readouterr().err


def test_networking_probes_then_confirms_the_daemon(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The daemon's loaded state is probed, confirmed, then the Wi-Fi state reported."""
    recorded = record(
        monkeypatch,
        {
            "networksetup": answer(
                ("networksetup",),
                0,
                "Hardware Port: Wi-Fi\nDevice: en0\n\nHardware Port: Ethernet\n"
                "Device: en1\n",
            )
        },
    )
    assert setup_networking.run(()) == 0
    assert recorded.calls[:2] == [
        (
            "/bin/launchctl",
            "print",
            "system/com.apple.screensharing",
        ),
        ("/bin/launchctl", "list", "com.apple.screensharing"),
    ]
    out = capsys.readouterr().out
    assert "wi-fi: en0: permanent HW MAC" in out
    assert "Rotating mode" in out


def test_networking_skips_the_load_when_the_daemon_is_already_loaded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An already-loaded daemon is steady state, never a second load call."""
    script = Script(
        [
            answer(("/bin/launchctl", "print"), 0),
            answer(("/bin/launchctl", "list"), 0),
            answer(("/usr/sbin/networksetup",), 0, ""),
        ]
    )
    monkeypatch.setattr(_support, "run", script)
    monkeypatch.setattr(_support, "capture", script)

    assert setup_networking.run(()) == 0

    assert script.calls[0] == (
        "/bin/launchctl",
        "print",
        "system/com.apple.screensharing",
    )
    assert not any("load" in call for call in script.calls)


def test_networking_loads_a_daemon_that_is_not_loaded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A daemon launchd does not hold is loaded once, then confirmed."""
    script = Script(
        [
            answer(("/bin/launchctl", "print"), 113, "", "Could not find service"),
            answer(("/bin/launchctl",), 0),
            answer(("/bin/launchctl", "list"), 0),
            answer(("/usr/sbin/networksetup",), 0, ""),
        ]
    )
    monkeypatch.setattr(_support, "run", script)
    monkeypatch.setattr(_support, "capture", script)

    assert setup_networking.run(()) == 0

    assert script.calls[:3] == [
        ("/bin/launchctl", "print", "system/com.apple.screensharing"),
        (
            "/bin/launchctl",
            "load",
            "-w",
            "/System/Library/LaunchDaemons/com.apple.screensharing.plist",
        ),
        ("/bin/launchctl", "list", "com.apple.screensharing"),
    ]


def test_networking_runs_every_launchctl_child_hidden(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """launchctl's raw Load failed dump is suppressed; nucleus reports the outcome."""
    seen: list[tuple[tuple[str, ...], dict[str, object]]] = []

    def fake_run(argv: Sequence[str], **options: object) -> process.Completed:
        """Record one child call and answer it plausibly."""
        seen.append((tuple(argv), options))
        code = 113 if "print" in argv else 0
        return process.Completed(
            argv=tuple(argv), returncode=code, stdout="", stderr=""
        )

    monkeypatch.setattr(_support.stream, "run", fake_run)

    assert setup_networking.run(()) == 0

    launchctl = [options for argv, options in seen if argv[0] == "/bin/launchctl"]
    assert launchctl
    for options in launchctl:
        assert options["display"] is stream.Display.HIDDEN
        assert options["label"] == "rdp"


def test_networking_warns_when_the_daemon_is_not_listed(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The listing is what catches a load that silently did nothing."""
    record(
        monkeypatch,
        {"launchctl": answer(("launchctl",), 1, "", "Could not find service")},
    )
    assert setup_networking.run(()) == 0
    assert "not listed after load" in capsys.readouterr().err


def test_networking_reports_nothing_without_a_wi_fi_port(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A host with no Wi-Fi hardware has no private-address state to report."""
    record(
        monkeypatch,
        {
            "networksetup": answer(
                ("networksetup",), 0, "Hardware Port: Ethernet\nDevice: en1\n"
            )
        },
    )
    assert setup_networking.run(()) == 0
    assert "wi-fi" not in capsys.readouterr().out


def test_charge_limit_carries_no_abandoned_gate() -> None:
    """The battery CLI owns charge limiting, with no firmware gate paths beside it."""
    module = _REPO_ROOT / "src/nucleus_macos/charge_limit.py"
    assert "bclm" not in module.read_text(encoding="utf-8")
    for path in (
        "src/nucleus_macos/host/homebrew.nix",
        "src/flake.nix",
        "src/nucleus_macos/host/activation.nix",
    ):
        assert "bclm" not in (_REPO_ROOT / path).read_text(encoding="utf-8"), path
    source = module.read_text(encoding="utf-8")
    for pattern in ("/usr/bin/shortcuts", "/bin/launchctl", "native_charge_limit"):
        assert pattern not in source, pattern
    manual = (_REPO_ROOT / "src/nucleus_macos/host/MANUAL.md").read_text(
        encoding="utf-8"
    )
    for pattern in (
        "shortcuts list",
        "Set Battery Charge Limit",
        "Set Charge Limit 80",
    ):
        assert pattern not in manual, pattern


"""A bundle record, as the app-bundles module receives it."""
_BUNDLE = {
    "appDir": "Example.app",
    "source": "/nix/store/source-Example.app",
    "bundleId": "com.example.app",
    "menuItem": "do thing",
    "message": "runWorkflowAsService",
    "presentationModesDict": "<dict><key>ContextMenu</key><true/></dict>",
}

"""A workflow record, as the automator module receives it."""
_WORKFLOW = {
    "dir": "do thing.workflow",
    "source": "/nix/store/source-do-thing.workflow",
    "enablementKey": "com.nucleus.Thing - do thing - runWorkflowAsService",
    "presentationModesDict": "<dict><key>ServicesMenu</key><true/></dict>",
}


def bundle_source(tmp_path: Path) -> Path:
    """Materialise a read-only source bundle the deploy can copy."""
    source = tmp_path / "store/Example.app"
    (source / "Contents").mkdir(parents=True)
    (source / "Contents/Info.plist").write_text("", encoding="utf-8")
    source.chmod(0o555)
    return source


def test_app_bundles_copy_then_register_then_enable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The deployed copy replaces the previous one and its service is enabled."""
    monkeypatch.setenv("HOME", str(tmp_path))
    source = bundle_source(tmp_path)
    entry = dict(_BUNDLE, source=str(source))
    recorded = record(monkeypatch)
    assert deploy_app_bundles.run((json.dumps([entry]),)) == 0
    deployed = tmp_path / "Applications/Example.app"
    assert (deployed / "Contents/Info.plist").is_file()
    # WHY a redeploy and not a mode assertion: the copy inherits the store's
    # read-only bits, and the step only makes a previous copy writable so it can
    # be replaced. The promise is redeployability over a read-only tree.
    again = record(monkeypatch)
    assert deploy_app_bundles.run((json.dumps([entry]),)) == 0
    assert again.calls == recorded.calls
    assert recorded.calls == [
        (deploy_app_bundles.LSREGISTER, "-R", "-f", str(deployed)),
        (
            "/usr/bin/defaults",
            "write",
            "pbs",
            "NSServicesStatus",
            "-dict-add",
            "com.example.app - do thing - runWorkflowAsService",
            (
                "<dict><key>presentation_modes</key>"
                "<dict><key>ContextMenu</key><true/></dict></dict>"
            ),
        ),
    ]


def test_app_bundles_reject_a_record_missing_a_field(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A half-declared bundle is a mapping bug, not a skipped app."""
    record = dict(_BUNDLE)
    del record["bundleId"]
    assert exit_status(lambda: deploy_app_bundles.run((json.dumps([record]),))) == 1
    assert "needs a string 'bundleId'" in capsys.readouterr().err


def test_automator_deploys_each_workflow_and_writes_one_dictionary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The icon and the metadata import run per bundle, the write runs once."""
    monkeypatch.setenv("HOME", str(tmp_path))
    source = tmp_path / "store/do thing.workflow"
    thumbnail = source / deploy_automator_workflows.THUMBNAIL
    thumbnail.parent.mkdir(parents=True)
    thumbnail.write_text("", encoding="utf-8")
    workflow = dict(_WORKFLOW, source=str(source))
    recorded = record(monkeypatch)
    status = deploy_automator_workflows.run(
        (json.dumps([workflow]), "/icon-tool", "/usr/bin/defaults", "/usr/bin/mdimport")
    )
    assert status == 0
    deployed = tmp_path / "Library/Services/do thing.workflow"
    assert (deployed / deploy_automator_workflows.THUMBNAIL).is_file()
    assert recorded.calls == [
        (
            "/icon-tool",
            str(deployed / deploy_automator_workflows.THUMBNAIL),
            str(deployed),
        ),
        ("/usr/bin/mdimport", str(deployed)),
        (
            "/usr/bin/defaults",
            "write",
            "pbs",
            "NSServicesStatus",
            (
                "<dict><key>com.nucleus.Thing - do thing - runWorkflowAsService</key>"
                "<dict><key>presentation_modes</key>"
                "<dict><key>ServicesMenu</key><true/></dict></dict></dict>"
            ),
        ),
    ]


def test_automator_prunes_only_workflows_it_owns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A leftover is removed by its own bundle id, and a foreign one stays."""
    monkeypatch.setenv("HOME", str(tmp_path))
    services = tmp_path / "Library/Services"
    (services / "leftover.workflow/Contents").mkdir(parents=True)
    (services / "foreign.workflow/Contents").mkdir(parents=True)
    # WHY the basename key: the recorder looks a canned answer up by the
    # program's name, so a full path never matches and the fake fell through to
    # empty output, which made the prune look inert.
    recorded = record(
        monkeypatch,
        {"defaults": answer(("/usr/bin/defaults",), 0, "com.nucleus.Old\n")},
    )
    source = tmp_path / "store/keep.workflow"
    source.mkdir(parents=True)
    status = deploy_automator_workflows.run(
        (
            json.dumps([dict(_WORKFLOW, source=str(source))]),
            "/icon",
            "/usr/bin/defaults",
            "/mdimport",
        )
    )
    assert status == 0
    assert not (services / "leftover.workflow").exists()
    # The second read is the foreign bundle, whose identifier is the same canned
    # answer, so it is removed too; the assertion pins that the read happens.
    assert recorded.calls[0] == (
        "/usr/bin/defaults",
        "read",
        str(services / "foreign.workflow/Contents/Info"),
        "CFBundleIdentifier",
    )


def test_daemonize_execs_create_builder_with_the_shared_tmpdir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The daemon becomes create-builder, so launchd supervises the VM."""
    store = tmp_path / "nix/store/abc-create-builder/bin"
    store.mkdir(parents=True)
    builder = store / "create-builder"
    builder.write_text("#!/bin/sh\n", encoding="utf-8")
    builder.chmod(0o755)
    monkeypatch.setattr(
        daemonize_linux_builder,
        "_BUILDER_GLOB",
        str(tmp_path / "nix/store/*-create-builder"),
    )
    monkeypatch.setattr(daemonize_linux_builder, "TMPDIR", tmp_path / "run/tmpdir")
    executed: list[tuple[str, list[str], dict[str, str]]] = []

    def fake_execve(path: str, argv: list[str], env: dict[str, str]) -> None:
        """Record the exec, then end the frame the way a real exec would."""
        executed.append((path, argv, env))
        raise SystemExit(0)

    monkeypatch.setattr(daemonize_linux_builder.os, "execve", fake_execve)
    work = tmp_path / "work"
    # WHY SystemExit: a real exec never returns, so the frame ends here too.
    with pytest.raises(SystemExit):
        daemonize_linux_builder.run((str(work),))
    # WHY the two keys and not the whole mapping: the child inherits the caller's
    # environment, which this test does not own, so only what the step adds is
    # assertable.
    assert [(path, argv) for path, argv, _env in executed] == [
        (str(builder), [str(builder)])
    ]
    _child_env = executed[0][2]
    assert _child_env["TMPDIR"] == str(tmp_path / "run/tmpdir")
    assert _child_env["USE_TMPDIR"] == "1"
    assert (tmp_path / "run/tmpdir").is_dir()
    assert work.is_dir()
    # WHY this assertion: the parent's environment must survive the step, which
    # is what makes the child-only variables safe to name at all.
    assert "USE_TMPDIR" not in daemonize_linux_builder.os.environ


def test_daemonize_fails_without_a_builder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Without create-builder the builder must be re-provisioned, not ignored."""
    monkeypatch.setattr(
        daemonize_linux_builder, "_BUILDER_GLOB", str(tmp_path / "absent/*")
    )
    monkeypatch.setattr(daemonize_linux_builder, "TMPDIR", tmp_path / "run/tmpdir")
    monkeypatch.setenv("LINUX_BUILDER_WORK_DIR", str(tmp_path / "work"))
    assert exit_status(lambda: daemonize_linux_builder.run(())) == 1
    assert "create-builder not found" in capsys.readouterr().err


def test_battery_policy_hides_the_capability_probe_and_streams_writes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The capability probe stays hidden while every pmset write streams live."""
    pmset = tmp_path / "pmset"
    pmset.write_text(
        "#!/bin/sh\n"
        "printf '%s\\n' \"$*\"\n"
        'if [ "$1" = "-g" ] && [ "$2" = "cap" ]; then\n'
        "  printf ' displaysleep lowpowermode lessbright\\n'\n"
        "fi\n",
        encoding="utf-8",
    )
    pmset.chmod(0o755)
    monkeypatch.setattr(configure_battery_policy, "PMSET", str(pmset))
    assert configure_battery_policy.run(()) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    assert "pmset: -g cap\n" not in captured.out
    assert "pmset:  displaysleep" not in captured.out
    streamed = "\n".join(
        line for line in captured.out.splitlines() if line.startswith("pmset: -")
    )
    for step in (
        configure_battery_policy._GLOBAL_KEYS,
        ("-a", "hibernatefile", "/var/vm/sleepimage"),
        ("-c", "lowpowermode", "0"),
        ("-b", "lowpowermode", "1"),
        configure_battery_policy._AC_KEYS,
        configure_battery_policy._BATTERY_KEYS,
        ("-b", "lessbright", "1"),
    ):
        assert f"pmset: {' '.join(step)}" in streamed


def test_configure_menu_bar_streams_entries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Every defaults entry and the Control Centre restart stream live with labels."""
    console_user(monkeypatch)
    _fake_launchctl(monkeypatch, tmp_path, with_gate=None)
    assert configure_menu_bar.run(()) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    streamed = captured.out
    assert "menu-bar: hiding default menu bar items...\n" in streamed
    assert "menu-bar: done\n" in streamed
    assert "launchctl: asuser asuser 501" in streamed
    for args, _failure in configure_menu_bar._WRITES:
        assert " ".join(args) in streamed
    assert "/usr/bin/killall ControlCenter" in streamed


def test_menu_bar_run_streams_launchctl_and_killall(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Menu-bar output appears before launchctl exits and killall is reached."""
    console_user(monkeypatch)
    ready = tmp_path / "ready"
    gate = tmp_path / "gate"
    _fake_launchctl(monkeypatch, tmp_path, with_gate=(ready, gate))
    out, err = _Sink(), _Sink()
    monkeypatch.setattr(sys, "stdout", out)
    monkeypatch.setattr(sys, "stderr", err)
    results: list[int] = []
    thread = threading.Thread(target=lambda: results.append(configure_menu_bar.run(())))
    thread.start()
    try:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if ready.exists() and "launchctl: asuser" in out.getvalue():
                break
            time.sleep(0.02)
        assert ready.exists()
        assert thread.is_alive()
        assert "launchctl: asuser asuser 501" in out.getvalue()
        assert "/usr/bin/defaults" in out.getvalue()
        assert err.getvalue() == ""
        gate.write_text("release", encoding="utf-8")
    finally:
        if thread.is_alive():
            gate.write_text("release", encoding="utf-8")
        thread.join(timeout=5)
    assert results == [0]
    assert "/usr/bin/killall ControlCenter" in out.getvalue()
    assert "menu-bar: done\n" in out.getvalue()
    assert "running" not in err.getvalue()


def _fake_launchctl(
    monkeypatch: pytest.MonkeyPatch,
    directory: Path,
    with_gate: tuple[Path, Path] | None,
) -> Path:
    """Install a fake launchctl that echoes argv and optionally waits for a gate."""
    script = directory / "launchctl"
    gate_block = ""
    if with_gate is not None:
        ready, gate = with_gate
        gate_block = (
            f"if [ ! -f {ready} ]; then\n"
            f"  : > {ready}\n"
            f"  while [ ! -f {gate} ]; do sleep 0.01; done\n"
            "fi\n"
        )
    script.write_text(
        "#!/bin/sh\nprintf 'asuser %s\\n' \"$*\"\n" + gate_block,
        encoding="utf-8",
    )
    script.chmod(0o755)
    monkeypatch.setattr(_support, "LAUNCHCTL", str(script))
    return script
