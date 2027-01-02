"""Behaviour of the ``nucleus apply internal`` activation hook dispatch."""

import json
import os
import re
import sys
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from types import MappingProxyType

import pytest

from nucleus import Invocation
from nucleus.core import output, process, stream, sudo
from nucleus.core.cli import Parsed
from nucleus.core.platform_ import Host
from nucleus_apply import activation, cli

"""Public API of this test module (empty)."""
__all__ = ()

"""The repository root of this checkout."""
_REPO_ROOT = Path(__file__).resolve().parents[3]

"""The six ``extraActivation`` steps in their required order."""
_EXTRA_ACTIVATION_STEPS = (
    "ensure_local_install_dirs",
    "ensure_nucleus_roots",
    "provision_log_tree",
    "configure_xcode_select",
    "converge_toolchain_links",
    "provision_homebrew_gcc16",
)

"""The twenty ``postActivation`` steps in their required order."""
_POST_ACTIVATION_STEPS = (
    "remove_command_line_tools",
    "configure_xcode_select",
    "configure_symlink_farm",
    "configure_battery_policy",
    "configure_charge_limit",
    "configure_menu_bar_icons",
    "configure_menu_bar",
    "configure_ssh_access",
    "configure_app_autostart",
    "configure_linearmouse_preferences",
    "configure_utm_preferences",
    "configure_gimp_scroll_sensitivity",
    "configure_mission_control",
    "configure_caps_lock",
    "configure_monitor_color_profile",
    "clear_finder_cache",
    "disable_spotlight",
    "launch_editors",
    "ensure_camilladsp_log_dir",
    "verify_services",
)

"""The ``lib.mkBefore`` fragment that carries the ``postActivation`` trampoline."""
_POST_ACTIVATION_BLOCK = re.compile(
    r"system\.activationScripts\.postActivation\.text\s*=\s*lib\.mkBefore\s*''"
    r"(?P<body>.*?)''",
    re.DOTALL,
)

"""The NixOS hooks in the order their ``system.activationScripts`` entries appear."""
_NIXOS_HOOK_ORDER = (
    "nixosLaunchNvim",
    "nixosNucleusRootSymlinks",
    "nixosEnsureLogDirs",
    "nixosVerifyNucleusServices",
)

"""Each NixOS hook and its ordered step names."""
_NIXOS_HOOKS = (
    ("nixosLaunchNvim", ("launch_nixos_nvim",)),
    (
        "nixosNucleusRootSymlinks",
        ("configure_nixos_root_symlinks", "configure_nixos_hub"),
    ),
    ("nixosEnsureLogDirs", ("provision_nixos_log_tree",)),
    ("nixosVerifyNucleusServices", ("verify_nixos_services",)),
)

"""Each NixOS hook and the ordering marker its Nix entry keeps."""
_NIXOS_TRAMPOLINES = (
    ("nixosLaunchNvim", "mkAfter"),
    ("nixosNucleusRootSymlinks", "mkBefore"),
    ("nixosEnsureLogDirs", "mkAfter"),
    ("nixosVerifyNucleusServices", "mkAfter"),
)


def _trampoline(hook: str) -> re.Pattern[str]:
    """Return the regex for the trampoline command ``hook`` must carry."""
    return re.compile(
        r'"\$\{nucleusApps\.nucleus\}/bin/nucleus" apply '
        r"internal " + re.escape(hook) + r' "\$\{pathsJsonFile\}"'
    )


def _assert_trampoline_returns(text: str, hook: str, expected_prefix: str = "") -> None:
    """Assert the ``hook`` trampoline is a plain command, never a leading ``exec``.

    ``expected_prefix`` lets a caller require an optional strict-env assignment
    immediately before the command; the default forbids any prefix.
    """
    match = _trampoline(hook).search(text)
    assert match is not None
    line_start = text.rfind("\n", 0, match.start()) + 1
    prefix = text[line_start : match.start()].strip()
    assert prefix == expected_prefix, (
        f"trampoline for {hook} must return with prefix {expected_prefix!r}: {prefix!r}"
    )


"""The ``pathsJson`` object literal the activation hooks read."""
_PATHS_JSON_BLOCK = re.compile(
    r"pathsJson\s*=\s*builtins\.toJSON\s*\{(?P<body>.*?)\};", re.DOTALL
)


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


def _delegate_to_child(
    monkeypatch: pytest.MonkeyPatch,
    observed: list[tuple[tuple[str, ...], dict[str, object]]],
    code: str,
) -> None:
    """Replace the stream runner with a child driver that records each call."""
    real_run = stream.run

    def fake_run(argv: Sequence[str], **options: object) -> process.Completed:
        """Record the argv and options, then run the scripted child live."""
        observed.append((tuple(argv), options))
        env = options["env"]
        if not isinstance(env, Mapping):
            raise TypeError(f"unexpected env: {env!r}")
        assert env[sudo.NONINTERACTIVE_ENV] == "1"
        display = options["display"]
        label = options["label"]
        if not isinstance(display, stream.Display):
            raise TypeError(f"unexpected display: {display!r}")
        if not isinstance(label, str):
            raise TypeError(f"unexpected label: {label!r}")
        return real_run((sys.executable, "-c", code), display=display, label=label)

    monkeypatch.setattr(activation.stream, "run", fake_run)


def _wait_for_sink(
    sink: _Sink, expected: str, ready: Path, timeout: float = 5.0
) -> None:
    """Wait until the child printed ``expected`` and touched ``ready``."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if ready.exists() and expected in sink.getvalue():
            return
        time.sleep(0.02)
    raise AssertionError(f"expected {expected!r} before the child exited")


def _activate_paths_file(tmp_path: Path) -> Path:
    """Write a complete activation paths document and return its path."""
    path = tmp_path / "paths.json"
    path.write_text(
        json.dumps(
            {
                "systemLogDir": str(tmp_path / "system-logs"),
                "systemLogDirs": ["caddy", "ollama"],
                "userLogDirs": ["harness", "replica-sync-x"],
                "chownLogDirs": ["caddy"],
                "userLogDirSuffix": "Library/Application Support/nucleus/logs",
                "appleSdkEnhanced": str(tmp_path / "apple-sdk"),
                "toolchainLinkDir": str(tmp_path / "toolchain"),
                "toolchainTargetsJson": '{"clang":"/store/clang"}',
                "symlinkFarmEntries": [
                    ["clang", "/store/clang"],
                    ["ld", "/store/ld"],
                ],
                "commandLineToolsLog": str(
                    tmp_path / "system-logs" / "command-line-tools.log"
                ),
                "symlinkFarmLog": str(tmp_path / "system-logs" / "symlink-farm.log"),
            }
        ),
        encoding="utf-8",
    )
    return path


def _paths(tmp_path: Path) -> activation.ActivationPaths:
    """Return typed activation paths rooted at ``tmp_path``."""
    return activation.ActivationPaths(
        system_log_dir=tmp_path / "system-logs",
        system_log_dirs=("caddy", "ollama"),
        user_log_dirs=("harness", "replica-sync-x"),
        chown_log_dirs=("caddy",),
        user_log_dir_suffix="Library/Application Support/nucleus/logs",
        apple_sdk_enhanced=tmp_path / "apple-sdk",
        toolchain_link_dir=tmp_path / "toolchain",
        toolchain_targets_json='{"clang":"/store/clang"}',
        symlink_farm_entries=(("clang", "/store/clang"), ("ld", "/store/ld")),
        command_line_tools_log=tmp_path / "system-logs" / "command-line-tools.log",
        symlink_farm_log=tmp_path / "system-logs" / "symlink-farm.log",
    )


def _nixos_paths(tmp_path: Path) -> activation.ActivationPaths:
    """Return typed NixOS activation paths rooted at ``tmp_path``."""
    return activation.ActivationPaths(
        system_log_dir=tmp_path / "system-logs",
        system_log_dirs=("caddy", "ollama"),
        user_log_dirs=("harness",),
        chown_log_dirs=(),
        user_log_dir=tmp_path
        / "home"
        / "alice"
        / ".local"
        / "share"
        / "nucleus"
        / "logs",
        user_home=tmp_path / "home" / "alice",
        username="alice",
        user_group="users",
        nvim_profile_dir=tmp_path / "profile",
    )


def _nixos_paths_file(tmp_path: Path) -> Path:
    """Write a complete NixOS activation paths document and return its path."""
    paths = _nixos_paths(tmp_path)
    path = tmp_path / "nixos-paths.json"
    path.write_text(
        json.dumps(
            {
                "systemLogDir": str(paths.system_log_dir),
                "systemLogDirs": list(paths.system_log_dirs),
                "userLogDirs": list(paths.user_log_dirs),
                "chownLogDirs": list(paths.chown_log_dirs),
                "userLogDir": str(paths.user_log_dir),
                "userHome": str(paths.user_home),
                "username": paths.username,
                "userGroup": paths.user_group,
                "nvimProfileDir": str(paths.nvim_profile_dir),
            }
        ),
        encoding="utf-8",
    )
    return path


def test_extra_activation_steps_are_in_nix_order() -> None:
    """The hook table preserves the six steps in their Nix order."""
    assert activation._HOOKS["extraActivation"] == _EXTRA_ACTIVATION_STEPS


def test_post_activation_steps_are_in_nix_order() -> None:
    """The hook table preserves the twenty postActivation steps in Nix order."""
    assert activation._HOOKS["postActivation"] == _POST_ACTIVATION_STEPS


def test_nixos_hooks_are_registered_in_nix_order() -> None:
    """The four NixOS hooks appear in the order their scripts are declared."""
    assert tuple(name for name in activation._HOOKS if name.startswith("nixos")) == (
        _NIXOS_HOOK_ORDER
    )


@pytest.mark.parametrize(("hook", "steps"), _NIXOS_HOOKS)
def test_nixos_hook_steps_preserve_the_body_order(
    hook: str, steps: tuple[str, ...]
) -> None:
    """Each NixOS hook runs its body's steps in the declared order."""
    assert activation._HOOKS[hook] == steps


def test_nixos_paths_json_parses_into_typed_fields(tmp_path: Path) -> None:
    """The NixOS document keys parse into the NixOS activation fields."""
    assert activation._read_paths(
        _nixos_paths_file(tmp_path), "nixosEnsureLogDirs"
    ) == _nixos_paths(tmp_path)


def test_nixos_paths_json_rejects_a_missing_key(tmp_path: Path) -> None:
    """A NixOS document that omits a required key fails paths parsing."""
    path = _nixos_paths_file(tmp_path)
    document = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(document, dict)
    del document["userHome"]
    path.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(ValueError, match="userHome"):
        activation._read_paths(path, "nixosEnsureLogDirs")


def test_unknown_hook_is_a_hard_error_naming_hook_and_known(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An unknown hook fails and names the hook and the known hooks."""
    assert activation.run("nope", tmp_path / "missing.json") != 0
    err = capsys.readouterr().err
    assert "nope" in err
    assert "extraActivation" in err


def test_run_reads_the_paths_json_into_typed_fields(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The hook reads the JSON path document before running its steps."""
    seen: list[activation.ActivationPaths] = []

    def capture(paths: activation.ActivationPaths) -> int:
        """Record the parsed paths a step receives."""
        seen.append(paths)
        return 0

    monkeypatch.setattr(activation, "_STEPS", MappingProxyType({"capture": capture}))
    monkeypatch.setattr(
        activation, "_HOOKS", MappingProxyType({"example": ("capture",)})
    )
    assert activation.run("example", _activate_paths_file(tmp_path)) == 0
    assert seen == [_paths(tmp_path)]


@pytest.mark.parametrize(
    ("case", "entries"),
    (
        pytest.param("missing", None, id="missing-key"),
        pytest.param("non-list", {}, id="non-list"),
        pytest.param("wrong-length", [["clang"]], id="wrong-length"),
        pytest.param("non-string", [["clang", 3]], id="non-string"),
    ),
)
def test_malformed_symlink_farm_entries_are_rejected(
    tmp_path: Path, case: str, entries: object
) -> None:
    """Every malformed symlinkFarmEntries shape fails paths parsing."""
    path = _activate_paths_file(tmp_path)
    document = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(document, dict)
    if case == "missing":
        del document["symlinkFarmEntries"]
    else:
        document["symlinkFarmEntries"] = entries
    path.write_text(json.dumps(document), encoding="utf-8")
    expected = ValueError if case in {"missing", "wrong-length"} else TypeError
    with pytest.raises(expected, match="symlinkFarmEntries"):
        activation._read_paths(path)


def test_run_reports_a_malformed_document(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A malformed paths document returns 1 instead of escaping as TypeError."""
    path = _nixos_paths_file(tmp_path)
    document = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(document, dict)
    document["systemLogDirs"] = "not-an-array"
    path.write_text(json.dumps(document), encoding="utf-8")
    assert activation.run("nixosEnsureLogDirs", path) == 1
    assert "cannot read activation paths" in capsys.readouterr().err


def test_a_step_failure_stops_the_hook_with_that_code(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A non-zero step returns its code and no later step runs."""
    calls: list[str] = []

    def first(_paths: activation.ActivationPaths) -> int:
        """Record the first step and fail with its own code."""
        calls.append("first")
        return 7

    def later(_paths: activation.ActivationPaths) -> int:
        """Record any step that runs after the failure."""
        calls.append("later")
        return 0

    monkeypatch.setattr(
        activation, "_STEPS", MappingProxyType({"first": first, "later": later})
    )
    monkeypatch.setattr(
        activation,
        "_HOOKS",
        MappingProxyType({"extraActivation": ("first", "later")}),
    )
    assert activation.run("extraActivation", _activate_paths_file(tmp_path)) == 7
    assert calls == ["first"]


def test_a_step_os_error_fails_the_hook(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A missing activation binary fails the hook with status 1 and its error."""

    def run(argv: tuple[str, ...], **_options: object) -> process.Completed:
        """Raise the spawn failure a missing binary produces."""
        raise FileNotFoundError(argv[0])

    monkeypatch.setattr(activation.stream, "run", run)
    monkeypatch.setattr(
        activation,
        "_STEPS",
        MappingProxyType({"configure_ssh_access": activation.configure_ssh_access}),
    )
    monkeypatch.setattr(
        activation,
        "_HOOKS",
        MappingProxyType({"postActivation": ("configure_ssh_access",)}),
    )
    assert activation.run("postActivation", _activate_paths_file(tmp_path)) == 1
    err = capsys.readouterr().err
    assert "activation step 'configure ssh access' failed" in err
    assert "already allowing all users" not in err


def test_ensure_local_install_dirs_creates_both_parent_dirs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The step creates the include and lib directories."""
    include = tmp_path / "usr" / "local" / "include"
    lib = tmp_path / "usr" / "local" / "lib"
    monkeypatch.setattr(activation, "_LOCAL_INSTALL_DIRS", (include, lib))
    assert activation.ensure_local_install_dirs(_paths(tmp_path)) == 0
    assert include.is_dir()
    assert lib.is_dir()


def test_ensure_nucleus_roots_skips_a_root_console_user(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A root console user creates no user roots or hub."""
    calls: list[str] = []

    def create_user_roots(host: Host, home: Path, user: str) -> None:
        """Record a user-root creation call."""
        calls.append(f"roots:{host}:{home}:{user}")

    def create_hub(host: Host, home: Path, user: str) -> None:
        """Record a hub creation call."""
        calls.append(f"hub:{host}:{home}:{user}")

    monkeypatch.setattr(activation, "_console_user_home", lambda: ("root", "/var/root"))
    monkeypatch.setattr(activation.roots, "create_user_roots", create_user_roots)
    monkeypatch.setattr(activation.roots, "create_hub", create_hub)
    assert activation.ensure_nucleus_roots(_paths(tmp_path)) == 0
    assert calls == []


def test_ensure_nucleus_roots_skips_an_unresolvable_console_user(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A missing console device is skipped instead of failing activation."""
    calls: list[str] = []

    def create_user_roots(host: Host, home: Path, user: str) -> None:
        """Record a user-root creation call."""
        calls.append("roots")

    def create_hub(host: Host, home: Path, user: str) -> None:
        """Record a hub creation call."""
        calls.append("hub")

    monkeypatch.setattr(activation, "_console_user_home", lambda: None)
    monkeypatch.setattr(activation.roots, "create_user_roots", create_user_roots)
    monkeypatch.setattr(activation.roots, "create_hub", create_hub)
    assert activation.ensure_nucleus_roots(_paths(tmp_path)) == 0
    assert calls == []


def test_ensure_nucleus_roots_runs_both_creators_for_a_normal_user(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A normal console user gets the root symlinks and the hub in order."""
    home = tmp_path / "Users" / "alice"
    calls: list[tuple[str, Host, Path, str]] = []

    def create_user_roots(host: Host, home_path: Path, user: str) -> None:
        """Record the user-root creation call."""
        calls.append(("roots", host, home_path, user))

    def create_hub(host: Host, home_path: Path, user: str) -> None:
        """Record the hub creation call."""
        calls.append(("hub", host, home_path, user))

    monkeypatch.setattr(activation, "_console_user_home", lambda: ("alice", str(home)))
    monkeypatch.setattr(activation.roots, "create_user_roots", create_user_roots)
    monkeypatch.setattr(activation.roots, "create_hub", create_hub)
    assert activation.ensure_nucleus_roots(_paths(tmp_path)) == 0
    assert calls == [
        ("roots", Host.MACOS, home, "alice"),
        ("hub", Host.MACOS, home, "alice"),
    ]


def test_provision_log_tree_calls_nucleus_logs_with_the_nix_values(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The step builds the log tree from the paths document fields."""
    paths = _paths(tmp_path)
    assert paths.user_log_dir_suffix is not None
    captured: list[object] = []

    def provision(log_tree: object) -> None:
        """Record the tree passed to nucleus logs provision-tree."""
        captured.append(log_tree)

    monkeypatch.setattr(activation.tree, "provision", provision)
    assert activation.provision_log_tree(paths) == 0
    assert captured == [
        activation.tree.Tree(
            system_root=paths.system_log_dir,
            system_subdirs=paths.system_log_dirs,
            user_subdirs=paths.user_log_dirs,
            chown_subdirs=paths.chown_log_dirs,
            user_root=paths.user_log_dir_suffix,
            user_home="",
            owner="",
        )
    ]


def test_configure_xcode_select_switches_to_the_enhanced_sdk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The step runs xcode-select with --switch and the enhanced SDK path."""
    paths = _paths(tmp_path)
    observed: list[tuple[tuple[str, ...], dict[str, object]]] = []
    _delegate_to_child(
        monkeypatch,
        observed,
        "import sys; sys.stdout.write('selected\\n'); raise SystemExit(0)",
    )
    assert activation.configure_xcode_select(paths) == 0
    assert len(observed) == 1
    argv, options = observed[0]
    assert argv == (
        "/usr/bin/xcode-select",
        "--switch",
        str(paths.apple_sdk_enhanced),
    )
    assert options["display"] is stream.Display.LIVE
    assert options["label"] == "activation"
    assert options["check"] is False


def test_converge_toolchain_links_runs_the_utils_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The step runs converge-toolchain-links with the link dir and targets."""
    paths = _paths(tmp_path)
    captured: list[Parsed] = []

    def run(parsed: Parsed) -> int:
        """Record the parsed configs invocation and answer success."""
        captured.append(parsed)
        return 0

    monkeypatch.setattr(activation.configs, "run", run)
    assert activation.converge_toolchain_links(paths) == 0
    assert len(captured) == 1
    assert captured[0].command == ("converge-toolchain-links",)
    assert captured[0].values["link-dir"] == str(paths.toolchain_link_dir)
    assert captured[0].values["targets-json"] == paths.toolchain_targets_json


def test_provision_homebrew_gcc16_links_to_the_enhanced_sdk_gcc(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The step creates the Homebrew bin dir and links gcc-16 to the SDK gcc."""
    homebrew_bin = tmp_path / "homebrew" / "bin"
    monkeypatch.setattr(activation, "_HOMEBREW_BIN", homebrew_bin)
    paths = _paths(tmp_path)
    assert paths.apple_sdk_enhanced is not None
    target = paths.apple_sdk_enhanced / "usr" / "bin" / "gcc"
    assert activation.provision_homebrew_gcc16(paths) == 0
    link = homebrew_bin / "gcc-16"
    assert homebrew_bin.is_dir()
    assert link.is_symlink()
    readlink = str(link.readlink()).removeprefix("\\\\?\\").removeprefix("//?/")
    assert Path(readlink) == target


def test_provision_homebrew_gcc16_refuses_a_non_symlink(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A real file at gcc-16 fails with the Nix refusal message byte for byte."""
    homebrew_bin = tmp_path / "homebrew" / "bin"
    homebrew_bin.mkdir(parents=True)
    monkeypatch.setattr(activation, "_HOMEBREW_BIN", homebrew_bin)
    paths = _paths(tmp_path)
    link = homebrew_bin / "gcc-16"
    link.write_text("real file", encoding="utf-8")
    assert paths.apple_sdk_enhanced is not None
    target = paths.apple_sdk_enhanced / "usr" / "bin" / "gcc"
    message = (
        f"refusing to replace non-symlink {link}, "
        f"expected Homebrew-locatable gcc-16 symlink to {target}"
    )
    assert activation.provision_homebrew_gcc16(paths) == 1
    assert capsys.readouterr().err == f"activation: {message}\n"
    assert link.read_text(encoding="utf-8") == "real file"
    monkeypatch.setenv("FORCE_COLOR", "1")
    assert activation.provision_homebrew_gcc16(paths) == 1
    expected = output.format_message("activation", message, paint=output.palette())
    assert expected.startswith("\x1b[1mactivation\x1b[0m: ")
    assert capsys.readouterr().err == f"{expected}\n"


def test_remove_command_line_tools_passes_the_nix_log(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The step runs in process with the log path the paths document carries."""
    paths = _paths(tmp_path)
    calls: list[tuple[str, ...]] = []

    def run(argv: Sequence[str]) -> int:
        """Record the argv the module receives and answer success."""
        calls.append(tuple(argv))
        return 0

    monkeypatch.setattr(activation.remove_command_line_tools_module, "run", run)
    assert activation.remove_command_line_tools(paths) == 0
    assert calls == [(str(paths.command_line_tools_log),)]


def test_configure_symlink_farm_builds_target_to_name_entries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The step joins the name/target pairs as target->name words with the log."""
    paths = _paths(tmp_path)
    calls: list[tuple[str, ...]] = []

    def run(argv: Sequence[str]) -> int:
        """Record the argv the module receives and answer success."""
        calls.append(tuple(argv))
        return 0

    monkeypatch.setattr(activation.symlink_farm, "run", run)
    assert activation.configure_symlink_farm(paths) == 0
    assert calls == [("/store/clang->clang /store/ld->ld", str(paths.symlink_farm_log))]


@pytest.mark.parametrize(
    ("step", "module"),
    (
        (
            activation.configure_battery_policy,
            activation.configure_battery_policy_module,
        ),
        (activation.configure_charge_limit, activation.charge_limit),
        (activation.configure_menu_bar_icons, activation.menu_bar),
        (activation.configure_menu_bar, activation.configure_menu_bar_module),
        (activation.configure_app_autostart, activation.app_autostart),
        (
            activation.configure_linearmouse_preferences,
            activation.set_linearmouse_prefs,
        ),
        (activation.configure_utm_preferences, activation.set_utm_prefs),
        (
            activation.configure_gimp_scroll_sensitivity,
            activation.configure_gimp_scroll_sensitivity_module,
        ),
        (
            activation.configure_mission_control,
            activation.configure_mission_control_module,
        ),
        (activation.clear_finder_cache, activation.clear_finder_cache_module),
        (activation.disable_spotlight, activation.disable_spotlight_module),
    ),
)
def test_zero_argument_macos_steps_run_in_process(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    step: Callable[[activation.ActivationPaths], int],
    module: object,
) -> None:
    """Each no-argument step calls its module with an empty argv."""
    calls: list[tuple[str, ...]] = []

    def run(argv: Sequence[str]) -> int:
        """Record the argv the module receives and answer success."""
        calls.append(tuple(argv))
        return 0

    monkeypatch.setattr(module, "run", run)
    assert step(_paths(tmp_path)) == 0
    assert calls == [()]


def test_configure_caps_lock_passes_zero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The step passes the state value the Nix body passed."""
    calls: list[tuple[str, ...]] = []

    def run(argv: Sequence[str]) -> int:
        """Record the argv the module receives and answer success."""
        calls.append(tuple(argv))
        return 0

    monkeypatch.setattr(activation.configure_caps_lock_module, "run", run)
    assert activation.configure_caps_lock(_paths(tmp_path)) == 0
    assert calls == [("0",)]


def test_configure_ssh_access_reports_removal_on_success(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A successful delete prints the Nix success line on stdout."""
    observed: list[tuple[tuple[str, ...], dict[str, object]]] = []
    _delegate_to_child(monkeypatch, observed, "raise SystemExit(0)")
    assert activation.configure_ssh_access(_paths(tmp_path)) == 0
    captured = capsys.readouterr()
    assert [argv for argv, _ in observed] == [
        ("/usr/sbin/dseditgroup", "-o", "delete", "-q", "com.apple.access_ssh")
    ]
    assert observed[0][1]["display"] is stream.Display.LIVE
    assert observed[0][1]["label"] == "activation"
    assert captured.out == (
        "ssh: removed com.apple.access_ssh group, all users can now connect via SSH.\n"
    )
    assert captured.err.count("already allowing all users") == 0


@pytest.mark.parametrize(
    "stderr",
    ("Group not found.\n", "Group not found."),
    ids=("newline", "no-newline"),
)
def test_configure_ssh_access_reports_absence_on_group_not_found(
    stderr: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The exact absent-group result prints the Nix already-absent line on stderr."""
    observed: list[tuple[tuple[str, ...], dict[str, object]]] = []
    _delegate_to_child(
        monkeypatch,
        observed,
        "import sys; sys.stderr.write('Group not found.\\n'); raise SystemExit(64)",
    )
    assert activation.configure_ssh_access(_paths(tmp_path)) == 0
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.splitlines() == [
        "activation: Group not found.",
        "ssh: com.apple.access_ssh group does not exist, already allowing all users.",
    ]
    assert len(observed) == 1
    assert observed[0][1]["display"] is stream.Display.LIVE
    assert observed[0][1]["label"] == "activation"


@pytest.mark.parametrize(
    ("exit_code", "stderr", "message", "stream"),
    (
        pytest.param(
            0,
            "",
            "removed com.apple.access_ssh group, all users can now connect via SSH.",
            "out",
            id="removed",
        ),
        pytest.param(
            64,
            "Group not found.\n",
            "com.apple.access_ssh group does not exist, already allowing all users.",
            "err",
            id="absent",
        ),
    ),
)
def test_configure_ssh_access_lines_use_the_formatted_ssh_label(
    exit_code: int,
    stderr: str,
    message: str,
    stream: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Every ssh access line reads ssh: in plain text and a bold label in colour."""
    observed: list[tuple[tuple[str, ...], dict[str, object]]] = []
    code = f"import sys; sys.stderr.write({stderr!r}); raise SystemExit({exit_code})"
    _delegate_to_child(monkeypatch, observed, code)
    assert activation.configure_ssh_access(_paths(tmp_path)) == 0
    captured = capsys.readouterr()
    text = captured.out if stream == "out" else captured.err
    assert [line for line in text.splitlines() if "com.apple.access_ssh" in line] == [
        f"ssh: {message}"
    ]

    monkeypatch.setenv("FORCE_COLOR", "1")
    assert activation.configure_ssh_access(_paths(tmp_path)) == 0
    captured = capsys.readouterr()
    text = captured.out if stream == "out" else captured.err
    expected = output.format_message("ssh", message, paint=output.palette())
    assert expected.startswith("\x1b[1mssh\x1b[0m: ")
    assert [line for line in text.splitlines() if "com.apple.access_ssh" in line] == [
        expected
    ]


@pytest.mark.parametrize(
    ("returncode", "stdout", "stderr"),
    (
        pytest.param(13, "", "dseditgroup: Permission denied.\n", id="permission"),
        pytest.param(1, "", "dseditgroup: unexpected failure\n", id="other-failure"),
        # WHY the empty stderr: a failure that prints nothing is still a failure,
        # and an absent-group check that reads silence as the absent diagnostic
        # would report success over a real refusal.
        pytest.param(1, "", "", id="empty-stderr"),
        pytest.param(64, "", "Group was not found.\n", id="wrong-diagnostic"),
        pytest.param(
            64,
            "",
            "getNodeRef failed to obtain a node reference\n",
            id="node-reference",
        ),
        pytest.param(64, "extra output\n", "Group not found.\n", id="stdout-noise"),
    ),
)
def test_configure_ssh_access_propagates_other_dseditgroup_failures(
    returncode: int,
    stdout: str,
    stderr: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Every non-zero result other than the exact absent one propagates its status."""
    observed: list[tuple[tuple[str, ...], dict[str, object]]] = []
    code = (
        f"import sys; sys.stdout.write({stdout!r}); sys.stderr.write({stderr!r}); "
        f"raise SystemExit({returncode})"
    )
    _delegate_to_child(monkeypatch, observed, code)
    assert activation.configure_ssh_access(_paths(tmp_path)) == returncode
    captured = capsys.readouterr()
    assert observed[0][1]["display"] is stream.Display.LIVE
    assert observed[0][1]["label"] == "activation"
    if stdout:
        assert f"activation: {stdout.splitlines()[0]}" in captured.out
    else:
        assert captured.out == ""
    if stderr:
        assert f"activation: {stderr.splitlines()[0]}" in captured.err
    assert "already allowing all users" not in captured.err


def test_configure_ssh_access_propagates_a_missing_tool(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A missing dseditgroup raises instead of being reported as absent."""

    def run(argv: tuple[str, ...], **_options: object) -> process.Completed:
        """Raise the spawn failure a missing binary produces."""
        raise FileNotFoundError(argv[0])

    monkeypatch.setattr(activation.stream, "run", run)
    with pytest.raises(FileNotFoundError):
        activation.configure_ssh_access(_paths(tmp_path))


def test_configure_monitor_color_profile_skips_when_the_plist_is_absent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The missing plist guard prevents the noisy defaults delete."""
    monkeypatch.setattr(activation, "_COLOR_SYNC_PLIST", tmp_path / "missing.plist")
    calls: list[tuple[str, ...]] = []

    def run(argv: tuple[str, ...], **_options: object) -> process.Completed:
        """Record any child argv the step would run."""
        calls.append(argv)
        return process.Completed(argv=argv, returncode=0, stdout="", stderr="")

    monkeypatch.setattr(activation.stream, "run", run)
    assert activation.configure_monitor_color_profile(_paths(tmp_path)) == 0
    assert calls == []


def test_configure_monitor_color_profile_deletes_when_the_plist_exists(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The present plist allows the defaults delete with the Nix domain."""
    plist = tmp_path / "DeviceCache.plist"
    plist.write_text("", encoding="utf-8")
    monkeypatch.setattr(activation, "_COLOR_SYNC_PLIST", plist)
    observed: list[tuple[tuple[str, ...], dict[str, object]]] = []
    _delegate_to_child(monkeypatch, observed, "raise SystemExit(0)")
    assert activation.configure_monitor_color_profile(_paths(tmp_path)) == 0
    assert [argv for argv, _ in observed] == [
        (
            "/usr/bin/defaults",
            "delete",
            "/Library/Preferences/com.apple.ColorSync.DeviceCache",
        )
    ]
    assert observed[0][1]["display"] is stream.Display.LIVE
    assert observed[0][1]["label"] == "activation"


def test_launch_editors_passes_the_empty_console_user_argument(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The editors verb is called in process with the Nix empty-string arg."""
    calls: list[Parsed] = []

    def run(parsed: Parsed) -> int:
        """Record the parsed editors invocation and answer success."""
        calls.append(parsed)
        return 0

    monkeypatch.setattr(activation.editors, "run", run)
    assert activation.launch_editors(_paths(tmp_path)) == 0
    assert len(calls) == 1
    assert calls[0].command == ("launch-nvim",)
    assert calls[0].values["path"] == ""


def test_ensure_camilladsp_log_dir_creates_the_console_user_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The step creates the CamillaDSP log directory under the console home."""
    home = tmp_path / "Users" / "alice"
    monkeypatch.setattr(activation, "_console_user_home", lambda: ("alice", str(home)))
    assert activation.ensure_camilladsp_log_dir(_paths(tmp_path)) == 0
    assert (
        home / "Library" / "Application Support" / "nucleus" / "logs" / "camilladsp"
    ).is_dir()


def test_ensure_camilladsp_log_dir_skips_a_root_console_user(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A root-owned console device creates nothing."""
    home = tmp_path / "var" / "root"
    monkeypatch.setattr(activation, "_console_user_home", lambda: ("root", str(home)))
    assert activation.ensure_camilladsp_log_dir(_paths(tmp_path)) == 0
    assert not home.exists()


def test_verify_services_reports_no_second_line_when_verify_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A failed verify already reported its rows and never fails activation."""
    seen: list[tuple[str, tuple[str, ...], frozenset[str], dict[str, str]]] = []

    def main(invocation: Invocation) -> int:
        """Record the invocation and answer that a service is inactive."""
        seen.append(
            (
                invocation.command,
                invocation.args,
                invocation.flags,
                dict(invocation.values),
            )
        )
        return 1

    monkeypatch.setattr(activation.svc_cli, "main", main)
    assert activation.verify_services(_paths(tmp_path)) == 0
    assert seen == [("svc", ("verify",), frozenset(), {})]
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""


def test_verify_services_prints_nothing_when_verify_succeeds(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An active service set returns zero without the warning line."""

    def main(_invocation: Invocation) -> int:
        """Answer that every service is active."""
        return 0

    monkeypatch.setattr(activation.svc_cli, "main", main)
    assert activation.verify_services(_paths(tmp_path)) == 0
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""


def test_nixos_launch_nvim_passes_the_profile_bin_nvim(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The NixOS step passes the home-manager profile's bin/nvim to editors."""
    paths = _nixos_paths(tmp_path)
    calls: list[Parsed] = []

    def run(parsed: Parsed) -> int:
        """Record the parsed editors invocation and answer success."""
        calls.append(parsed)
        return 0

    monkeypatch.setattr(activation.editors, "run", run)
    assert activation.launch_nixos_nvim(paths) == 0
    assert len(calls) == 1
    assert calls[0].command == ("launch-nvim",)
    assert calls[0].values["path"] == str(tmp_path / "profile" / "bin" / "nvim")


def test_nixos_root_symlinks_create_roots_then_hub(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The NixOS root steps call the shared creators for the Linux host."""
    paths = _nixos_paths(tmp_path)
    calls: list[tuple[str, Host, Path, str]] = []

    def create_user_roots(host: Host, home: Path, user: str) -> None:
        """Record the user-root creation call."""
        calls.append(("roots", host, home, user))

    def create_hub(host: Host, home: Path, user: str) -> None:
        """Record the hub creation call."""
        calls.append(("hub", host, home, user))

    monkeypatch.setattr(activation.roots, "create_user_roots", create_user_roots)
    monkeypatch.setattr(activation.roots, "create_hub", create_hub)
    assert activation.configure_nixos_root_symlinks(paths) == 0
    assert activation.configure_nixos_hub(paths) == 0
    expected = [
        ("roots", Host.LINUX, tmp_path / "home" / "alice", "alice"),
        ("hub", Host.LINUX, tmp_path / "home" / "alice", "alice"),
    ]
    assert calls == expected


def test_nixos_provision_log_tree_passes_the_nix_arguments(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The NixOS step passes all seven values including the empty chown list."""
    paths = _nixos_paths(tmp_path)
    captured: list[object] = []

    def provision(log_tree: object) -> None:
        """Record the tree passed to nucleus logs provision-tree."""
        captured.append(log_tree)

    monkeypatch.setattr(activation.tree, "provision", provision)
    assert activation.provision_nixos_log_tree(paths) == 0
    assert captured == [
        activation.tree.Tree(
            system_root=paths.system_log_dir,
            system_subdirs=paths.system_log_dirs,
            user_subdirs=paths.user_log_dirs,
            chown_subdirs=(),
            user_root=str(paths.user_log_dir),
            user_home=str(paths.user_home),
            owner="alice:users",
        )
    ]


def test_nixos_verify_services_reports_no_second_line_when_verify_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A failed verify already reported its rows and never fails activation."""
    seen: list[tuple[str, tuple[str, ...], frozenset[str], dict[str, str]]] = []

    def main(invocation: Invocation) -> int:
        """Record the invocation and answer that a service is inactive."""
        seen.append(
            (
                invocation.command,
                invocation.args,
                invocation.flags,
                dict(invocation.values),
            )
        )
        return 1

    monkeypatch.setattr(activation.svc_cli, "main", main)
    assert activation.verify_nixos_services(_nixos_paths(tmp_path)) == 0
    assert seen == [("svc", ("verify",), frozenset(), {})]
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""


def _nixos_activation_block(hook: str) -> re.Pattern[str]:
    """Return the regex matching the NixOS activationScripts entry for ``hook``."""
    return re.compile(
        r"system\.activationScripts\."
        + re.escape(hook)
        + r"\s*=\s*lib\.(?P<priority>mkBefore|mkAfter)\s*''(?P<body>.*?)''",
        re.DOTALL,
    )


def test_nixos_activation_nix_trampolines() -> None:
    """Each NixOS entry runs internal with its hook name and ordering marker."""
    text = (_REPO_ROOT / "src" / "nucleus_nixos" / "host" / "activation.nix").read_text(
        encoding="utf-8"
    )
    for hook, priority in _NIXOS_TRAMPOLINES:
        match = _nixos_activation_block(hook).search(text)
        assert match is not None
        assert match.group("priority") == priority
        _assert_trampoline_returns(
            match.group("body"), hook, expected_prefix="NUCLEUS_NONINTERACTIVE=1"
        )
    match = _PATHS_JSON_BLOCK.search(text)
    assert match is not None
    block = match.group("body")
    for key in (
        "systemLogDir",
        "systemLogDirs",
        "userLogDirs",
        "chownLogDirs",
        "userLogDir",
        "userHome",
        "username",
        "userGroup",
        "nvimProfileDir",
    ):
        assert re.search(rf"\b{re.escape(key)}\s*=", block)


def test_nucleus_roots_generator_helpers_are_gone() -> None:
    """The Nix snippet generators deleted with their last caller stay gone."""
    text = (_REPO_ROOT / "src" / "nucleus" / "config" / "nucleus-roots.nix").read_text(
        encoding="utf-8"
    )
    assert "mkNucleusRootSymlinks" not in text
    assert "mkNucleusHub" not in text
    assert "nucleusSystemRoot" in text


def test_macbook_extra_activation_nix_trampoline() -> None:
    """The Nix hooks call internal dispatch with the shared paths JSON file."""
    text = (_REPO_ROOT / "src" / "nucleus_macos" / "host" / "activation.nix").read_text(
        encoding="utf-8"
    )
    _assert_trampoline_returns(text, "extraActivation")
    match = _PATHS_JSON_BLOCK.search(text)
    assert match is not None
    block = match.group("body")
    for key in (
        "systemLogDir",
        "systemLogDirs",
        "userLogDirs",
        "chownLogDirs",
        "userLogDirSuffix",
        "appleSdkEnhanced",
        "toolchainLinkDir",
        "toolchainTargetsJson",
        "symlinkFarmEntries",
        "commandLineToolsLog",
        "symlinkFarmLog",
    ):
        assert re.search(rf"\b{re.escape(key)}\s*=", block)


def test_macbook_post_activation_nix_trampoline() -> None:
    """postActivation keeps lib.mkBefore and runs internal postActivation."""
    text = (_REPO_ROOT / "src" / "nucleus_macos" / "host" / "activation.nix").read_text(
        encoding="utf-8"
    )
    match = _POST_ACTIVATION_BLOCK.search(text)
    assert match is not None
    _assert_trampoline_returns(match.group("body"), "postActivation")


def test_home_manager_activation_resets_user_health_once() -> None:
    """The shared HM hook owns the USER reset, and cloud-drives no longer does."""
    module = (_REPO_ROOT / "src" / "nucleus_svc" / "service-activation.nix").read_text(
        encoding="utf-8"
    )
    home = (_REPO_ROOT / "src" / "nucleus" / "home.nix").read_text(encoding="utf-8")
    cloud = (_REPO_ROOT / "src" / "nucleus_cloud" / "cloud-drives.nix").read_text(
        encoding="utf-8"
    )
    assert "../nucleus_svc/service-activation.nix" in home
    assert module.count("svc reset-health --user") == 1
    assert "reset-health --system" not in module
    assert 'entryBetween [ "setupLaunchAgents" ] [ "linkGeneration" ]' in module
    assert "resetServiceHealth" not in cloud
    assert "cloudDrivesSetup" in cloud


@pytest.mark.parametrize("arguments", ((), ("extraActivation",)))
def test_internal_without_both_arguments_is_an_error(
    arguments: tuple[str, ...], capsys: pytest.CaptureFixture[str]
) -> None:
    """A missing hook or paths argument exits non-zero with a message."""
    invocation = Invocation("apply", ("internal", *arguments), frozenset(), {})
    assert cli.main(invocation) != 0
    assert "internal requires" in capsys.readouterr().err


def test_internal_dispatches_before_the_root_refusal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The hook runs even as root, before the root refusal pre-flight runs."""
    seen: list[tuple[str, Path, dict[str, object]]] = []

    def run(hook: str, paths: Path, **options: object) -> int:
        """Record the hook, paths document, and label option the CLI passed."""
        seen.append((hook, paths, options))
        return 0

    document = tmp_path / "paths.json"
    monkeypatch.setattr(cli.preflight.env, "is_root", lambda: True)
    monkeypatch.setattr(activation, "run", run)
    invocation = Invocation(
        "apply", ("internal", "extraActivation", str(document)), frozenset(), {}
    )
    assert cli.main(invocation) == 0
    assert seen == [("extraActivation", document, {"label": "activation"})]


def test_hook_announces_each_step_in_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Each step announcement precedes its step output in the hook order."""

    def first(_paths: activation.ActivationPaths) -> int:
        """Print one marker and succeed."""
        print("step-first", flush=True)
        return 0

    def second(_paths: activation.ActivationPaths) -> int:
        """Print one marker and succeed."""
        print("step-second", flush=True)
        return 0

    monkeypatch.setattr(
        activation, "_STEPS", MappingProxyType({"first": first, "second": second})
    )
    monkeypatch.setattr(
        activation, "_HOOKS", MappingProxyType({"example": ("first", "second")})
    )
    assert activation.run("example", _activate_paths_file(tmp_path)) == 0
    assert capsys.readouterr().out.splitlines() == [
        "activation: first",
        "step-first",
        "activation: second",
        "step-second",
    ]


def test_a_nixos_hook_exports_the_target_username_for_steps(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A NixOS hook hands its declared username to the steps as NUCLEUS_USERNAME."""
    monkeypatch.delenv("NUCLEUS_USERNAME", raising=False)
    seen: list[str | None] = []

    def capture(_paths: activation.ActivationPaths) -> int:
        """Record the exported username and succeed."""
        seen.append(os.environ.get("NUCLEUS_USERNAME"))
        return 0

    monkeypatch.setattr(activation, "_STEPS", MappingProxyType({"capture": capture}))
    monkeypatch.setattr(
        activation, "_HOOKS", MappingProxyType({"nixosExample": ("capture",)})
    )

    assert activation.run("nixosExample", _nixos_paths_file(tmp_path)) == 0
    assert seen == ["alice"]


def test_a_macos_hook_exports_the_console_user_for_steps(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A macOS hook hands its console user to the steps as NUCLEUS_USERNAME."""
    monkeypatch.delenv("NUCLEUS_USERNAME", raising=False)
    monkeypatch.setattr(
        activation, "_console_user_home", lambda: ("alice", "/Users/alice")
    )
    seen: list[str | None] = []

    def capture(_paths: activation.ActivationPaths) -> int:
        """Record the exported username and succeed."""
        seen.append(os.environ.get("NUCLEUS_USERNAME"))
        return 0

    monkeypatch.setattr(activation, "_STEPS", MappingProxyType({"capture": capture}))
    monkeypatch.setattr(
        activation, "_HOOKS", MappingProxyType({"postActivation": ("capture",)})
    )

    assert activation.run("postActivation", _activate_paths_file(tmp_path)) == 0
    assert seen == ["alice"]


def test_a_macos_hook_exports_nothing_for_a_root_console_user(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A root-only console exports no target, leaving the unresolved case honest."""
    monkeypatch.delenv("NUCLEUS_USERNAME", raising=False)
    monkeypatch.setattr(activation, "_console_user_home", lambda: ("root", "/var/root"))
    seen: list[str | None] = []

    def capture(_paths: activation.ActivationPaths) -> int:
        """Record the exported username and succeed."""
        seen.append(os.environ.get("NUCLEUS_USERNAME"))
        return 0

    monkeypatch.setattr(activation, "_STEPS", MappingProxyType({"capture": capture}))
    monkeypatch.setattr(
        activation, "_HOOKS", MappingProxyType({"postActivation": ("capture",)})
    )

    assert activation.run("postActivation", _activate_paths_file(tmp_path)) == 0
    assert seen == [None]


def _restore_username(original: str | None) -> None:
    """Restore ``NUCLEUS_USERNAME`` to ``original``, removing it when absent."""
    if original is None:
        os.environ.pop("NUCLEUS_USERNAME", None)
    else:
        os.environ["NUCLEUS_USERNAME"] = original


def test_the_environment_guard_restores_the_activation_username(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A NUCLEUS_USERNAME published by activation is restored, never leaked."""
    original = os.environ.get("NUCLEUS_USERNAME")
    monkeypatch.delenv("NUCLEUS_USERNAME", raising=False)
    monkeypatch.setattr(
        activation, "_console_user_home", lambda: ("alice", "/Users/alice")
    )

    def succeed(_paths: activation.ActivationPaths) -> int:
        """Succeed without touching the host."""
        return 0

    monkeypatch.setattr(activation, "_STEPS", MappingProxyType({"succeed": succeed}))
    monkeypatch.setattr(
        activation, "_HOOKS", MappingProxyType({"postActivation": ("succeed",)})
    )

    try:
        assert activation.run("postActivation", _activate_paths_file(tmp_path)) == 0
        assert os.environ.get("NUCLEUS_USERNAME") == "alice"
    finally:
        _restore_username(original)
    if original is None:
        assert "NUCLEUS_USERNAME" not in os.environ
    else:
        assert os.environ.get("NUCLEUS_USERNAME") == original


def test_every_activation_step_announces_its_lower_case_display_name(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Each announced step reads as a lower-case display name, never its Python key."""

    def noop(_paths: activation.ActivationPaths) -> int:
        """Succeed without touching the host."""
        return 0

    monkeypatch.setattr(
        activation,
        "_STEPS",
        MappingProxyType({key: noop for key in activation._STEPS}),
    )
    assert set(activation._STEP_NAMES) == set(activation._STEPS)
    for hook, steps in activation._HOOKS.items():
        document = (
            _nixos_paths_file(tmp_path)
            if hook.startswith("nixos")
            else _activate_paths_file(tmp_path)
        )
        assert activation.run(hook, document) == 0
        names = [
            line.removeprefix("activation: ")
            for line in capsys.readouterr().out.splitlines()
        ]
        assert names == [activation._STEP_NAMES[step] for step in steps], hook
        for name in names:
            assert name == name.lower() and "_" not in name, name


def test_internal_hook_announces_its_label(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The internal hook announces its step under the activation command label."""

    def noop(_paths: activation.ActivationPaths) -> int:
        """Succeed without touching the host."""
        return 0

    monkeypatch.setattr(activation, "_STEPS", MappingProxyType({"noop": noop}))
    monkeypatch.setattr(
        activation, "_HOOKS", MappingProxyType({"extraActivation": ("noop",)})
    )
    invocation = Invocation(
        "apply",
        ("internal", "extraActivation", str(_activate_paths_file(tmp_path))),
        frozenset(),
        {},
    )
    assert cli.main(invocation) == 0
    assert capsys.readouterr().out == "activation: noop\n"


def test_xcode_select_streams_output_and_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Xcode selection output appears before the child exits and its status propagates."""
    paths = _paths(tmp_path)
    ready = tmp_path / "ready"
    gate = tmp_path / "gate"
    code = (
        "import pathlib, sys, time\n"
        "sys.stdout.write('selected\\n')\n"
        "sys.stdout.flush()\n"
        "sys.stderr.write('denied\\n')\n"
        "sys.stderr.flush()\n"
        f"pathlib.Path({str(ready)!r}).write_text('ok', encoding='utf-8')\n"
        "deadline = time.monotonic() + 5\n"
        f"while not pathlib.Path({str(gate)!r}).exists() "
        "and time.monotonic() < deadline:\n"
        "    time.sleep(0.01)\n"
        "raise SystemExit(7)\n"
    )
    observed: list[tuple[tuple[str, ...], dict[str, object]]] = []
    _delegate_to_child(monkeypatch, observed, code)
    out, err = _Sink(), _Sink()
    monkeypatch.setattr(sys, "stdout", out)
    monkeypatch.setattr(sys, "stderr", err)
    results: list[int] = []
    thread = threading.Thread(
        target=lambda: results.append(activation.configure_xcode_select(paths))
    )
    thread.start()
    try:
        _wait_for_sink(out, "activation: selected\n", ready)
        _wait_for_sink(err, "activation: denied\n", ready)
        assert thread.is_alive()
        assert err.getvalue() == "activation: denied\n"
        gate.write_text("release", encoding="utf-8")
    finally:
        if thread.is_alive():
            gate.write_text("release", encoding="utf-8")
        thread.join(timeout=5)
    assert not thread.is_alive()
    assert results == [7]
    assert [argv for argv, _ in observed] == [
        ("/usr/bin/xcode-select", "--switch", str(paths.apple_sdk_enhanced))
    ]
    assert observed[0][1]["display"] is stream.Display.LIVE
    assert observed[0][1]["label"] == "activation"
    assert observed[0][1]["check"] is False


def test_ssh_access_streams_dseditgroup_and_preserves_absent_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The absent-group result streams while still reporting absence as success."""
    ready = tmp_path / "ready"
    gate = tmp_path / "gate"
    code = (
        "import pathlib, sys, time\n"
        "sys.stderr.write('Group not found.\\n')\n"
        "sys.stderr.flush()\n"
        f"pathlib.Path({str(ready)!r}).write_text('ok', encoding='utf-8')\n"
        "deadline = time.monotonic() + 5\n"
        f"while not pathlib.Path({str(gate)!r}).exists() "
        "and time.monotonic() < deadline:\n"
        "    time.sleep(0.01)\n"
        "raise SystemExit(64)\n"
    )
    observed: list[tuple[tuple[str, ...], dict[str, object]]] = []
    _delegate_to_child(monkeypatch, observed, code)
    out, err = _Sink(), _Sink()
    monkeypatch.setattr(sys, "stdout", out)
    monkeypatch.setattr(sys, "stderr", err)
    results: list[int] = []
    thread = threading.Thread(
        target=lambda: results.append(activation.configure_ssh_access(_paths(tmp_path)))
    )
    thread.start()
    try:
        _wait_for_sink(err, "activation: Group not found.\n", ready)
        assert thread.is_alive()
        gate.write_text("release", encoding="utf-8")
    finally:
        if thread.is_alive():
            gate.write_text("release", encoding="utf-8")
        thread.join(timeout=5)
    assert results == [0]
    assert out.getvalue() == ""
    assert (
        "ssh: com.apple.access_ssh group does not exist, already allowing all users.\n"
        in err.getvalue()
    )
    assert [argv for argv, _ in observed] == [
        ("/usr/sbin/dseditgroup", "-o", "delete", "-q", "com.apple.access_ssh")
    ]


def test_defaults_color_sync_streams_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The ColorSync defaults delete streams its output while the plist is present."""
    plist = tmp_path / "DeviceCache.plist"
    plist.write_text("", encoding="utf-8")
    monkeypatch.setattr(activation, "_COLOR_SYNC_PLIST", plist)
    ready = tmp_path / "ready"
    gate = tmp_path / "gate"
    code = (
        "import pathlib, sys, time\n"
        "sys.stdout.write('cache-cleared\\n')\n"
        "sys.stdout.flush()\n"
        f"pathlib.Path({str(ready)!r}).write_text('ok', encoding='utf-8')\n"
        "deadline = time.monotonic() + 5\n"
        f"while not pathlib.Path({str(gate)!r}).exists() "
        "and time.monotonic() < deadline:\n"
        "    time.sleep(0.01)\n"
        "raise SystemExit(0)\n"
    )
    observed: list[tuple[tuple[str, ...], dict[str, object]]] = []
    _delegate_to_child(monkeypatch, observed, code)
    out, err = _Sink(), _Sink()
    monkeypatch.setattr(sys, "stdout", out)
    monkeypatch.setattr(sys, "stderr", err)
    results: list[int] = []
    thread = threading.Thread(
        target=lambda: results.append(
            activation.configure_monitor_color_profile(_paths(tmp_path))
        )
    )
    thread.start()
    try:
        _wait_for_sink(out, "activation: cache-cleared\n", ready)
        assert thread.is_alive()
        assert err.getvalue() == ""
        gate.write_text("release", encoding="utf-8")
    finally:
        if thread.is_alive():
            gate.write_text("release", encoding="utf-8")
        thread.join(timeout=5)
    assert results == [0]
    assert [argv for argv, _ in observed] == [
        (
            "/usr/bin/defaults",
            "delete",
            "/Library/Preferences/com.apple.ColorSync.DeviceCache",
        )
    ]
    assert observed[0][1]["display"] is stream.Display.LIVE
    assert observed[0][1]["label"] == "activation"
