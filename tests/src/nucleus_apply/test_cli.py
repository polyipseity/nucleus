"""Tests for the ``nucleus apply`` entry point: help text, flags, and exit codes."""

import ast
import io
import json
import pathlib
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Self, TextIO

import pytest

from nucleus import Invocation
from nucleus.core import cli as core_cli
from nucleus.core import frames, output, process, space, stream, sudo
from nucleus.core.identity import Identity, validate_name
from nucleus.core.post_activation import Job
from nucleus.core.progress import Progress
from nucleus_apply import cli, history, stages
from nucleus_gc import steps as gc_steps
from nucleus_integrations.console import IntegrationError
from nucleus_macos import build_ntfs3g
from nucleus_macos import post_activation as macos_post_activation
from nucleus_nixos import post_activation as nixos_post_activation

"""Public API of this test module (empty)."""
__all__ = ()

"""The usage text ``nucleus apply --help`` prints."""
_USAGE = core_cli.render_help(cli.COMMAND_SPEC)

"""The checkout this test file belongs to, which ships the host registry."""
_REPOSITORY = Path(__file__).resolve().parents[3]


def _write_host_registry(root: Path) -> None:
    """Copy the shipped host-to-platform registry into the temporary checkout."""
    source = _REPOSITORY / "src" / "nucleus" / "config" / "host-platform-registry.json"
    target = root / "src" / "nucleus" / "config" / "host-platform-registry.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(source.read_bytes())


def _invocation(*args: str) -> Invocation:
    """Return the invocation ``args`` after the ``apply`` command name."""
    return Invocation("apply", args, frozenset(), {})


def test_live_checkout_re_exec_replays_pre_command_options(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The live-checkout handoff carries pre-command options before post args."""
    root = tmp_path / "repo"
    live = root / "src" / "nucleus_apply" / "__init__.py"
    live.parent.mkdir(parents=True)
    live.write_text("", encoding="utf-8")
    called: list[list[str]] = []
    monkeypatch.setattr(cli.env, "repository_root", lambda: root)
    monkeypatch.setattr(cli.env, "ensure_environment", lambda _root: None)
    monkeypatch.setattr(cli.env, "log_dir", lambda _root: tmp_path / "logs")
    monkeypatch.setattr(
        cli.preflight.os, "execv", lambda _path, argv: called.append(argv)
    )
    monkeypatch.setattr(cli, "_dispatch", lambda _parsed, **_kwargs: 0)
    prefix = (
        ("user", "alice"),
        ("min-free-bytes", "123"),
        ("verbose", True),
        ("verbose", "pre-apply"),
    )
    invocation = Invocation(
        "apply",
        ("--no-health-check",),
        frozenset(),
        {},
        prefix=prefix,
    )
    assert cli.main(invocation) == 0
    assert len(called) == 1
    assert called[0][4:] == [
        "--user=alice",
        "--min-free-bytes=123",
        "--verbose",
        "--verbose=pre-apply",
        "--no-health-check",
    ]


def test_help_prints_the_caller_facing_text(capsys: pytest.CaptureFixture[str]) -> None:
    """``--help`` prints the usage text byte for byte and exits 0."""
    assert cli.main(_invocation("--help")) == 0
    out = capsys.readouterr().out
    assert out == _USAGE
    assert "--verbose" in out
    assert "[<PHASE[,PHASE...]>]..." in out
    assert "Stream child lines live; --verbose alone selects all phases." in out


def test_help_text_matches_the_shared_resource(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The printed help equals both the module constant and usage.txt."""
    resource = Path(cli.__file__).with_name("usage.txt")
    expected = resource.read_text(encoding="utf-8").replace(
        "{min_free_bytes}", str(space.minimum(space.load()))
    )
    assert _USAGE == expected
    assert cli.main(_invocation("-h")) == 0
    assert capsys.readouterr().out == expected


def test_unknown_flag_reports_a_usage_error(
    empty_history: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An unsupported argument reports one F1 usage error plus usage text and exits 2."""
    monkeypatch.setattr(cli.env, "log_dir", lambda root: empty_history / "logs")
    assert cli.main(_invocation("--nope")) == 2
    err = capsys.readouterr().err
    assert "apply: error: unknown option '--nope'\n" in err
    assert "usage: nucleus apply" in err


def test_subcommand_help_uses_the_shared_renderer(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``status --help`` and ``health-check --help`` print their nested help."""
    assert cli.main(_invocation("status", "--help")) == 0
    assert capsys.readouterr().out == core_cli.render_help(
        cli.COMMAND_SPEC, command=("status",)
    )
    assert cli.main(_invocation("health-check", "--help")) == 0
    assert capsys.readouterr().out == core_cli.render_help(
        cli.COMMAND_SPEC, command=("health-check",)
    )


@pytest.mark.parametrize(
    "name",
    sorted(option.dest for option in cli.COMMAND_SPEC.options if option.dest != "help"),
)
def test_every_apply_flag_exists_in_the_shared_table(name: str) -> None:
    """Each flag the spec declares has a distinct destination."""
    assert sum(1 for option in cli.COMMAND_SPEC.options if option.dest == name) == 1


@pytest.fixture(name="empty_history")
def fixture_empty_history(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the history at an empty temporary USER root."""
    monkeypatch.setenv("NUCLEUS_USER_ROOT", str(tmp_path / "nucleus"))
    monkeypatch.setenv("NUCLEUS_REPO_ROOT", str(Path(__file__).resolve().parents[3]))
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    return tmp_path / "nucleus"


def test_status_prints_the_no_history_line(
    empty_history: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An empty history prints the no-history line."""
    assert cli.main(_invocation("status")) == 0
    assert capsys.readouterr().out == "No apply history yet.\n"


def test_status_json_prints_the_envelope(
    empty_history: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``status --json`` prints the compact empty envelope."""
    assert cli.main(_invocation("status", "--json")) == 0
    assert capsys.readouterr().out == '{"version":1,"entries":[]}\n'


def test_status_history_selects_the_newest_records(
    empty_history: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``--history 1`` prints only the newest record."""
    for phase in ("pre-apply", "apply"):
        history.record("failure", phase, Path("/nonexistent"), "MacBook", "admin")
    assert cli.main(_invocation("status", "--history", "1")) == 0
    out = capsys.readouterr().out
    assert "phase: apply" in out
    assert "phase: pre-apply" not in out
    assert cli.main(_invocation("status", "--json", "--history=2")) == 0
    payload = capsys.readouterr().out
    assert payload.count('"phase":"apply"') == 1


def test_status_history_zero_prints_the_no_history_line(
    empty_history: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``--history 0`` selects no records and prints the no-history line."""
    history.record("failure", "apply", Path("/nonexistent"), "MacBook", "admin")
    assert cli.main(_invocation("status", "--history", "0")) == 0
    assert capsys.readouterr().out == "No apply history yet.\n"


@pytest.mark.parametrize(
    ("count", "expected"),
    (
        pytest.param(0, (), id="zero"),
        pytest.param(1, ("post-apply",), id="one"),
        pytest.param(2, ("post-apply", "apply"), id="less-than-length"),
        pytest.param(3, ("post-apply", "apply", "pre-apply"), id="equal-to-length"),
        pytest.param(5, ("post-apply", "apply", "pre-apply"), id="greater-than-length"),
    ),
)
def test_status_history_bounds_output_to_the_available_records(
    count: int,
    expected: tuple[str, ...],
    empty_history: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``--history N`` returns ``min(N, len(entries))`` records in both views."""
    for phase in ("pre-apply", "apply", "post-apply"):
        history.record("failure", phase, Path("/nonexistent"), "MacBook", "admin")
    assert cli.main(_invocation("status", "--history", str(count))) == 0
    out = capsys.readouterr().out
    if not expected:
        assert out == "No apply history yet.\n"
    else:
        phases = tuple(
            line.removeprefix("phase: ")
            for line in out.splitlines()
            if line.startswith("phase: ")
        )
        assert phases == expected
    assert cli.main(_invocation("status", "--json", "--history", str(count))) == 0
    payload = json.loads(capsys.readouterr().out)
    assert tuple(entry["phase"] for entry in payload["entries"]) == expected


@pytest.mark.parametrize(
    "args", (("status", "--history="), ("status", "--history", ""))
)
def test_an_empty_history_value_falls_back_to_the_newest_record(
    args: tuple[str, ...], empty_history: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An empty value counts as absent, so the newest record prints and status is 0."""
    history.record("failure", "pre-apply", Path("/nonexistent"), "MacBook", "admin")
    history.record("failure", "apply", Path("/nonexistent"), "MacBook", "admin")
    assert cli.main(_invocation(*args)) == 0
    out = capsys.readouterr().out
    assert "phase: apply" in out
    assert "phase: pre-apply" not in out


def test_the_newest_history_value_wins(
    empty_history: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The last ``--history`` value decides, so a trailing empty one is absent."""
    history.record("failure", "pre-apply", Path("/nonexistent"), "MacBook", "admin")
    history.record("failure", "apply", Path("/nonexistent"), "MacBook", "admin")
    assert cli.main(_invocation("status", "--history=1", "--history=")) == 0
    assert "phase: apply" in capsys.readouterr().out


def _stub_sudo(
    monkeypatch: pytest.MonkeyPatch,
    order: list[str],
    failure: str = "",
    *,
    prefix: tuple[str, ...] = sudo.SUDO_PREFIX,
) -> None:
    """Replace the CLI sudo session with one recording its lifecycle in order."""

    class _Session:
        """A fake SudoSession recording start, verify, and stop."""

        def __init__(self, *, interval: float = 55.0) -> None:
            """Keep the constructor contract without touching the host."""
            del interval

        @property
        def prefix(self) -> tuple[str, ...]:
            """Return the noninteractive prefix apply passes to privileged calls."""
            return prefix

        def start(self, **kwargs: object) -> Self:
            """Record the start or raise the configured authentication failure."""
            if failure:
                raise cli.sudo.SudoAuthError(failure)
            order.append("sudo-start")
            return self

        def verify(self, **kwargs: object) -> None:
            """Record one ticket verification at a phase boundary."""
            order.append("sudo-verify")

        def stop(self) -> None:
            """Record the session shutdown."""
            order.append("sudo-stop")

    monkeypatch.setattr(cli.sudo, "SudoSession", _Session)


def _stub_darwin(
    monkeypatch: pytest.MonkeyPatch, root: Path, user_root: Path
) -> tuple[list[str], list[dict[str, object]]]:
    """Stub every macOS phase, returning the order and the post-apply keywords."""
    order: list[str] = []
    delivered: list[dict[str, object]] = []
    (root / "src" / "nucleus_utils" / "shell").mkdir(parents=True)
    _write_host_registry(root)
    monkeypatch.setattr(cli.env, "log_dir", lambda _root: user_root / "logs")
    _stub_sudo(monkeypatch, order)
    monkeypatch.setattr(
        cli.preflight, "install_host_keys", lambda *a, **k: order.append("keys")
    )
    monkeypatch.setattr(
        cli.rebuild, "run_health_check", lambda *a, **k: order.append("health")
    )
    monkeypatch.setattr(
        cli.rebuild, "pre_build", lambda *a, **k: order.append("pre-build")
    )
    monkeypatch.setattr(
        cli.rebuild, "pin_flake_inputs", lambda *a, **k: order.append("flake-inputs")
    )
    monkeypatch.setattr(
        cli.rebuild, "pin_devshell", lambda *a, **k: order.append("devshell")
    )
    monkeypatch.setattr(
        cli.preflight, "linux_builder", lambda *a, **k: order.append("builder") or False
    )
    monkeypatch.setattr(
        cli.rebuild, "install_repo_root", lambda *a, **k: order.append("repo-root")
    )
    monkeypatch.setattr(cli.gates, "clear", lambda *a, **k: order.append("clear") or ())
    monkeypatch.setattr(
        cli.rebuild,
        "rebuild",
        lambda *a, **k: order.append("rebuild"),
    )
    monkeypatch.setattr(cli.gates, "repair", lambda *a, **k: order.append("repair"))
    monkeypatch.setattr(
        cli.post_activation, "run", lambda *a, **k: order.append("post-activation")
    )
    monkeypatch.setattr(cli, "_prek_hooks", lambda r, **kwargs: order.append("prek"))
    monkeypatch.setattr(
        cli.caddy_trust, "run", lambda _argv, **kwargs: order.append("caddy")
    )

    def fake_post_apply(r: Path, **options: object) -> cli.post_apply.PostApply:
        """Record which keywords the post-apply run received."""
        order.append("post-apply")
        delivered.append(options)
        return cli.post_apply.PostApply(True, ())

    monkeypatch.setattr(cli.post_apply, "run", fake_post_apply)
    monkeypatch.setattr(cli.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(cli.env, "repository_root", lambda: root)
    monkeypatch.setattr(cli.env, "host_name", lambda: "MacBook")
    monkeypatch.setattr(cli.env, "user_root", lambda: user_root)
    return order, delivered


def test_darwin_runs_every_phase_in_order(
    empty_history: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The macOS run is keys, health, pins, gates, rebuild, repair, post-apply."""
    root = empty_history.parent / "repo"
    order, delivered = _stub_darwin(monkeypatch, root, empty_history)
    assert cli.main(_invocation()) == 0
    assert order == [
        "sudo-start",
        "keys",
        "health",
        "pre-build",
        "flake-inputs",
        "devshell",
        "builder",
        "repo-root",
        "clear",
        "sudo-verify",
        "rebuild",
        "repair",
        "sudo-verify",
        "post-activation",
        "prek",
        "caddy",
        "post-apply",
        "sudo-stop",
    ]
    assert delivered[0]["ai_sync"] is True
    assert delivered[0]["replica_sync"] is False
    assert delivered[0]["vm_sync"] is True
    assert delivered[0]["vm_setup"] is False
    assert "manual_host" not in delivered[0]
    assert isinstance(delivered[0]["report"], stream.Report)


def test_a_failed_macos_job_still_runs_the_remaining_phases(
    empty_history: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failed job fails the run, records it, and still lets the later phases run."""
    root = empty_history.parent / "repo"
    order, _ = _stub_darwin(monkeypatch, root, empty_history)

    def fail(*_args: object, **_kwargs: object) -> None:
        """Record the phase, then fail the way a missing TCC grant does."""
        order.append("post-activation")
        raise cli.post_activation.PostActivationError(
            "macos-configure-universal-access exited 1"
        )

    monkeypatch.setattr(cli.post_activation, "run", fail)
    assert cli.main(_invocation()) == 1
    assert order[order.index("post-activation") :] == [
        "post-activation",
        "prek",
        "caddy",
        "post-apply",
        "sudo-stop",
    ]
    entries = history.read_entries()
    assert [(entry["result"], entry["phase"]) for entry in entries] == [
        ("failure", "post-apply")
    ]


def test_a_macos_job_the_runner_cannot_spawn_still_runs_the_remaining_phases(
    empty_history: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A job phase that fails to spawn fails the run and still lets the later phases run."""
    root = empty_history.parent / "repo"
    order, _ = _stub_darwin(monkeypatch, root, empty_history)

    def fail(*_args: object, **_kwargs: object) -> None:
        """Record the phase, then fail the way a missing interpreter does."""
        order.append("post-activation")
        raise OSError(2, "No such file or directory")

    monkeypatch.setattr(cli.post_activation, "run", fail)
    assert cli.main(_invocation()) == 1
    assert order[order.index("post-activation") :] == [
        "post-activation",
        "prek",
        "caddy",
        "post-apply",
        "sudo-stop",
    ]
    entries = history.read_entries()
    assert [(entry["result"], entry["phase"]) for entry in entries] == [
        ("failure", "post-apply")
    ]


def test_a_nixos_post_rebuild_runs_the_nixos_job_list(
    empty_history: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A NixOS run hands the shared runner the NixOS tuple and its package."""
    order: list[str] = []
    runs: list[tuple[tuple[Job, ...], str]] = []
    root = empty_history.parent / "repo"
    _write_host_registry(root)
    monkeypatch.setattr(
        cli.rebuild, "install_repo_root", lambda *_a, **_k: order.append("repo-root")
    )

    def run(jobs: tuple[Job, ...], *, package: str, **_options: object) -> None:
        """Record the job list and the package the runner was asked to run."""
        order.append("post-activation")
        runs.append((jobs, package))

    monkeypatch.setattr(cli.post_activation, "run", run)
    monkeypatch.setattr(cli, "_prek_hooks", lambda *_a, **_k: order.append("prek"))
    monkeypatch.setattr(cli.caddy_trust, "run", lambda *_a, **_k: order.append("caddy"))
    monkeypatch.setattr(
        cli.post_apply,
        "run",
        lambda *_a, **_k: (
            order.append("post-apply") or cli.post_apply.PostApply(True, ())
        ),
    )
    run_state = cli._HistoryState(root=root, host="NixOS", user="admin")
    result = cli._post_rebuild(
        run_state,
        cli._Options(),
        "sudo",
        sudo.SUDO_PREFIX,
        report=stream.Report.for_command(("post-apply",), (), None),
        stage="post-apply",
    )
    assert order == ["post-activation", "prek", "caddy", "post-apply"]
    assert runs == [(nixos_post_activation.JOBS, "nucleus_nixos")]
    assert result.outcome == cli.post_apply.PostApply(True, ())
    assert result.failure is None


def test_each_host_selects_its_own_platforms_job_tuple(tmp_path: Path) -> None:
    """A host resolves to the tuple its platform package holds, not to a copy here."""
    root = tmp_path / "repo"
    _write_host_registry(root)
    macos = cli._jobs_for(root, "MacBook")
    nixos = cli._jobs_for(root, "NixOS")
    assert macos == ("nucleus_macos", macos_post_activation.JOBS)
    assert macos[1] is macos_post_activation.JOBS
    assert nixos == ("nucleus_nixos", nixos_post_activation.JOBS)
    # WHY identity: a job added to the package's tuple is the list this selection
    # hands the runner, so the edit stays inside `src/nucleus_nixos/`.
    assert nixos[1] is nixos_post_activation.JOBS


def test_a_job_list_no_host_or_platform_carries_fails_the_helper(
    tmp_path: Path,
) -> None:
    """An unnamed host or a platform with no tuple fails instead of running another's jobs."""
    root = tmp_path / "repo"
    _write_host_registry(root)
    with pytest.raises(cli.ApplyError, match="unknown host 'Linux'"):
        cli._jobs_for(root, "Linux")
    with pytest.raises(cli.ApplyError, match="no post-activation job list"):
        cli._jobs_for(root, "Windows")


@pytest.mark.parametrize(
    ("damage", "pattern"),
    [("absent", "cannot read"), ("malformed", "Expecting property name")],
    ids=["absent", "malformed"],
)
def test_a_host_registry_the_phase_cannot_use_still_runs_the_later_phases(
    empty_history: Path, monkeypatch: pytest.MonkeyPatch, damage: str, pattern: str
) -> None:
    """An absent or unparsable registry fails the phase after the hooks, CA trust, and tail."""
    order: list[str] = []
    root = empty_history.parent / "repo"
    _write_host_registry(root)
    registry = root / "src" / "nucleus" / "config" / "host-platform-registry.json"
    if damage == "absent":
        registry.unlink()
    else:
        registry.write_text("{", encoding="utf-8")
    monkeypatch.setattr(
        cli.rebuild, "install_repo_root", lambda *_a, **_k: order.append("repo-root")
    )
    monkeypatch.setattr(
        cli.post_activation, "run", lambda *_a, **_k: order.append("post-activation")
    )
    monkeypatch.setattr(cli, "_prek_hooks", lambda *_a, **_k: order.append("prek"))
    monkeypatch.setattr(cli.caddy_trust, "run", lambda *_a, **_k: order.append("caddy"))
    monkeypatch.setattr(
        cli.post_apply,
        "run",
        lambda *_a, **_k: (
            order.append("post-apply") or cli.post_apply.PostApply(True, ())
        ),
    )
    run_state = cli._HistoryState(
        root=root, host="NixOS", user="admin", phase="post-apply"
    )
    result = cli._post_rebuild(
        run_state,
        cli._Options(),
        "sudo",
        sudo.SUDO_PREFIX,
        report=stream.Report.for_command(("post-apply",), (), None),
        stage="post-apply",
    )
    assert isinstance(result.failure, cli.ApplyError)
    assert pattern in str(result.failure)
    # WHY no `post-activation`: the job list no longer resolves, and the phases after
    # it are still owed, so only those three run.
    assert order == ["prek", "caddy", "post-apply"]
    entries = history.read_entries()
    assert [(entry["result"], entry["phase"]) for entry in entries] == [
        ("failure", "post-apply")
    ]


def test_darwin_threads_the_session_prefix_to_privileged_phases(
    empty_history: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every Darwin privileged phase receives the one session's prefix."""
    root = empty_history.parent / "repo"
    _write_host_registry(root)
    prefix = ("priv", "-n")
    order: list[str] = []
    _stub_sudo(monkeypatch, order, prefix=prefix)
    seen: list[tuple[str, object]] = []
    monkeypatch.setattr(cli.env, "log_dir", lambda _root: empty_history / "logs")
    monkeypatch.setattr(cli.env, "repository_root", lambda: root)
    monkeypatch.setattr(cli.env, "host_name", lambda: "MacBook")
    monkeypatch.setattr(cli.env, "user_root", lambda: empty_history)
    monkeypatch.setattr(cli.platform, "system", lambda: "Darwin")

    def record(name: str, options: dict[str, object]) -> None:
        """Record the prefix keyword one phase received."""
        seen.append((name, options["prefix"]))

    monkeypatch.setattr(
        cli.preflight,
        "install_host_keys",
        lambda _root, **k: record("keys", k),
    )
    monkeypatch.setattr(
        cli.rebuild,
        "run_health_check",
        lambda _root, **k: record("health", k),
    )
    monkeypatch.setattr(
        cli.rebuild, "pre_build", lambda *_a, **k: record("pre-build", k)
    )
    monkeypatch.setattr(
        cli.rebuild,
        "pin_flake_inputs",
        lambda _root, **k: record("flake-inputs", k),
    )
    monkeypatch.setattr(
        cli.rebuild, "pin_devshell", lambda _root, **k: record("devshell", k)
    )
    monkeypatch.setattr(cli.preflight, "linux_builder", lambda *_a, **_k: False)
    monkeypatch.setattr(
        cli.rebuild,
        "install_repo_root",
        lambda _root, _host, **k: record("repo-root", k),
    )
    monkeypatch.setattr(cli.gates, "clear", lambda *_a, **_k: ())
    monkeypatch.setattr(cli.rebuild, "rebuild", lambda _root, **k: record("rebuild", k))
    monkeypatch.setattr(
        cli.gates,
        "repair",
        lambda _root, _host, _targets, **k: record("repair", k),
    )
    monkeypatch.setattr(cli.post_activation, "run", lambda *_a, **_k: None)
    monkeypatch.setattr(cli, "_prek_hooks", lambda _root, **_k: None)
    monkeypatch.setattr(
        cli.caddy_trust,
        "run",
        lambda _argv, **k: record("caddy", {"prefix": k["sudo_prefix"]}),
    )
    monkeypatch.setattr(
        cli.post_apply,
        "run",
        lambda _root, **_k: cli.post_apply.PostApply(True, ()),
    )
    assert cli.main(_invocation()) == 0
    assert seen == [
        ("keys", prefix),
        ("health", prefix),
        ("pre-build", prefix),
        ("flake-inputs", prefix),
        ("devshell", prefix),
        ("repo-root", prefix),
        ("rebuild", prefix),
        ("repair", prefix),
        ("caddy", prefix),
    ]


def test_apply_modules_have_no_hidden_prefix_surface() -> None:
    """No apply module hardcodes the sudo prefix or carries the old flag."""
    package = Path(cli.__file__).parent
    for name in (
        "health",
        "preflight",
        "rebuild",
        "nix",
        "gates",
        "store",
        "activation",
    ):
        source = (package / f"{name}.py").read_text(encoding="utf-8")
        assert "sudo_prefix" not in source
        assert '"sudo", "-n"' not in source
    source = Path(cli.__file__).read_text(encoding="utf-8")
    assert "--sudo-prefix" not in source
    assert '"sudo", "-n"' not in source


def test_darwin_delivers_every_sync_flag_to_the_post_apply_steps(
    empty_history: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The four sync flags reach the post-apply run instead of dying in the parser."""
    root = empty_history.parent / "repo"
    _, delivered = _stub_darwin(monkeypatch, root, empty_history)
    assert (
        cli.main(
            _invocation("--no-ai-sync", "--replica-sync", "--vm-setup", "--no-vm-sync")
        )
        == 0
    )
    assert delivered[0]["ai_sync"] is False
    assert delivered[0]["replica_sync"] is True
    assert delivered[0]["vm_sync"] is False
    assert delivered[0]["vm_setup"] is True
    assert "manual_host" not in delivered[0]


def test_plain_linux_home_manager_starts_sudo_session(
    empty_history: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Standalone home-manager applies start one session before elevated post steps."""
    order: list[str] = []
    _stub_sudo(monkeypatch, order)
    monkeypatch.setattr(cli.env, "log_dir", lambda _root: empty_history / "logs")
    monkeypatch.setattr(
        cli,
        "_pre_rebuild",
        lambda _run, _options, *, prefix, report, stage, progress: (
            order.append(f"pre:{stage}") or None
        ),
    )
    monkeypatch.setattr(cli.gates, "clear", lambda *a, **k: order.append("clear") or ())
    monkeypatch.setattr(
        cli.rebuild, "install_repo_root", lambda *a, **k: order.append("repo-root")
    )
    monkeypatch.setattr(cli.rebuild, "switch", lambda *a, **k: order.append("switch"))
    monkeypatch.setattr(
        cli.gates,
        "repair",
        lambda *a, **k: order.append("repair"),
    )

    def fake_post(
        _run: object,
        _options: object,
        trust: str,
        prefix: tuple[str, ...],
        *,
        report: object,
        stage: str,
        progress: object = None,
    ) -> cli._PostApplyOutcome:
        """Record the post-rebuild arguments without touching the host."""
        del _run, _options, report, progress
        order.append(f"post:{trust}:NixOS:{prefix}:{stage}")
        return cli._PostApplyOutcome(cli.post_apply.PostApply(True, ()), None)

    monkeypatch.setattr(cli, "_post_rebuild", fake_post)
    monkeypatch.setattr(cli.platform, "system", lambda: "Linux")
    monkeypatch.setattr(cli, "_nixos", lambda: False)
    monkeypatch.setattr(
        cli.env, "repository_root", lambda: empty_history.parent / "repo"
    )
    monkeypatch.setattr(cli.env, "host_name", lambda: "NixOS")
    monkeypatch.setattr(cli.env, "user_root", lambda: empty_history)
    assert cli.main(_invocation("--user=admin")) == 0
    assert "✓ apply done in " in capsys.readouterr().out
    assert order == [
        "sudo-start",
        "pre:pre-apply",
        "repo-root",
        "clear",
        "switch",
        "repair",
        "sudo-verify",
        f"post:user:NixOS:{sudo.SUDO_PREFIX}:post-apply",
        "sudo-stop",
    ]


def test_sudo_auth_failure_returns_an_apply_error(
    empty_history: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A SudoAuthError at the CLI boundary becomes one apply error and status 1."""
    root = empty_history.parent / "repo"
    order: list[str] = []
    _stub_sudo(
        monkeypatch,
        order,
        failure="sudo -v failed with status 1: a password is required",
    )
    monkeypatch.setattr(cli.env, "log_dir", lambda _root: empty_history / "logs")
    monkeypatch.setattr(cli.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(cli.env, "repository_root", lambda: root)
    monkeypatch.setattr(cli.env, "host_name", lambda: "MacBook")
    assert cli.main(_invocation()) == 1
    assert order == []
    err = capsys.readouterr().err
    log = next((empty_history / "logs").glob("apply-*.log"))
    assert err.endswith(
        "apply: error: sudo -v failed with status 1: a password is required\n"
        f"apply: see the full log: {log}\n"
    )


def test_audit_store_uses_one_session_prefix_on_darwin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The Darwin audit-store run starts one session and passes its prefix."""
    order: list[str] = []
    _stub_sudo(monkeypatch, order)
    seen: list[tuple[Path, Sequence[str]]] = []

    def fake_audit(root: Path, *, prefix: Sequence[str], **kwargs: object) -> None:
        """Record the audit root and prefix in the session lifecycle order."""
        del kwargs
        seen.append((root, prefix))
        order.append("audit")

    monkeypatch.setattr(cli.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(cli.env, "repository_root", lambda: Path("/repo"))
    monkeypatch.setattr(cli.store, "audit", fake_audit)
    assert cli._audit_store() == 0
    assert seen == [(Path("/repo"), sudo.SUDO_PREFIX)]
    assert order == ["sudo-start", "audit", "sudo-stop"]


def test_audit_store_skips_the_session_on_non_darwin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A non-Darwin audit-store run passes an empty prefix without a session."""
    order: list[str] = []
    _stub_sudo(monkeypatch, order)
    seen: list[tuple[Path, Sequence[str]]] = []

    def fake_audit(root: Path, *, prefix: Sequence[str], **kwargs: object) -> None:
        """Record the audit root and prefix in the session lifecycle order."""
        del kwargs
        seen.append((root, prefix))
        order.append("audit")

    monkeypatch.setattr(cli.platform, "system", lambda: "Linux")
    monkeypatch.setattr(cli.env, "repository_root", lambda: Path("/repo"))
    monkeypatch.setattr(cli.store, "audit", fake_audit)
    assert cli._audit_store() == 0
    assert seen == [(Path("/repo"), ())]
    assert order == ["audit"]


def test_health_check_store_audit_auth_failure_is_an_apply_error(
    empty_history: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A health-check SudoAuthError ends as the normal apply error, not a traceback."""
    root = empty_history.parent / "repo"
    order: list[str] = []
    _stub_sudo(
        monkeypatch,
        order,
        failure="sudo -v failed with status 1: a password is required",
    )
    monkeypatch.setattr(cli.env, "repository_root", lambda: root)
    monkeypatch.setattr(cli.env, "log_dir", lambda _root: empty_history / "logs")
    monkeypatch.setattr(cli.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(cli.shutil, "which", lambda name: "/bin/nix")
    assert cli.main(_invocation("health-check", "--store-audit")) == 1
    assert order == []
    err = capsys.readouterr().err
    assert "Traceback" not in err
    log = next((empty_history / "logs").glob("apply-*.log"))
    assert err.endswith(
        "apply: error: sudo -v failed with status 1: a password is required\n"
        f"apply: see the full log: {log}\n"
    )


def test_an_integration_error_returns_status_one(
    empty_history: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An integration error already emitted its line and ends apply cleanly."""

    def fail(_invocation: Invocation) -> int:
        """Raise the error the integration boundary emits before escaping."""
        raise IntegrationError("bad registry")

    monkeypatch.setattr(cli, "_dispatch", fail)

    assert cli.main(_invocation("status")) == 1


def test_reported_apply_failure_emits_the_log_hint_once_without_logging_it(
    empty_history: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A reported failure keeps its line, adds the console-only log hint once."""
    root = empty_history.parent / "repo"
    logs = empty_history / "logs"
    monkeypatch.setattr(cli.env, "repository_root", lambda: root)
    monkeypatch.setattr(cli.env, "log_dir", lambda _root: logs)
    monkeypatch.setattr(cli.env, "ensure_environment", lambda _root: None)

    def fail(_parsed: object, **_kwargs: object) -> int:
        """Emit the reported error line and abandon apply with its exception."""
        cli.console.error("the failure message")

    monkeypatch.setattr(cli, "_dispatch", fail)
    assert cli.main(_invocation()) == 1
    err = capsys.readouterr().err
    log = next(logs.glob("apply-*.log"))
    line = "apply: error: the failure message"
    hint = f"apply: see the full log: {log}"
    assert err.count(line) == 1
    assert err.count(hint) == 1
    content = log.read_text(encoding="utf-8")
    assert content.count(line) == 1
    assert hint not in content


def test_an_integration_error_during_phases_returns_status_one(
    empty_history: Path,
) -> None:
    """A phase integration failure returns 1 after the history finalizer runs."""
    run = cli._HistoryState(root=Path("/nonexistent"), host="MacBook", user="admin")

    def phases() -> None:
        """Raise one integration error inside the phase boundary."""
        raise IntegrationError("bad registry")

    with pytest.raises(IntegrationError):
        cli._with_signals(run, phases)
    entry = history.read_entries()[-1]
    assert entry["result"] == "failure"
    assert entry["phase"] == "pre-apply"


def test_an_escaping_error_is_recorded_as_a_failure(empty_history: Path) -> None:
    """An exception the signal and apply branches do not name still leaves a record."""
    run = cli._HistoryState(root=Path("/nonexistent"), host="MacBook", user="admin")

    def phases() -> None:
        """Fail the way an unexpected operating-system error does."""
        raise OSError("disk gone")

    with pytest.raises(OSError):
        cli._with_signals(run, phases)
    entry = history.read_entries()[-1]
    assert entry["result"] == "failure"
    assert entry["phase"] == "pre-apply"


@pytest.mark.parametrize(
    ("args", "message"),
    (
        (("status", "--history"), "--history needs a value\n"),
        (
            ("status", "--history", "two"),
            "status: --history requires a non-negative integer\n",
        ),
        (
            ("status", "--history", " "),
            "status: --history requires a non-negative integer\n",
        ),
        (("status", "--nope"), "unknown option '--nope'\n"),
        (("health-check", "--nope"), "unknown option '--nope'\n"),
    ),
)
def test_subcommand_refusals_report_an_error(
    args: tuple[str, ...],
    message: str,
    empty_history: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Each malformed subcommand invocation is one F1 error line and exits 2."""
    assert cli.main(Invocation("apply", args, frozenset(), {})) == 2
    assert f"apply: error: {message}" in capsys.readouterr().err


@pytest.mark.parametrize(
    "value",
    ("-1", "+1", "1.5", "", " 5", "999999999999999999999999999999"),
)
@pytest.mark.parametrize("mode", ("apply", "health-check"))
def test_min_free_rejects_nonnegative_integer_violations_as_usage_errors(
    mode: str,
    value: str,
    empty_history: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Negative, signed, decimal, empty, and overflow values exit 2."""
    arguments = ("--min-free-bytes", value)
    if mode == "health-check":
        arguments = ("health-check", *arguments)
    assert cli.main(_invocation(*arguments)) == 2
    assert (
        "apply: error: --min-free-bytes requires a nonnegative integer value in bytes\n"
        in capsys.readouterr().err
    )


def test_apply_parser_accepts_zero_min_free() -> None:
    """The apply flag grammar accepts a zero byte threshold."""
    assert cli._parse_apply(("--min-free-bytes", "0")).min_free_bytes == "0"


def test_health_check_accepts_zero_and_forwards_it(
    empty_history: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A zero threshold reaches the health check through the one started session."""
    order: list[str] = []
    _stub_sudo(monkeypatch, order)
    seen: list[dict[str, object]] = []

    def fake_run(root: Path, **options: object) -> None:
        """Record the health options without running host probes."""
        del root
        order.append("health")
        seen.append(options)

    monkeypatch.setattr(cli.health, "run", fake_run)
    monkeypatch.setattr(cli.env, "repository_root", lambda: Path("/repo"))
    monkeypatch.setattr(cli.env, "log_dir", lambda _root: empty_history / "logs")
    assert cli.main(_invocation("health-check", "--min-free-bytes", "0")) == 0
    assert seen[0]["min_free_bytes"] == 0
    assert seen[0]["prefix"] == ()
    assert order == ["health"]


def test_health_check_store_audit_uses_one_session_prefix_on_darwin(
    empty_history: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A Darwin store audit starts one session in the CLI and threads its prefix."""
    prefix = ("priv", "-n")
    order: list[str] = []
    _stub_sudo(monkeypatch, order, prefix=prefix)
    seen: list[dict[str, object]] = []

    def fake_run(root: Path, **options: object) -> None:
        """Record the health options inside the session lifecycle."""
        del root
        order.append("health")
        seen.append(options)

    monkeypatch.setattr(cli.health, "run", fake_run)
    monkeypatch.setattr(cli.env, "repository_root", lambda: Path("/repo"))
    monkeypatch.setattr(cli.env, "log_dir", lambda _root: empty_history / "logs")
    monkeypatch.setattr(cli.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(cli.shutil, "which", lambda name: "/bin/nix")
    assert cli.main(_invocation("health-check", "--store-audit")) == 0
    assert seen[0]["prefix"] == prefix
    assert order == ["sudo-start", "health", "sudo-stop"]


def test_health_check_store_audit_skips_the_session_when_nix_is_absent(
    empty_history: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A skipped audit starts no session and passes an empty prefix."""
    order: list[str] = []
    _stub_sudo(monkeypatch, order)
    seen: list[dict[str, object]] = []

    def fake_run(root: Path, **options: object) -> None:
        """Record the health options without running host probes."""
        del root
        seen.append(options)

    monkeypatch.setattr(cli.health, "run", fake_run)
    monkeypatch.setattr(cli.env, "repository_root", lambda: Path("/repo"))
    monkeypatch.setattr(cli.env, "log_dir", lambda _root: empty_history / "logs")
    monkeypatch.setattr(cli.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(cli.shutil, "which", lambda name: None)
    assert cli.main(_invocation("health-check", "--store-audit")) == 0
    assert seen[0]["prefix"] == ()
    assert order == []


def test_health_check_rejects_the_old_hidden_sudo_prefix(
    empty_history: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The removed hidden prefix flag is a strict usage error."""
    monkeypatch.setattr(cli.env, "repository_root", lambda: Path("/repo"))
    monkeypatch.setattr(cli.env, "log_dir", lambda _root: empty_history / "logs")
    assert cli.main(_invocation("health-check", "--sudo-prefix", "sudo -n")) == 2
    assert "unknown option '--sudo-prefix'" in capsys.readouterr().err


def test_health_check_default_comes_from_the_shared_policy(
    empty_history: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An omitted threshold resolves through the shared policy loader."""
    order: list[str] = []
    _stub_sudo(monkeypatch, order)
    seen: list[dict[str, object]] = []

    def fake_run(root: Path, **options: object) -> None:
        """Record the health options without running host probes."""
        del root
        seen.append(options)

    monkeypatch.setattr(cli.health, "run", fake_run)
    monkeypatch.setattr(cli.env, "repository_root", lambda: Path("/repo"))
    monkeypatch.setattr(cli.env, "log_dir", lambda _root: empty_history / "logs")
    monkeypatch.setattr(cli.space, "load", lambda: cli.space.Policy(123, 456))
    assert cli.main(_invocation("health-check")) == 0
    assert seen[0]["min_free_bytes"] == 123
    assert seen[0]["prefix"] == ()
    assert order == []


def test_record_appends_one_history_entry(
    empty_history: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The Windows apply records through the same owner the POSIX apply uses."""
    assert cli.main(_invocation("record", "--result", "success")) == 0
    capsys.readouterr()

    assert cli.main(_invocation("status", "--json")) == 0
    entries = json.loads(capsys.readouterr().out)["entries"]
    assert len(entries) == 1
    assert entries[0]["result"] == "success"


def test_record_rejects_an_unknown_result(capsys: pytest.CaptureFixture[str]) -> None:
    """A result outside the two the record shape allows is a usage error."""
    assert cli.main(_invocation("record", "--result", "maybe")) == 2
    assert "--result must be one of: success, failure" in capsys.readouterr().err


def test_internal_macos_delegates_to_the_macos_step_dispatcher(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The hidden macOS route forwards the step and its arguments unchanged."""
    seen: list[tuple[str, ...]] = []

    def macos_main(argv: Sequence[str]) -> int:
        """Record the step arguments and return a distinct status."""
        seen.append(tuple(argv))
        return 5

    monkeypatch.setattr(cli.macos_cli, "main", macos_main)
    assert cli.main(_invocation("internal", "macos", "install_rosetta")) == 5
    assert seen == [("install_rosetta",)]


def test_apply_phase_announcements(
    empty_history: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Each long apply phase marks its stage under its own label in order."""
    root = empty_history.parent / "repo"
    _stub_darwin(monkeypatch, root, empty_history)
    assert cli.main(_invocation()) == 0
    out = capsys.readouterr().out
    preflight_at = out.index("pre-apply: checking pre-flight prerequisites...")
    apply_at = out.index("apply: switching host configuration...")
    post_apply_at = out.index("post-apply: syncing models, Jellyfin, VMs, and caches")
    manual_at = out.index("manual: reading the host manual")
    assert preflight_at < apply_at < post_apply_at < manual_at
    assert "running" not in out


def test_the_post_apply_phase_announces_what_it_syncs(
    empty_history: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The post-apply phase opens naming the models, Jellyfin, VMs, and caches."""
    root = empty_history.parent / "repo"
    _stub_darwin(monkeypatch, root, empty_history)
    assert cli.main(_invocation()) == 0
    out = capsys.readouterr().out
    assert "post-apply: syncing models, Jellyfin, VMs, and caches\n" in out


def test_the_git_hook_installation_label_inside_apply_stays_bold_and_unprefixed(
    empty_history: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The hook warning inside apply keeps its own bold label and no nucleus prefix."""
    for name in ("NO_COLOR", "CLICOLOR_FORCE", "TERM"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("FORCE_COLOR", "1")
    monkeypatch.setenv("NUCLEUS_LOG_DIR", str(empty_history / "logs"))
    root = empty_history.parent / "repo"
    _stub_darwin(monkeypatch, root, empty_history)
    (root / "prek.toml").write_text("", encoding="utf-8")
    monkeypatch.setattr(
        cli,
        "_prek_hooks",
        lambda hook_root, **kwargs: cli.prek.install_hooks(hook_root, **kwargs),
    )
    monkeypatch.setattr(cli.prek.shutil, "which", lambda _name: None)
    assert cli.main(_invocation()) == 0
    captured = capsys.readouterr()
    message = f"prek binary not found; skipping hook installation for {root}"
    expected = output.format_message(
        "git hook installation",
        message,
        level=output.Level.WARNING,
        paint=output.palette(),
    )
    assert expected.startswith("\x1b[1mgit hook installation\x1b[0m: ")
    assert expected in captured.err
    assert "nucleus:" not in captured.err


def test_each_stage_reports_its_result(
    empty_history: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Each successful stage closes with its elapsed time and the run ends done."""
    root = empty_history.parent / "repo"
    _stub_darwin(monkeypatch, root, empty_history)
    assert cli.main(_invocation()) == 0
    out = capsys.readouterr().out
    assert "✓ pre-apply done in " in out
    assert "✓ apply done in " in out
    assert "✓ post-apply done in " in out
    final = out.splitlines()[-1]
    assert final.startswith("apply: done in ")
    assert "full log: " in final


def test_a_nixos_run_reports_each_stage_result(
    empty_history: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The NixOS arm closes every stage with its result and the run ends done."""
    root = empty_history.parent / "repo"
    _stub_darwin(monkeypatch, root, empty_history)
    monkeypatch.setattr(cli.platform, "system", lambda: "Linux")
    monkeypatch.setattr(cli, "_nixos", lambda: True)
    monkeypatch.setattr(cli.env, "host_name", lambda: "NixOS")
    assert cli.main(_invocation()) == 0
    out = capsys.readouterr().out
    assert "✓ pre-apply done in " in out
    assert "✓ apply done in " in out
    assert "✓ post-apply done in " in out
    final = out.splitlines()[-1]
    assert final.startswith("apply: done in ")
    assert "full log: " in final


def test_a_failed_stage_reports_a_cross_result_and_no_done(
    empty_history: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A failed stage prints its cross result and no closing done line."""
    root = empty_history.parent / "repo"
    _stub_darwin(monkeypatch, root, empty_history)

    def fail(*_args: object, **_kwargs: object) -> None:
        """Fail the rebuild stage after its start line."""
        raise cli.ApplyError("rebuild broke")

    monkeypatch.setattr(cli.rebuild, "rebuild", fail)
    assert cli.main(_invocation()) == 1
    out = capsys.readouterr().out
    assert "✓ pre-apply done in " in out
    assert "✗ apply failed after " in out
    assert "✓ apply done in" not in out
    assert "apply: done" not in out
    assert "manual: reading the host manual" not in out


def test_an_interrupted_stage_reports_a_cross_result_and_no_done(
    empty_history: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An interrupted stage prints its cross result and no closing done line."""
    root = empty_history.parent / "repo"
    _stub_darwin(monkeypatch, root, empty_history)

    def interrupt(*_args: object, **_kwargs: object) -> None:
        """Interrupt the rebuild stage after its start line."""
        raise cli._Interrupted(130)

    monkeypatch.setattr(cli.rebuild, "rebuild", interrupt)
    assert cli.main(_invocation()) == 130
    out = capsys.readouterr().out
    assert "✓ pre-apply done in " in out
    assert "✗ apply failed after " in out
    assert "✓ apply done in" not in out
    assert "apply: done" not in out


def test_apply_announces_phases_and_rebuild_argv(
    empty_history: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The rebuild phase announcement precedes the rebuild child's first line."""
    root = empty_history.parent / "repo"
    original = cli.rebuild.rebuild
    _stub_darwin(monkeypatch, root, empty_history)
    argv_seen: list[tuple[str, ...]] = []

    def fake_nix(
        root_arg: Path, arguments: tuple[str, ...], **options: object
    ) -> process.Completed:
        """Record the argv and run one live child through the real runner."""
        del root_arg
        argv_seen.append(arguments)
        return stream.run(
            (sys.executable, "-c", "print('rebuild-child')"),
            display=stream.Display.LIVE,
            label=str(options["label"]),
            check=False,
        )

    monkeypatch.setattr(
        cli.rebuild,
        "rebuild",
        lambda root_arg, **options: original(root_arg, **options),
    )
    monkeypatch.setattr(cli.rebuild.nix, "run", fake_nix)
    sink = io.StringIO()
    monkeypatch.setattr(sys, "stdout", sink)
    monkeypatch.setattr(sys, "stderr", sink)
    assert cli.main(_invocation()) == 0
    written = sink.getvalue()
    assert written.index("apply: switching host configuration...") < written.index(
        "switch configuration: rebuild-child"
    )
    assert argv_seen[-1] == (
        "run",
        f"{root}/src#darwin-rebuild",
        "--",
        "switch",
        "--flake",
        f"{root}/src#MacBook",
    )


def test_internal_hook_still_runs_the_activation_step(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The two-argument internal contract still reaches ``activation.run``."""
    seen: list[tuple[str, Path]] = []

    def activation_run(hook: str, document: Path, *, label: str) -> int:
        """Record the hook and its paths document and return success."""
        del label
        seen.append((hook, document))
        return 0

    monkeypatch.setattr(cli.activation, "run", activation_run)
    document = tmp_path / "paths.json"
    assert cli.main(_invocation("internal", "pre", str(document))) == 0
    assert seen == [("pre", document)]


def _report_log(report: stream.Report) -> Path:
    """Return the report's log path, asserting the run owns one."""
    path = report.log_path
    assert path is not None
    return path


def _stream_stub(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    *,
    fail: bool = False,
    unexpected: bool = False,
) -> tuple[Path, Path, list[object]]:
    """Stub a Darwin apply whose preflight and rebuild stream known child lines."""
    reports: list[object] = []
    empty_history = tmp_path / "nucleus"
    empty_history.mkdir(parents=True, exist_ok=True)
    root = tmp_path / "repo"
    _stub_darwin(monkeypatch, root, empty_history)

    def preflight_child(
        root_arg: Path,
        *,
        enabled: bool,
        store_audit: bool,
        min_free_bytes: str,
        prefix: tuple[str, ...] = (),
        report: stream.Report | None = None,
        stage: str = "pre-apply",
        progress: object = None,
    ) -> None:
        """Run one short child through the shared report."""
        del root_arg, enabled, store_audit, min_free_bytes, prefix, progress
        reports.append(report)
        if unexpected:
            raise RuntimeError("surprise")
        if fail:
            raise process.CommandFailed(
                process.Completed(
                    argv=("cmd", "arg"),
                    returncode=3,
                    stdout="",
                    stderr="boom\nline-two\n",
                )
            )
        stream.run(
            (sys.executable, "-c", "print('preflight-child')"),
            display=stream.Display.LIVE,
            label="apply",
            report=report,
            stage=stage,
            check=False,
        )

    def rebuild_child(
        *args: object,
        report: stream.Report | None = None,
        stage: str = "apply",
        **options: object,
    ) -> None:
        """Run one rebuild child through the shared report."""
        del args, options
        reports.append(report)
        stream.run(
            (sys.executable, "-c", "print('rebuild-child')"),
            display=stream.Display.LIVE,
            label="apply",
            report=report,
            stage=stage,
            check=False,
        )

    monkeypatch.setattr(cli.rebuild, "run_health_check", preflight_child)
    monkeypatch.setattr(cli.rebuild, "rebuild", rebuild_child)
    return root, empty_history / "logs", reports


def test_default_apply_hides_child_output_and_logs_each_line_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """With no --verbose, child lines stay off the console and land in the log once."""
    _root, logs, reports = _stream_stub(monkeypatch, tmp_path)
    assert cli.main(_invocation()) == 0
    captured = capsys.readouterr()
    assert "apply: preflight-child" not in captured.out
    assert "apply: rebuild-child" not in captured.out
    assert "apply: running" not in captured.err
    assert "post-apply: syncing models, Jellyfin, VMs, and caches" in captured.out
    assert "running" not in captured.out + captured.err
    report = reports[0]
    assert isinstance(report, stream.Report)
    assert _report_log(report).parent == logs
    content = _report_log(report).read_text(encoding="utf-8")
    assert content.count("apply: preflight-child") == 1
    assert content.count("apply: rebuild-child") == 1


def test_verbose_all_stages_streams_every_child_live_and_logs_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A bare --verbose selects every stage for live console output."""
    _root, _logs, reports = _stream_stub(monkeypatch, tmp_path)
    assert cli.main(_invocation("--verbose")) == 0
    captured = capsys.readouterr()
    assert "apply: preflight-child" in captured.out
    assert "apply: rebuild-child" in captured.out
    combined = captured.out + captured.err
    assert sys.executable not in combined
    assert "print('preflight-child')" not in combined
    report = reports[0]
    assert isinstance(report, stream.Report)
    content = _report_log(report).read_text(encoding="utf-8")
    assert content.count("apply: preflight-child") == 1
    assert content.count("apply: rebuild-child") == 1


def test_verbose_selected_stage_shows_only_that_stage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """--verbose=pre-apply shows its children while the apply phase stays hidden."""
    _root, _logs, reports = _stream_stub(monkeypatch, tmp_path)
    assert cli.main(_invocation("--verbose=pre-apply")) == 0
    captured = capsys.readouterr()
    assert "apply: preflight-child" in captured.out
    assert "apply: rebuild-child" not in captured.out
    report = reports[0]
    assert isinstance(report, stream.Report)
    assert (
        _report_log(report).read_text(encoding="utf-8").count("apply: rebuild-child")
        == 1
    )


def test_repeated_verbose_flags_accumulate_stages(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Repeated --verbose values accumulate into one stage selection."""
    _root, _logs, _reports = _stream_stub(monkeypatch, tmp_path)
    assert cli.main(_invocation("--verbose=pre-apply", "--verbose=apply")) == 0
    captured = capsys.readouterr()
    assert "apply: preflight-child" in captured.out
    assert "apply: rebuild-child" in captured.out


@pytest.mark.parametrize(
    ("prefix", "field", "expected"),
    (
        ((("user", "alice"),), "target_user", "alice"),
        ((("min-free-bytes", "123"),), "min_free_bytes", "123"),
        (
            (("verbose", True),),
            "verbose",
            ("pre-apply", "apply", "post-apply", "manual"),
        ),
        (
            (("verbose", "pre-apply"), ("verbose", "apply")),
            "verbose",
            ("pre-apply", "apply"),
        ),
    ),
)
def test_pre_command_options_reach_the_real_apply_handler(
    prefix: tuple[tuple[str, core_cli.OptionValue], ...],
    field: str,
    expected: object,
    empty_history: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Pre-command apply options resolve before the real handler's dispatch."""
    root = empty_history.parent / "repo"
    _stub_darwin(monkeypatch, root, empty_history)
    seen: list[cli._Options] = []

    def capture(
        run: cli._HistoryState,
        options: cli._Options,
        *,
        prefix: tuple[str, ...],
        report: stream.Report,
        stage: str,
        progress: object = None,
    ) -> None:
        """Record the resolved options instead of running the pre-rebuild steps."""
        del run, prefix, report, stage, progress
        seen.append(options)

    monkeypatch.setattr(cli, "_pre_rebuild", capture)
    invocation = Invocation("apply", (), frozenset(), {}, prefix=prefix)
    assert cli.main(invocation) == 0
    assert len(seen) == 1
    assert getattr(seen[0], field) == expected


@pytest.mark.parametrize(
    "flags",
    (
        ("--verbose", "--verbose=pre-apply"),
        ("--verbose=pre-apply", "--verbose"),
    ),
)
def test_mixed_bare_and_valued_verbose_keeps_all_stages(
    flags: tuple[str, ...],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A bare --verbose mixed with a stage value still selects every stage."""
    _root, _logs, _reports = _stream_stub(monkeypatch, tmp_path)
    assert cli.main(_invocation(*flags)) == 0
    captured = capsys.readouterr()
    assert "apply: preflight-child" in captured.out
    assert "apply: rebuild-child" in captured.out


@pytest.mark.parametrize("value", ("", " ", "pre-apply,unknown", "unknown,unknown"))
def test_invalid_verbose_stage_is_a_usage_error_listing_valid_stages(
    value: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Unknown or empty phase tokens exit 2 with valid phases and usage text."""
    root = tmp_path / "repo"
    monkeypatch.setattr(cli.env, "repository_root", lambda: root)
    monkeypatch.setattr(cli.env, "log_dir", lambda _root: tmp_path / "logs")
    assert cli.main(_invocation(f"--verbose={value}")) == 2
    err = capsys.readouterr().err
    assert "valid phases: pre-apply, apply, post-apply, manual" in err
    assert "usage: nucleus apply" in err


@pytest.mark.parametrize(
    "flag",
    (
        "--ai-sync",
        "--no-replica-sync",
        "--vm-sync",
        "--no-vm-setup",
        "--health-check",
        "--no-store-audit",
        "--target-user=admin",
        "--username=admin",
    ),
)
def test_reduced_apply_switches_reject_dropped_forms(flag: str) -> None:
    """Positive defaults and opt-in negations are no longer accepted."""
    with pytest.raises(core_cli.UsageError):
        cli._parse_apply((flag,))


def test_reduced_apply_switches_keep_the_remaining_forms() -> None:
    """The reduced POSIX switch set parses."""
    options = cli._parse_apply(
        (
            "--no-ai-sync",
            "--no-vm-sync",
            "--no-health-check",
            "--replica-sync",
            "--vm-setup",
            "--store-audit",
            "--user=bob",
        )
    )
    assert options.ai_sync is False
    assert options.vm_sync is False
    assert options.health_check is False
    assert options.replica_sync is True
    assert options.vm_setup is True
    assert options.store_audit is True
    assert options.target_user == "bob"


def test_failure_summary_names_phase_operation_status_and_log(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A failed child reports one F1 summary with its log path and hidden tail."""
    _root, _logs, reports = _stream_stub(monkeypatch, tmp_path, fail=True)
    assert cli.main(_invocation()) == 1
    captured = capsys.readouterr()
    report = reports[0]
    assert isinstance(report, stream.Report)
    assert "pre-apply: cmd arg failed with exit status 3" in captured.err
    assert captured.err.count("failed with exit status 3") == 1
    assert "exited with status" not in captured.err
    log = _report_log(report)
    assert f"log: {log}" in captured.err
    assert captured.err.count(str(log)) == 1
    assert "apply: see the full log for details" in captured.err
    assert "apply: boom" in captured.err
    assert "apply: line-two" in captured.err
    content = _report_log(report).read_text(encoding="utf-8")
    assert content.count("pre-apply: cmd arg failed with exit status 3") == 1
    assert content.count("apply: boom") == 0
    assert content.count("line-two") == 0


def test_failure_summary_still_appears_when_the_stage_is_verbose(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A verbose stage reports the failure line without a hidden tail."""
    _root, _logs, reports = _stream_stub(monkeypatch, tmp_path, fail=True)
    assert cli.main(_invocation("--verbose=pre-apply")) == 1
    captured = capsys.readouterr()
    report = reports[0]
    assert isinstance(report, stream.Report)
    assert "pre-apply: cmd arg failed with exit status 3" in captured.err
    assert "apply: boom" not in captured.err
    log = _report_log(report)
    assert f"log: {log}" in captured.err
    assert captured.err.count(str(log)) == 1
    assert (
        _report_log(report)
        .read_text(encoding="utf-8")
        .count("pre-apply: cmd arg failed with exit status 3")
        == 1
    )


def test_apply_failure_summary_never_formats_bare_semicolon(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A failed child summary always carries concrete detail, never ``: ;``."""
    _root, _logs, reports = _stream_stub(monkeypatch, tmp_path, fail=True)
    assert cli.main(_invocation()) == 1
    err = capsys.readouterr().err
    report = reports[0]
    assert isinstance(report, stream.Report)
    log = _report_log(report)
    error_lines = [
        line for line in err.splitlines() if line.startswith("apply: error:")
    ]
    assert len(error_lines) == 1
    summary = error_lines[0]
    assert ": ;" not in err
    assert summary.count("cmd arg") == 1
    assert summary.count("failed with exit status 3") == 1
    assert "exited with status" not in summary
    assert summary.count(f"log: {log}") == 1


def test_the_summary_names_the_failed_post_apply_step_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A failed post-apply step is one error line naming the phase and step once."""
    _root, _logs, _reports = _stream_stub(monkeypatch, tmp_path)
    monkeypatch.setattr(
        cli.post_apply,
        "run",
        lambda *_args, **_options: cli.post_apply.PostApply(False, (stages.JELLYFIN,)),
    )
    assert cli.main(_invocation()) == 1
    err = capsys.readouterr().err.splitlines()
    assert err[-1].startswith("apply: error: post-apply: failed at Jellyfin, log: ")
    assert err[-1].count("Jellyfin") == 1
    assert ";" not in err[-1]


def test_a_post_apply_failure_names_the_step_display_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A failed step identity reports its display name in the final error line."""
    _root, _logs, _reports = _stream_stub(monkeypatch, tmp_path)
    monkeypatch.setattr(
        cli.post_apply,
        "run",
        lambda *_args, **_options: cli.post_apply.PostApply(
            False, (Identity("new-step", "new step"),)
        ),
    )
    assert cli.main(_invocation()) == 1
    err = capsys.readouterr().err.splitlines()
    assert "post-apply: failed at new step, log: " in err[-1]


def test_the_summary_names_a_failed_gc_step_rather_than_the_gc_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A failed GC step is named in the final error line instead of the GC command."""
    _root, _logs, _reports = _stream_stub(monkeypatch, tmp_path)
    failed = next(
        step.identity
        for step in gc_steps.APPLY_GC_STEPS
        if step.identity.id == "tool-caches"
    )
    monkeypatch.setattr(
        cli.post_apply,
        "run",
        lambda *_args, **_options: cli.post_apply.PostApply(False, (failed,)),
    )
    assert cli.main(_invocation()) == 1
    err = capsys.readouterr().err.splitlines()
    assert "post-apply: failed at tool caches, log: " in err[-1]
    assert "post-apply: failed at GC" not in err[-1]


def test_the_log_path_is_announced_before_the_first_phase_and_after_the_last(
    empty_history: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The full log path is printed before the first rule and again after the last result."""
    root = empty_history.parent / "repo"
    _stub_darwin(monkeypatch, root, empty_history)
    assert cli.main(_invocation()) == 0
    out = capsys.readouterr().out
    lines = out.splitlines()
    log = next((empty_history / "logs").glob("apply-*.log"))
    opening = lines.index(f"apply: writing the full log to {log}")
    first_rule = lines.index(f"{'━' * 34} pre-apply {'━' * 35}")
    last_result = max(
        index for index, line in enumerate(lines) if line.startswith(("✓ ", "✗ "))
    )
    closing = lines.index(f"apply: full log at {log}")
    assert opening < first_rule
    assert last_result < closing
    assert lines[-1].startswith("apply: done in ")
    assert lines[-1].endswith(f"full log: {log}")
    assert out.count(str(log)) == 3


def test_the_failure_summary_names_every_failed_post_apply_step_and_the_log(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Two failed post-apply steps are named in order in the one final error line."""
    _root, logs, _reports = _stream_stub(monkeypatch, tmp_path)
    monkeypatch.setattr(
        cli.post_apply,
        "run",
        lambda *_args, **_options: cli.post_apply.PostApply(
            False, (stages.JELLYFIN, stages.VM)
        ),
    )
    assert cli.main(_invocation()) == 1
    captured = capsys.readouterr()
    log = next(logs.glob("apply-*.log"))
    errors = [
        line for line in captured.err.splitlines() if line.startswith("apply: error:")
    ]
    assert len(errors) == 1
    summary = errors[0]
    assert "post-apply: failed at Jellyfin, VM, log: " in summary
    assert summary.endswith(str(log))
    assert summary.count(str(log)) == 1
    assert "✓ manual done in " in captured.out
    assert "apply: full log at" not in captured.out


def test_verbose_accepts_every_phase_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """--verbose accepts the four apply phase ids together."""
    _stream_stub(monkeypatch, tmp_path)
    assert cli.main(_invocation("--verbose=pre-apply,apply,post-apply,manual")) == 0
    captured = capsys.readouterr()
    assert "apply: preflight-child" in captured.out
    assert "apply: rebuild-child" in captured.out


def test_install_repo_root_runs_once_per_apply(
    empty_history: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The repository root record is written in pre-apply and not again in post-apply."""
    root = empty_history.parent / "repo"
    order, _delivered = _stub_darwin(monkeypatch, root, empty_history)
    assert cli.main(_invocation()) == 0
    assert order.count("repo-root") == 1
    assert order.index("repo-root") < order.index("rebuild")


"""The 80-column rule that opens the manual phase."""
_MANUAL_RULE = f"{'━' * 36} manual {'━' * 36}"


def _write_manual(root: Path, body: str = "manual body\n") -> None:
    """Write the macOS host manual into the temporary checkout."""
    manual = root / "src" / "nucleus_macos" / "host" / "MANUAL.md"
    manual.parent.mkdir(parents=True, exist_ok=True)
    manual.write_text(body, encoding="utf-8")


def test_the_manual_phase_is_the_fourth_top_level_phase(
    empty_history: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The four phases run in order, with the manual step and the final line last."""
    root = empty_history.parent / "repo"
    _stub_darwin(monkeypatch, root, empty_history)
    _write_manual(root)
    assert cli.main(_invocation()) == 0
    out = capsys.readouterr().out
    pre_apply = out.index("pre-apply: checking pre-flight prerequisites...")
    apply = out.index("apply: switching host configuration...")
    post_apply = out.index("post-apply: syncing models, Jellyfin, VMs, and caches")
    post_apply_done = out.index("✓ post-apply done in ")
    manual_rule = out.index(f"{_MANUAL_RULE}\n")
    manual_start = out.index("manual: reading the host manual")
    manual_body = out.index("manual body")
    manual_steps = out.index("✓ manual steps done in ")
    manual_done = out.index("✓ manual done in ")
    final_line = out.splitlines()[-1]
    final = out.index(final_line)
    assert (
        pre_apply
        < apply
        < post_apply
        < post_apply_done
        < manual_rule
        < manual_start
        < manual_body
        < manual_steps
        < manual_done
        < final
    )
    assert final_line.startswith("apply: done in ")
    assert "manual: steps apply cannot run" not in out


def test_a_post_apply_step_failure_closes_before_manual_and_summarizes_after(
    empty_history: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A failed post-apply closes done before the manual phase, then the summary."""
    root = empty_history.parent / "repo"
    _stub_darwin(monkeypatch, root, empty_history)
    _write_manual(root)
    monkeypatch.setattr(
        cli.post_apply,
        "run",
        lambda *_args, **_options: cli.post_apply.PostApply(False, (stages.JELLYFIN,)),
    )
    sink = io.StringIO()
    monkeypatch.setattr(sys, "stdout", sink)
    monkeypatch.setattr(sys, "stderr", sink)
    assert cli.main(_invocation()) == 1
    written = sink.getvalue()
    manual_rule = written.index(f"{_MANUAL_RULE}\n")
    manual_steps = written.index("✓ manual steps done in ")
    manual_done = written.index("✓ manual done in ")
    summary = written.index("apply: error: post-apply: failed at Jellyfin, log: ")
    assert written.index("✓ post-apply done in ") < manual_rule
    assert manual_rule < manual_steps < manual_done < summary
    assert "✗ post-apply" not in written


def test_a_manual_phase_exception_does_not_mask_a_recorded_post_apply_failure(
    empty_history: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A manual exception yields to the recorded post-apply failure and stage."""
    root = empty_history.parent / "repo"
    _stub_darwin(monkeypatch, root, empty_history)
    _write_manual(root)
    monkeypatch.setattr(
        cli.post_apply,
        "run",
        lambda *_args, **_options: cli.post_apply.PostApply(False, (stages.JELLYFIN,)),
    )

    def fail_manual(*_args: object, **_options: object) -> None:
        """Fail the manual print the way an unreadable manual does."""
        raise OSError(5, "manual unavailable")

    monkeypatch.setattr(cli.post_apply, "manual", fail_manual)
    sink = io.StringIO()
    monkeypatch.setattr(sys, "stdout", sink)
    monkeypatch.setattr(sys, "stderr", sink)
    assert cli.main(_invocation()) == 1
    written = sink.getvalue()
    assert "apply: error: post-apply: failed at Jellyfin, log: " in written
    assert "manual unavailable" not in written


def test_a_manual_only_failure_reports_the_manual_phase(
    empty_history: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A manual failure with post-apply success reports the manual phase."""
    root = empty_history.parent / "repo"
    _stub_darwin(monkeypatch, root, empty_history)
    _write_manual(root)

    def fail_manual(*_args: object, **_options: object) -> None:
        """Fail the manual print the way an unreadable manual does."""
        raise OSError(5, "manual unavailable")

    monkeypatch.setattr(cli.post_apply, "manual", fail_manual)
    sink = io.StringIO()
    monkeypatch.setattr(sys, "stdout", sink)
    monkeypatch.setattr(sys, "stderr", sink)
    assert cli.main(_invocation()) == 1
    written = sink.getvalue()
    assert (
        "apply: error: manual: OSError: [Errno 5] manual unavailable, log: " in written
    )
    assert "apply: error: post-apply:" not in written


def test_the_manual_phase_contains_exactly_one_manual_step(
    empty_history: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The manual phase frames the manual body in one manual steps step."""
    root = empty_history.parent / "repo"
    _stub_darwin(monkeypatch, root, empty_history)
    _write_manual(root)
    entered: list[str] = []
    original = frames.Step.__init__

    def record(
        self: frames.Step,
        identity: Identity,
        progress: Progress | None = None,
        *,
        suppress: bool = False,
    ) -> None:
        """Record each step identity the frames enter."""
        entered.append(identity.id)
        original(self, identity, progress, suppress=suppress)

    monkeypatch.setattr(frames.Step, "__init__", record)
    assert cli.main(_invocation()) == 0
    assert entered.count(stages.MANUAL_STEPS.id) == 1
    assert entered[-1] == stages.MANUAL_STEPS.id
    out = capsys.readouterr().out
    assert out.index(f"{_MANUAL_RULE}\n") < out.index("✓ manual steps done in ")
    assert out.index("✓ manual steps done in ") < out.index("✓ manual done in ")


@pytest.mark.parametrize("body", (None, ""), ids=("missing", "empty"))
def test_a_missing_or_empty_manual_still_closes_the_manual_step_done(
    body: str | None,
    empty_history: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An absent or empty manual still frames and closes the manual step done."""
    root = empty_history.parent / "repo"
    _stub_darwin(monkeypatch, root, empty_history)
    if body is not None:
        _write_manual(root, body)
    assert cli.main(_invocation()) == 0
    out = capsys.readouterr().out
    assert "manual: reading the host manual" in out
    assert "✓ manual steps done in " in out
    assert "✓ manual done in " in out
    assert "manual body" not in out


def test_the_verbose_traceback_goes_through_the_shared_writer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The verbose traceback reaches the console through the encoding-safe writer."""
    _stream_stub(monkeypatch, tmp_path, unexpected=True)
    written: list[str] = []
    original = output.write_text

    def record(stream_sink: TextIO, text: str) -> None:
        """Record the text and write it through the real shared writer."""
        written.append(text)
        original(stream_sink, text)

    monkeypatch.setattr(cli.output, "write_text", record)
    assert cli.main(_invocation("--verbose=pre-apply")) == 1
    assert any("Traceback" in text for text in written)
    assert "Traceback" in capsys.readouterr().err


def test_rebuild_failure_reports_command_status_tail_and_log_without_empty_detail(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A rebuild failure names the command, status, hidden tail, and log once."""
    _root, _logs, reports = _stream_stub(monkeypatch, tmp_path)
    completed = process.Completed(
        argv=("darwin-rebuild", "switch", "--flake", "MacBook"),
        returncode=7,
        stdout="",
        stderr="rebuild stderr tail\n",
    )

    def failing_rebuild(*args: object, **options: object) -> None:
        """Fail the rebuild command the way a real child does."""
        del args, options
        raise process.CommandFailed(completed)

    monkeypatch.setattr(cli.rebuild, "rebuild", failing_rebuild)
    assert cli.main(_invocation()) == 1
    err = capsys.readouterr().err
    report = reports[0]
    assert isinstance(report, stream.Report)
    log = _report_log(report)
    error_lines = [
        line for line in err.splitlines() if line.startswith("apply: error:")
    ]
    assert len(error_lines) == 1
    summary = error_lines[0]
    assert (
        "apply: darwin-rebuild switch --flake MacBook failed with exit status 7"
        in summary
    )
    assert summary.count("failed with exit status 7") == 1
    assert "exited with status" not in summary
    assert summary.count(f"log: {log}") == 1
    assert err.count(str(log)) == 1
    assert ": ;" not in err
    assert "rebuild stderr tail" not in summary
    assert err.count("apply: rebuild stderr tail") == 1
    assert "apply: see the full log for details" in err
    content = log.read_text(encoding="utf-8")
    assert content.count(summary) == 1
    assert "exited with status" not in content


def test_hidden_failure_tail_keeps_last_twenty_lines(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A hidden failure reports command, status, last 20 lines, and log path."""
    _root, _logs, reports = _stream_stub(monkeypatch, tmp_path)

    def failing_child(
        _root: Path,
        *,
        enabled: bool,
        store_audit: bool,
        min_free_bytes: str,
        prefix: tuple[str, ...] = (),
        report: stream.Report | None = None,
        stage: str = "pre-apply",
        progress: object = None,
    ) -> None:
        """Run a hidden child that prints 25 lines and exits non-zero."""
        del enabled, store_audit, min_free_bytes, prefix, progress
        reports.append(report)
        lines = [f"line-{index:02d}" for index in range(25)]
        script = (
            "import sys; "
            + "; ".join(f"print({line!r})" for line in lines)
            + "; sys.exit(3)"
        )
        stream.run(
            (sys.executable, "-c", script),
            display=stream.Display.LIVE,
            label="apply",
            check=True,
            report=report,
            stage=stage,
        )

    monkeypatch.setattr(cli.rebuild, "run_health_check", failing_child)
    assert cli.main(_invocation()) == 1
    err = capsys.readouterr().err
    report = reports[0]
    assert isinstance(report, stream.Report)
    log = _report_log(report)
    summary = next(
        line for line in err.splitlines() if line.startswith("apply: error:")
    )
    assert str(sys.executable) in summary
    assert "failed with exit status 3" in summary
    assert summary.count(f"log: {log}") == 1
    assert err.count(str(log)) == 1
    tail_lines = [line for line in err.splitlines() if line.startswith("apply: line-")]
    assert tail_lines == [f"apply: line-{index:02d}" for index in range(5, 25)]
    assert "apply: line-04" not in err
    assert "apply: see the full log for details" in err


def test_hidden_failure_tail_respects_the_4096_byte_bound(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A hidden failure tail longer than 4096 bytes keeps only its last bytes."""
    _root, _logs, reports = _stream_stub(monkeypatch, tmp_path)

    def failing_child(
        _root: Path,
        *,
        enabled: bool,
        store_audit: bool,
        min_free_bytes: str,
        prefix: tuple[str, ...] = (),
        report: stream.Report | None = None,
        stage: str = "pre-apply",
        progress: object = None,
    ) -> None:
        """Run a hidden child that prints one 5000-character line."""
        del enabled, store_audit, min_free_bytes, prefix, progress
        reports.append(report)
        script = "import sys; sys.stdout.write('x' * 5000 + '\\n'); sys.exit(4)"
        stream.run(
            (sys.executable, "-c", script),
            display=stream.Display.LIVE,
            label="apply",
            check=True,
            report=report,
            stage=stage,
        )

    monkeypatch.setattr(cli.rebuild, "run_health_check", failing_child)
    assert cli.main(_invocation()) == 1
    err = capsys.readouterr().err
    report = reports[0]
    assert isinstance(report, stream.Report)
    log = _report_log(report)
    summary = next(
        line for line in err.splitlines() if line.startswith("apply: error:")
    )
    assert "failed with exit status 4" in summary
    assert summary.count(f"log: {log}") == 1
    assert err.count(str(log)) == 1
    tail_lines = [
        line
        for line in err.splitlines()
        if line.startswith("apply: ") and set(line.removeprefix("apply: ")) == {"x"}
    ]
    assert tail_lines == ["apply: " + "x" * 4096]


def test_unexpected_exception_is_one_error_without_a_traceback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An unseen exception returns 1 with one error line and no traceback."""
    _stream_stub(monkeypatch, tmp_path, unexpected=True)
    assert cli.main(_invocation()) == 1
    captured = capsys.readouterr()
    assert "Traceback" not in captured.err
    assert "RuntimeError: surprise" in captured.err
    assert captured.err.rstrip().endswith(".log") or "log: " in captured.err


def test_unexpected_exception_adds_a_prefixed_traceback_only_when_verbose(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A verbose stage writes prefixed Traceback lines before the failure line."""
    _stream_stub(monkeypatch, tmp_path, unexpected=True)
    assert cli.main(_invocation("--verbose=pre-apply")) == 1
    err = capsys.readouterr().err
    assert "Traceback" in err
    assert "apply: Traceback" in err
    assert err.index("Traceback") < err.rindex("apply: error:")


"""Return the module name one test source file carries under the source root."""


def _test_module_name(path: pathlib.Path, root: pathlib.Path) -> str:
    """Return ``path``'s dotted module name relative to ``root``."""
    relative = path.relative_to(root)
    parts = relative.parent if path.name == "__init__.py" else relative.with_suffix("")
    return ".".join(parts.parts)


"""One parsed source module: its imports, functions, classes, and AST."""


class _TestModule:
    """The facts the apply reachability guard reads from one source file."""

    def __init__(self, path: pathlib.Path, name: str) -> None:
        """Parse ``path`` and index its top-level definitions and imports."""
        self.path = path
        self.name = name
        self.tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        self.functions: dict[str, ast.FunctionDef | ast.AsyncFunctionDef] = {}
        self.classes: dict[str, list[str]] = {}
        for node in self.tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                self.functions[node.name] = node
            elif isinstance(node, ast.ClassDef):
                methods = [
                    child for child in node.body if isinstance(child, ast.FunctionDef)
                ]
                self.classes[node.name] = [method.name for method in methods]
                for method in methods:
                    self.functions[f"{node.name}.{method.name}"] = method
        self.imports: dict[str, tuple[str, str | None]] = {}
        for node in self.tree.body:
            if isinstance(node, ast.Import):
                for alias in node.names:
                    self.imports[alias.asname or alias.name.split(".", 1)[0]] = (
                        alias.name,
                        None,
                    )
            elif isinstance(node, ast.ImportFrom):
                base = node.module or ""
                if node.level:
                    package = name.split(".")[:-1]
                    cut = len(package) - (node.level - 1)
                    base = ".".join(package[:cut] + ([base] if base else []))
                for alias in node.names:
                    self.imports[alias.asname or alias.name] = (base, alias.name)


"""Return the module's imported alias target as a function or class marker."""


def _test_resolve_parts(
    modules: Mapping[str, _TestModule], current: _TestModule, parts: Sequence[str]
) -> tuple[str, str] | None:
    """Resolve one name or attribute chain to ``(kind, key)`` or none."""
    if not parts:
        return None
    first = parts[0]
    if len(parts) == 1 and first in current.functions:
        return ("function", f"{current.name}:{first}")
    if len(parts) == 1 and first in current.classes:
        return ("class", f"{current.name}:{first}")
    alias = current.imports.get(first)
    if alias is None:
        return None
    base, imported = alias
    module_name: str | None = None
    rest = list(parts[1:])
    if imported is None:
        module_name = base
    elif f"{base}.{imported}" in modules:
        module_name = f"{base}.{imported}"
    else:
        target = modules.get(base)
        if target is None:
            return None
        if len(parts) == 1 and imported in target.functions:
            return ("function", f"{base}:{imported}")
        if len(parts) == 1 and imported in target.classes:
            return ("class", f"{base}:{imported}")
        return None
    if module_name not in modules:
        return None
    target = modules[module_name]
    while rest and f"{module_name}.{rest[0]}" in modules:
        module_name = f"{module_name}.{rest[0]}"
        rest = rest[1:]
        target = modules[module_name]
    if len(rest) == 1 and rest[0] in target.functions:
        return ("function", f"{module_name}:{rest[0]}")
    if len(rest) == 1 and rest[0] in target.classes:
        return ("class", f"{module_name}:{rest[0]}")
    return None


"""Return the resolution of one call target expression."""


def _test_resolve_call(
    modules: Mapping[str, _TestModule], current: _TestModule, func: ast.expr
) -> tuple[str, str] | None:
    """Resolve a call target to a function node or class marker."""
    parts: list[str] = []
    cursor = func
    while isinstance(cursor, ast.Attribute):
        parts.append(cursor.attr)
        cursor = cursor.value
    if not isinstance(cursor, ast.Name):
        return None
    parts.append(cursor.id)
    parts.reverse()
    return _test_resolve_parts(modules, current, parts)


"""Return the function node keys one AST node calls."""


def _test_called_nodes(
    node: ast.AST,
    modules: Mapping[str, _TestModule],
    current: _TestModule,
    edges: dict[str, set[str]],
) -> None:
    """Record every statically resolved call in ``node``."""
    for child in ast.walk(node):
        if not isinstance(child, ast.Call):
            continue
        resolved = _test_resolve_call(modules, current, child.func)
        if resolved is None:
            continue
        kind, key = resolved
        if kind == "function":
            edges[key].add(key)
            # replaced by caller below through explicit edge assembly
        elif kind == "class":
            module_name, class_name = key.split(":", 1)
            for method in modules[module_name].classes.get(class_name, ()):
                edges[key].add(f"{module_name}:{class_name}.{method}")


"""Build the apply call graph and return the reachable function node set."""


def _test_apply_reachable_nodes(
    modules: Mapping[str, _TestModule],
) -> tuple[set[str], dict[str, set[str]]]:
    """Return the reachable functions and their call edges from apply roots."""
    edges: dict[str, set[str]] = {
        f"{module.name}:{name}": set()
        for module in modules.values()
        for name in module.functions
    }
    for module in modules.values():
        for name, function in module.functions.items():
            node = f"{module.name}:{name}"
            statements: list[ast.AST] = list(function.body)
            for default in (
                *function.args.defaults,
                *function.args.kw_defaults,
            ):
                if default is not None:
                    statements.append(default)
            for statement in statements:
                for child in ast.walk(statement):
                    if isinstance(child, ast.Call):
                        resolved = _test_resolve_call(modules, module, child.func)
                    elif isinstance(child, (ast.Name, ast.Attribute)) and isinstance(
                        child.ctx, ast.Load
                    ):
                        resolved = _test_resolve_call(modules, module, child)
                    else:
                        continue
                    if resolved is None:
                        continue
                    kind, key = resolved
                    if kind == "function":
                        edges[node].add(key)
                    else:
                        target_mod, class_name = key.split(":", 1)
                        edges[node].update(
                            f"{target_mod}:{class_name}.{method}"
                            for method in modules[target_mod].classes.get(
                                class_name, ()
                            )
                        )
    service_entries = modules.get("nucleus_windows.service_entries")
    if service_entries is not None:
        run_node = "nucleus_windows.service_entries:run"
        for node in service_entries.tree.body:
            if not isinstance(node, ast.Assign):
                continue
            names = [
                target.id for target in node.targets if isinstance(target, ast.Name)
            ]
            if "_ENTRY_POINTS" not in names:
                continue
            if not isinstance(node.value, ast.Dict):
                continue
            for value in node.value.values:
                if isinstance(value, ast.Name):
                    child = f"nucleus_windows.service_entries:{value.id}"
                    if child in edges:
                        edges[run_node].add(child)
    for module_name in (
        "nucleus_integrations.autostart",
        "nucleus_integrations.menu_bar",
    ):
        module = modules.get(module_name)
        if module is None:
            continue
        all_nodes = {f"{module_name}:{name}" for name in module.functions}
        for entry in ("run", "main"):
            key = f"{module_name}:{entry}"
            if key in edges:
                edges[key].update(all_nodes)
    roots = {
        "nucleus_apply.cli:main",
        "nucleus_apply.cli:_apply",
        "nucleus_apply.cli:_health_check",
        "nucleus_apply.preflight:ensure_not_root",
        "nucleus_windows.apply:main",
        "nucleus_windows.apply:_apply",
        "nucleus_macos.build_ntfs3g:run",
    }
    reachable: set[str] = set()
    pending = list(roots)
    while pending:
        node = pending.pop()
        if node in reachable or node not in edges:
            continue
        reachable.add(node)
        pending.extend(edges[node])
    return reachable, edges


"""Return the function-definition nodes of one module as an AST list."""


def _test_function_nodes(tree: ast.AST) -> list[ast.FunctionDef | ast.AsyncFunctionDef]:
    """Return every function and method definition in ``tree``."""
    return [
        node
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    ]


"""Return whether one function has a binding named ``report``."""


def _test_has_binding(
    function: ast.FunctionDef | ast.AsyncFunctionDef, name: str
) -> bool:
    """Return whether ``function`` binds a parameter, assignment, or import ``name``."""
    arguments = {
        argument.arg for argument in (*function.args.args, *function.args.kwonlyargs)
    }
    if name in arguments:
        return True
    for node in ast.walk(function):
        if (
            isinstance(node, ast.Name)
            and node.id == name
            and isinstance(node.ctx, ast.Store)
        ):
            return True
    return False


"""Return whether one expression is the local ``report`` name."""


def _test_report_reference(expr: ast.expr) -> bool:
    """Return whether ``expr`` names a threaded or state-held report binding."""
    if isinstance(expr, ast.Name):
        return expr.id == "report"
    return (
        isinstance(expr, ast.Attribute)
        and expr.attr == "report"
        and isinstance(expr.value, ast.Name)
        and expr.value.id in {"self", "state"}
    )


"""Return one stream.run call's stage keyword validity."""


_TEST_ALLOWED_STAGES = frozenset({"pre-apply", "apply", "post-apply", "health"})

"""Call edges whose callee creates or owns the report instead of receiving one."""
_TEST_EDGE_ALLOWLIST = {
    ("nucleus_apply.cli:main", "nucleus_apply.cli:_dispatch"): (
        "entry dispatch creates the report from parsed subcommand options"
    ),
    ("nucleus_apply.cli:_dispatch", "nucleus_apply.cli:_health_check"): (
        "health-check creates its health report"
    ),
    ("nucleus_apply.cli:_dispatch", "nucleus_apply.cli:_apply"): (
        "apply creates its apply report"
    ),
    ("nucleus_apply.cli:_dispatch", "nucleus_apply.cli:_audit_store"): (
        "audit-store has no stream.run child path"
    ),
    ("nucleus_apply.cli:_dispatch", "nucleus_apply.cli:_record"): (
        "history record has no stream.run child path"
    ),
    ("nucleus_windows.apply:main", "nucleus_windows.apply:_apply"): (
        "Windows apply creates its report after parsing options"
    ),
    ("nucleus_apply.cli:main", "nucleus_apply.diagnostics:run"): (
        "standalone diagnostics collector runs before preflight with no RunLog"
    ),
    ("nucleus_apply.cli:_record", "nucleus_apply.history:record"): (
        "standalone record subcommand owns no apply RunLog or report"
    ),
}

"""Dynamic dispatch sites whose target is constrained and explicitly modeled."""
_TEST_DYNAMIC_ALLOWLIST = {
    ("nucleus_macos.cli", "main", "import_module"): (
        "internal step dispatcher with module constrained to nucleus_macos.<step>"
    ),
    ("nucleus_windows.user_state", "_import_windows", "import_module"): (
        "fixed winreg platform module import"
    ),
    ("nucleus_logs.store", "_msvcrt_locking", "import_module"): (
        "Windows-only msvcrt locking import in the shared append lock"
    ),
    ("nucleus.core.post_activation", "_source_root", "import_module"): (
        "host package the caller names as a literal, resolved to its parent dir"
    ),
}


def _test_stage_identity_id(expr: ast.expr) -> bool:
    """Return whether ``expr`` reads the id of an apply stage identity constant."""
    return (
        isinstance(expr, ast.Attribute)
        and expr.attr == "id"
        and isinstance(expr.value, ast.Attribute)
        and isinstance(expr.value.value, ast.Name)
        and expr.value.value.id == "stages"
    )


def _test_stage_valid(
    call: ast.Call, function: ast.FunctionDef | ast.AsyncFunctionDef
) -> bool:
    """Return whether ``call`` passes a valid stage argument."""
    value = next(
        (keyword.value for keyword in call.keywords if keyword.arg == "stage"), None
    )
    if value is None:
        return False
    if isinstance(value, ast.Name):
        return value.id == "stage" and _test_has_binding(function, "stage")
    if _test_stage_identity_id(value):
        return True
    return (
        isinstance(value, ast.Constant)
        and isinstance(value.value, str)
        and value.value in _TEST_ALLOWED_STAGES
    )


"""Return the stream.run call offenders in one module."""


def _test_stream_offenders(
    modules: Mapping[str, _TestModule],
    reachable: set[str],
) -> tuple[list[str], int]:
    """Return offending reachable calls and the count of checked stream.run calls."""
    offenders: list[str] = []
    checked = 0
    for key in sorted(reachable):
        module_name, function_name = key.split(":", 1)
        module = modules[module_name]
        function = module.functions.get(function_name)
        if function is None:
            continue
        for child in ast.walk(function):
            if not isinstance(child, ast.Call):
                continue
            func = child.func
            if not (
                isinstance(func, ast.Attribute)
                and func.attr == "run"
                and isinstance(func.value, ast.Name)
                and func.value.id == "stream"
            ):
                continue
            checked += 1
            keywords = {keyword.arg: keyword.value for keyword in child.keywords}
            report_value = keywords.get("report")
            reasons: list[str] = []
            if "stage" not in keywords or not _test_stage_valid(child, function):
                reasons.append("missing/invalid stage")
            if report_value is None or not _test_report_reference(report_value):
                reasons.append("report is not a threaded report reference")
            if not _test_has_binding(function, "report"):
                reasons.append("enclosing function has no report binding")
            if reasons:
                offenders.append(
                    f"{module.path}:{child.lineno} ({function.name}): "
                    + ", ".join(reasons)
                )
    return offenders, checked


"""Return call-edge offenders that fail to thread report and stage."""


def _test_has_parameter(
    function: ast.FunctionDef | ast.AsyncFunctionDef, name: str
) -> bool:
    """Return whether ``function`` declares a parameter named ``name``."""
    arguments = (*function.args.args, *function.args.kwonlyargs)
    return any(argument.arg == name for argument in arguments)


def _test_dynamic_offenders(
    modules: Mapping[str, _TestModule], reachable: set[str]
) -> tuple[list[str], set[tuple[str, str, str]]]:
    """Return unmodeled dynamic calls and every reachable dynamic site seen."""
    offenders: list[str] = []
    observed: set[tuple[str, str, str]] = set()
    for key in sorted(reachable):
        module_name, function_name = key.split(":", 1)
        module = modules[module_name]
        function = module.functions.get(function_name)
        if function is None:
            continue
        for child in ast.walk(function):
            if not isinstance(child, ast.Call):
                continue
            target = child.func
            dynamic = False
            name = ""
            if isinstance(target, ast.Name):
                name = target.id
                dynamic = name in {"__import__", "_invoke"}
            elif isinstance(target, ast.Attribute):
                name = target.attr
                dynamic = name in {"import_module", "__import__", "_invoke"}
            if dynamic:
                site = (module_name, function_name, name)
                observed.add(site)
                if site not in _TEST_DYNAMIC_ALLOWLIST:
                    offenders.append(
                        f"{module.path}:{child.lineno} ({function_name}): "
                        f"unmodeled dynamic target {name}"
                    )
    return offenders, observed


def _test_edge_offenders(
    modules: Mapping[str, _TestModule],
    reachable: set[str],
    edges: Mapping[str, set[str]],
) -> list[str]:
    """Return calls from reachable functions that omit report or stage downstream."""
    stream_nodes: set[str] = set()
    for key in reachable:
        module_name, function_name = key.split(":", 1)
        module = modules[module_name]
        function = module.functions.get(function_name)
        if function is None:
            continue
        for child in ast.walk(function):
            if (
                isinstance(child, ast.Call)
                and isinstance(child.func, ast.Attribute)
                and child.func.attr == "run"
                and isinstance(child.func.value, ast.Name)
                and child.func.value.id == "stream"
            ):
                stream_nodes.add(key)
    sensitive = set(stream_nodes)
    changed = True
    while changed:
        changed = False
        for key in reachable:
            if key in sensitive:
                continue
            if any(child in sensitive for child in edges.get(key, ())):
                sensitive.add(key)
                changed = True
    offenders: list[str] = []
    for key in sorted(reachable):
        if key not in sensitive:
            continue
        module_name, function_name = key.split(":", 1)
        module = modules[module_name]
        function = module.functions.get(function_name)
        if function is None:
            continue
        for child in ast.walk(function):
            if not isinstance(child, ast.Call):
                continue
            resolved = _test_resolve_call(modules, module, child.func)
            if resolved is None or resolved[0] != "function":
                continue
            callee = resolved[1]
            if callee not in sensitive or callee == key:
                continue
            if (key, callee) in _TEST_EDGE_ALLOWLIST:
                continue
            keywords = {keyword.arg: keyword.value for keyword in child.keywords}
            missing = [name for name in ("report", "stage") if name not in keywords]
            if missing:
                offenders.append(
                    f"{module.path}:{child.lineno} ({function_name} -> {callee}): "
                    f"missing {', '.join(missing)}"
                )
            reasons: list[str] = []
            report_value = keywords.get("report")
            if report_value is None or not _test_report_reference(report_value):
                reasons.append("report is not a threaded report reference")
            if "stage" in keywords and not _test_stage_valid(child, function):
                reasons.append("stage is not a bound or allowed stage value")
            callee_name, callee_function_name = callee.split(":", 1)
            callee_function = modules[callee_name].functions.get(callee_function_name)
            if callee_function is not None:
                if not _test_has_parameter(callee_function, "report"):
                    reasons.append("callee lacks report parameter")
                if not _test_has_parameter(callee_function, "stage"):
                    reasons.append("callee lacks stage parameter")
            if reasons:
                offenders.append(
                    f"{module.path}:{child.lineno} ({function_name} -> {callee}): "
                    + ", ".join(reasons)
                )
    return offenders


def test_apply_reachable_stream_calls_thread_report_and_stage() -> None:
    """Every apply-reachable stream.run threads report and stage from the entry."""
    repo = Path(__file__).resolve().parents[3]
    source_root = repo / "src"
    modules: dict[str, _TestModule] = {}
    for package in sorted(source_root.iterdir()):
        if not package.is_dir() or not package.name.startswith("nucleus"):
            continue
        for path in sorted(package.rglob("*.py")):
            name = _test_module_name(path, source_root)
            modules[name] = _TestModule(path, name)
    reachable, edges = _test_apply_reachable_nodes(modules)
    reachable_modules = {key.split(":", 1)[0] for key in reachable}
    required_modules = {
        "nucleus_apply.cli",
        "nucleus_apply.preflight",
        "nucleus_windows.apply",
        "nucleus_windows.service_entries",
        "nucleus_windows.setup_scoop",
        "nucleus_windows.system_services",
        "nucleus_windows.secrets.sync",
    }
    assert required_modules <= reachable_modules
    stream_offenders, checked = _test_stream_offenders(modules, reachable)
    edge_offenders = _test_edge_offenders(modules, reachable, edges)
    dynamic_offenders, dynamic_observed = _test_dynamic_offenders(modules, reachable)
    assert stream_offenders == []
    assert edge_offenders == []
    assert dynamic_offenders == []
    assert dynamic_observed == set(_TEST_DYNAMIC_ALLOWLIST)
    assert checked >= 100


def test_default_apply_keeps_the_root_id_child_line_out_of_both_sinks(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The preflight root check's id child reaches neither the console nor the log."""
    _root, _logs, reports = _stream_stub(monkeypatch, tmp_path)
    assert cli.main(_invocation()) == 0
    captured = capsys.readouterr()
    assert "env: " not in captured.err
    assert "env: " not in captured.out
    report = reports[0]
    assert isinstance(report, stream.Report)
    content = _report_log(report).read_text(encoding="utf-8")
    assert "env: " not in content


@pytest.mark.parametrize("check_failure", (True, False))
def test_hidden_failure_emits_one_summary_and_console_only_tail(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    check_failure: bool,
) -> None:
    """A hidden child failure emits one F1 summary and never duplicates its tail."""
    _root, _logs, reports = _stream_stub(monkeypatch, tmp_path)

    def failing_child(
        _root: Path,
        *,
        enabled: bool,
        store_audit: bool,
        min_free_bytes: str,
        prefix: tuple[str, ...] = (),
        report: stream.Report | None = None,
        stage: str = "pre-apply",
        progress: object = None,
    ) -> None:
        """Run a hidden child failure with check true or false."""
        del enabled, store_audit, min_free_bytes, prefix, progress
        reports.append(report)
        code = "import sys; print('line-one'); print('line-two', file=sys.stderr); sys.exit(3)"
        completed = stream.run(
            (sys.executable, "-c", code),
            display=stream.Display.LIVE,
            label="apply",
            check=check_failure,
            report=report,
            stage=stage,
        )
        if not check_failure and not completed.ok:
            raise process.CommandFailed(completed)

    monkeypatch.setattr(cli.rebuild, "run_health_check", failing_child)
    assert cli.main(_invocation()) == 1
    captured = capsys.readouterr()
    report = reports[0]
    assert isinstance(report, stream.Report)
    assert "hidden child failed with status" not in captured.err
    assert captured.err.count("failed with exit status 3") == 1
    assert "line-two" in captured.err
    assert captured.err.count("apply: line-two") == 1
    assert "apply: line-one" not in captured.err
    content = _report_log(report).read_text(encoding="utf-8")
    assert content.count("failed with exit status 3") == 1
    assert content.count("apply: line-one") == 1
    assert content.count("apply: line-two") == 1
    assert content.count("apply: line-two") == 1
    log = _report_log(report)
    assert f"log: {log}" in captured.err
    assert captured.err.count(str(log)) == 1
    assert "apply: see the full log for details" in captured.err


def test_internal_macos_missing_configure_is_one_f1_error_without_traceback(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An internal build failure reports one F1 error instead of a raw traceback."""

    def fail(argv: Sequence[str]) -> int:
        """Raise the concrete build error the missing configure produces."""
        if argv[:1] == ("ntfs3g",):
            raise build_ntfs3g.BuildError("no configure script found in source")
        return 0

    monkeypatch.setattr(cli.macos_cli, "main", fail)
    assert cli.main(_invocation("internal", "macos", "ntfs3g")) == 1
    err = capsys.readouterr().err
    assert "internal" in err
    assert "BuildError: no configure script found in source" in err
    assert "Traceback" not in err
    assert err.count("apply: error:") == 1


def test_health_check_prints_no_closing_line(
    empty_history: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A standalone health check ends without the apply closing line."""
    monkeypatch.setattr(cli.health, "run", lambda _root, **_options: None)
    monkeypatch.setattr(cli.env, "repository_root", lambda: Path("/repo"))
    monkeypatch.setattr(cli.env, "log_dir", lambda _root: empty_history / "logs")
    assert cli.main(_invocation("health-check")) == 0
    assert capsys.readouterr().out == ""


def test_audit_store_prints_no_closing_line(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The store audit subcommand ends without the apply closing line."""
    monkeypatch.setattr(cli.platform, "system", lambda: "Linux")
    monkeypatch.setattr(cli.env, "repository_root", lambda: Path("/repo"))
    monkeypatch.setattr(cli.store, "audit", lambda *_args, **_kwargs: None)
    assert cli._audit_store() == 0
    assert capsys.readouterr().out == ""


def test_apply_publishes_the_four_phases_in_order() -> None:
    """The apply roster is pre-apply, apply, post-apply, and manual."""
    assert tuple(phase.id for phase in stages.APPLY_PHASES) == (
        "pre-apply",
        "apply",
        "post-apply",
        "manual",
    )
    assert tuple(phase.name for phase in stages.APPLY_PHASES) == (
        "pre-apply",
        "apply",
        "post-apply",
        "manual",
    )


def test_every_step_has_a_unique_id_and_a_valid_display_name() -> None:
    """Every apply step carries a unique kebab id and one validated display name."""
    ids = [step.id for step in stages.APPLY_STEPS]
    assert len(ids) == len(set(ids))
    for step in stages.APPLY_STEPS:
        assert step.id == step.id.lower()
        assert ":" not in step.name and "(" not in step.name
        validate_name(step.name)


def test_the_phase_frame_prints_the_phase_name_and_elapsed(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The phase frame prints its display name on the start and result lines."""
    monkeypatch.setattr(frames.time, "monotonic", lambda: 10.0)
    with frames.Phase(stages.PRE_APPLY, "checking pre-flight prerequisites..."):
        pass
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == f"{'━' * 34} pre-apply {'━' * 35}"
    assert lines[1] == "pre-apply: checking pre-flight prerequisites..."
    assert lines[2] == "✓ pre-apply done in 0.0s"


def test_a_failed_phase_prints_a_cross_result(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A phase that raises prints the cross result with its elapsed time."""
    monkeypatch.setattr(frames.time, "monotonic", lambda: 10.0)
    with (
        pytest.raises(RuntimeError, match="boom"),
        frames.Phase(stages.APPLY, "rebuilding..."),
    ):
        raise RuntimeError("boom")
    lines = capsys.readouterr().out.splitlines()
    assert lines[-1] == "✗ apply failed after 0.0s"


def _draw_row(progress: Progress) -> None:
    """Draw one transient progress row on stderr through the shared renderer."""
    output.transient(
        sys.stderr,
        progress.label(),
        "building",
        elapsed=0.0,
        age=None,
        frame=0,
        paint=output.Palette(stdout_enabled=False, stderr_enabled=False),
        columns=80,
        glyphs=output.UTF8_GLYPHS,
    )


def test_the_stage_clears_its_row_on_normal_return(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A phase that returns erases its transient row before the result line."""
    monkeypatch.setattr(output, "_is_terminal", lambda _stream: True)
    monkeypatch.setattr(frames.time, "monotonic", lambda: 10.0)
    monkeypatch.setenv("NO_COLOR", "1")
    with frames.Phase(stages.APPLY, "rebuilding...") as progress:
        _draw_row(progress)
    captured = capsys.readouterr()
    assert captured.err.endswith("\r\x1b[K")
    assert "⠋ apply" in captured.err
    assert "⠋" not in captured.out
    assert captured.out.splitlines()[2] == "✓ apply done in 0.0s"


def test_the_stage_clears_its_row_when_the_body_raises(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An exception inside the phase still erases the transient row."""
    monkeypatch.setattr(output, "_is_terminal", lambda _stream: True)
    monkeypatch.setenv("NO_COLOR", "1")
    with (
        pytest.raises(RuntimeError, match="boom"),
        frames.Phase(stages.APPLY, "rebuilding...") as progress,
    ):
        _draw_row(progress)
        raise RuntimeError("boom")
    captured = capsys.readouterr()
    assert captured.err.endswith("\r\x1b[K")
    assert "⠋" not in captured.out
    assert len(captured.out.splitlines()) == 3
    assert captured.out.splitlines()[-1] == "✗ apply failed after 0.0s"


def test_the_stage_clears_its_row_on_operator_interrupt(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An interrupt inside the phase erases the transient row and propagates."""
    monkeypatch.setattr(output, "_is_terminal", lambda _stream: True)
    monkeypatch.setenv("NO_COLOR", "1")
    with (
        pytest.raises(KeyboardInterrupt),
        frames.Phase(stages.APPLY, "rebuilding...") as progress,
    ):
        _draw_row(progress)
        raise KeyboardInterrupt
    captured = capsys.readouterr()
    assert captured.err.endswith("\r\x1b[K")
    assert "⠋" not in captured.out
    assert len(captured.out.splitlines()) == 3
    assert captured.out.splitlines()[-1] == "✗ apply failed after 0.0s"


def test_the_verbose_error_lists_stage_display_names(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A bad phase selection names the valid phases by display name."""
    with pytest.raises(cli.ApplyError):
        cli._report((stages.FLAKE_INPUTS,), ("bogus",), None, ())
    err = capsys.readouterr().err
    assert "valid phases: flake inputs" in err
