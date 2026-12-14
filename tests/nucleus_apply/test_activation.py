"""Behaviour of the ``nucleus apply internal`` activation hook dispatch."""

import json
import re
from pathlib import Path
from types import MappingProxyType

import pytest

from nucleus import Invocation
from nucleus.core import process
from nucleus.core.platform_ import Host
from nucleus_apply import activation, cli

"""Public API of this test module (empty)."""
__all__ = ()

"""The repository root of this checkout."""
_REPO_ROOT = Path(__file__).resolve().parents[2]

"""The six ``extraActivation`` steps in their required order."""
_EXTRA_ACTIVATION_STEPS = (
    "ensure_local_install_dirs",
    "ensure_nucleus_roots",
    "provision_log_tree",
    "configure_xcode_select",
    "converge_toolchain_links",
    "provision_homebrew_gcc16",
)

"""The trampoline line the MacBook ``extraActivation`` hook must carry."""
_TRAMPOLINE = re.compile(
    r'exec "\$\{nucleusApps\.nucleus-apply\}/bin/nucleus-apply" '
    r'internal extraActivation "\$\{pathsJsonFile\}"'
)

"""The ``pathsJson`` object literal the MacBook hook reads."""
_PATHS_JSON_BLOCK = re.compile(
    r"pathsJson\s*=\s*builtins\.toJSON\s*\{(?P<body>.*?)\};", re.DOTALL
)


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
    )


def test_extra_activation_steps_are_in_nix_order() -> None:
    """The hook table preserves the six steps in their Nix order."""
    assert activation._HOOKS["extraActivation"] == _EXTRA_ACTIVATION_STEPS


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
    captured: list[object] = []

    def provision(log_tree: object) -> None:
        """Record the tree passed to nucleus-logs provision-tree."""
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
    calls: list[tuple[str, ...]] = []

    def run(argv: tuple[str, ...], **_options: object) -> process.Completed:
        """Record the child argv and answer success."""
        calls.append(argv)
        return process.Completed(argv=argv, returncode=0, stdout="", stderr="")

    monkeypatch.setattr(activation.process, "run", run)
    assert activation.configure_xcode_select(paths) == 0
    assert calls == [
        ("/usr/bin/xcode-select", "--switch", str(paths.apple_sdk_enhanced))
    ]


def test_converge_toolchain_links_runs_the_utils_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The step runs converge-toolchain-links with the link dir and targets."""
    paths = _paths(tmp_path)
    captured: list[tuple[str, ...]] = []

    def run(arguments: tuple[str, ...]) -> int:
        """Record the configs arguments and answer success."""
        captured.append(arguments)
        return 0

    monkeypatch.setattr(activation.configs, "run", run)
    assert activation.converge_toolchain_links(paths) == 0
    assert captured == [
        (
            "converge-toolchain-links",
            str(paths.toolchain_link_dir),
            paths.toolchain_targets_json,
        )
    ]


def test_provision_homebrew_gcc16_links_to_the_enhanced_sdk_gcc(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The step creates the Homebrew bin dir and links gcc-16 to the SDK gcc."""
    homebrew_bin = tmp_path / "homebrew" / "bin"
    monkeypatch.setattr(activation, "_HOMEBREW_BIN", homebrew_bin)
    paths = _paths(tmp_path)
    target = paths.apple_sdk_enhanced / "usr" / "bin" / "gcc"
    assert activation.provision_homebrew_gcc16(paths) == 0
    link = homebrew_bin / "gcc-16"
    assert homebrew_bin.is_dir()
    assert link.is_symlink()
    assert link.readlink() == target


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
    target = paths.apple_sdk_enhanced / "usr" / "bin" / "gcc"
    assert activation.provision_homebrew_gcc16(paths) == 1
    expected = (
        f"activation: refusing to replace non-symlink {link}; "
        f"expected Homebrew-locatable gcc-16 symlink to {target}\n"
    )
    assert capsys.readouterr().err == expected
    assert link.read_text(encoding="utf-8") == "real file"


def test_macbook_extra_activation_nix_trampoline() -> None:
    """The Nix hook execs internal extraActivation with the paths JSON file."""
    text = (_REPO_ROOT / "src" / "hosts" / "MacBook" / "activation.nix").read_text(
        encoding="utf-8"
    )
    assert _TRAMPOLINE.search(text)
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
    ):
        assert re.search(rf"\b{re.escape(key)}\s*=", block)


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
    seen: list[tuple[str, Path]] = []

    def run(hook: str, paths: Path) -> int:
        """Record the hook and paths document the CLI dispatched."""
        seen.append((hook, paths))
        return 0

    document = tmp_path / "paths.json"
    monkeypatch.setattr(cli.preflight.env, "is_root", lambda: True)
    monkeypatch.setattr(activation, "run", run)
    invocation = Invocation(
        "apply", ("internal", "extraActivation", str(document)), frozenset(), {}
    )
    assert cli.main(invocation) == 0
    assert seen == [("extraActivation", document)]
