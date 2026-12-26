"""Tests for the ``nucleus apply`` entry point: help text, flags, and exit codes."""

import io
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Self

import pytest

from nucleus import Invocation
from nucleus.core import stream
from nucleus.core.flags import COMMAND_FLAGS, FLAGS
from nucleus_apply import cli, history
from nucleus_integrations.console import IntegrationError

"""Public API of this test module (empty)."""
__all__ = ()

"""The usage text ``nucleus apply --help`` prints."""
_USAGE = """Usage: nucleus apply [subcommand] [options]

Subcommands:
  apply                     Apply the Nix configuration (default).
  record --result success|failure [--phase <name>]
                            Append one history record (used by the Windows apply).
  status [--history N] [--json]
                            Show apply history (read-only). Default: newest record.
                            --history N  show the N newest records, most recent first
                            --json       emit {"version":1,"entries":[...]}
  health-check [options]    Run pre-flight health checks.
                            --min-free-bytes <bytes>
                                                  minimum free bytes required on the filesystem holding the Nix store (default: 16000000000)
                            --secret-health|--no-secret-health
                                                  enable or disable secret decryption checks (default: on)
                            --log-health          enable log health checks
                            --store-audit|--no-store-audit
                                                  enable or disable the Nix store baseline report
                            -h, --help            show this help
  audit-store               Report Nix store baseline.
  diagnostics <output-file> [failure-message-file]
                            Collect the evidence for a failed apply into
                            <output-file>: the nix version and caching keys, the
                            effective config files, the failing derivation from
                            the captured message, the newest deriver from the
                            eval-cache database, the eval-cache listing, and the
                            process list. Reads nothing and changes nothing.

Apply options:
  --ai-sync|--no-ai-sync
  --replica-sync|--no-replica-sync
  --store-audit|--no-store-audit
  --health-check|--no-health-check
                            run or skip pre-rebuild/pre-build health checks (default: on)
  --min-free-bytes <bytes>
                            forward the minimum free-bytes threshold to apply-time health checks
  --target-user=<name>
  --username=<name>
  --vm-sync|--no-vm-sync
  --vm-setup|--no-vm-setup
  -h, --help                Show this help.
"""


def _invocation(*args: str) -> Invocation:
    """Return the invocation ``args`` after the ``apply`` command name."""
    return Invocation("apply", args, frozenset(), {})


def test_help_prints_the_caller_facing_text(capsys: pytest.CaptureFixture[str]) -> None:
    """``--help`` prints the usage text byte for byte and exits 0."""
    assert cli.main(_invocation("--help")) == 0
    assert capsys.readouterr().out == _USAGE


def test_help_text_matches_the_shared_resource(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The printed help equals both the module constant and usage.txt."""
    resource = Path(cli.__file__).with_name("usage.txt")
    expected = resource.read_text(encoding="utf-8").replace(
        "{min_free_bytes}", str(cli.space.minimum(cli.space.load()))
    )
    assert cli._USAGE == expected
    assert cli.main(_invocation("-h")) == 0
    assert capsys.readouterr().out == cli._USAGE


def test_unknown_flag_reports_an_error(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An unsupported argument reports one error line and exit status 1."""
    assert cli.main(_invocation("--nope")) == 1
    err = capsys.readouterr().err
    assert err.endswith("apply: error: unsupported argument '--nope'\n")


def test_subcommand_help_matches_the_apply_help(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``status --help`` and ``health-check --help`` print the same usage text."""
    assert cli.main(_invocation("status", "--help")) == 0
    assert capsys.readouterr().out == _USAGE
    assert cli.main(_invocation("health-check", "--help")) == 0
    assert capsys.readouterr().out == _USAGE


@pytest.mark.parametrize("name", sorted(COMMAND_FLAGS["apply"] - {"help"}))
def test_every_apply_flag_exists_in_the_shared_table(name: str) -> None:
    """Each flag the completion spec binds to ``apply`` is a table entry."""
    assert name in FLAGS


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
    for phase in ("preflight", "rebuild"):
        history.record("failure", phase, Path("/nonexistent"), "MacBook", "admin")
    assert cli.main(_invocation("status", "--history", "1")) == 0
    out = capsys.readouterr().out
    assert "phase: rebuild" in out
    assert "phase: preflight" not in out
    assert cli.main(_invocation("status", "--json", "--history=2")) == 0
    payload = capsys.readouterr().out
    assert payload.count('"phase":"rebuild"') == 1


def test_status_history_zero_prints_the_no_history_line(
    empty_history: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``--history 0`` selects no records and prints the no-history line."""
    history.record("failure", "rebuild", Path("/nonexistent"), "MacBook", "admin")
    assert cli.main(_invocation("status", "--history", "0")) == 0
    assert capsys.readouterr().out == "No apply history yet.\n"


@pytest.mark.parametrize(
    ("count", "expected"),
    (
        pytest.param(0, (), id="zero"),
        pytest.param(1, ("post-apply",), id="one"),
        pytest.param(2, ("post-apply", "rebuild"), id="less-than-length"),
        pytest.param(3, ("post-apply", "rebuild", "preflight"), id="equal-to-length"),
        pytest.param(
            5, ("post-apply", "rebuild", "preflight"), id="greater-than-length"
        ),
    ),
)
def test_status_history_bounds_output_to_the_available_records(
    count: int,
    expected: tuple[str, ...],
    empty_history: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``--history N`` returns ``min(N, len(entries))`` records in both views."""
    for phase in ("preflight", "rebuild", "post-apply"):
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
    history.record("failure", "preflight", Path("/nonexistent"), "MacBook", "admin")
    history.record("failure", "rebuild", Path("/nonexistent"), "MacBook", "admin")
    assert cli.main(_invocation(*args)) == 0
    out = capsys.readouterr().out
    assert "phase: rebuild" in out
    assert "phase: preflight" not in out


def test_the_newest_history_value_wins(
    empty_history: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The last ``--history`` value decides, so a trailing empty one is absent."""
    history.record("failure", "preflight", Path("/nonexistent"), "MacBook", "admin")
    history.record("failure", "rebuild", Path("/nonexistent"), "MacBook", "admin")
    assert cli.main(_invocation("status", "--history=1", "--history=")) == 0
    assert "phase: rebuild" in capsys.readouterr().out


def _stub_sudo(
    monkeypatch: pytest.MonkeyPatch, order: list[str], failure: str = ""
) -> None:
    """Replace the CLI sudo session with one recording its lifecycle in order."""

    class _Session:
        """A fake SudoSession recording start, verify, and stop."""

        def __init__(self, *, interactive: bool, interval: float = 55.0) -> None:
            """Keep the constructor contract without touching the host."""
            del interactive, interval

        @property
        def prefix(self) -> tuple[str, ...]:
            """Return the noninteractive prefix apply passes to privileged calls."""
            return ("sudo", "-n")

        def start(self) -> Self:
            """Record the start or raise the configured authentication failure."""
            if failure:
                raise cli.sudo.SudoAuthError(failure)
            order.append("sudo-start")
            return self

        def verify(self) -> None:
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
    _stub_sudo(monkeypatch, order)
    monkeypatch.setattr(
        cli.preflight, "install_host_keys", lambda r: order.append("keys")
    )
    monkeypatch.setattr(
        cli.rebuild, "run_health_check", lambda *a, **k: order.append("health")
    )
    monkeypatch.setattr(
        cli.rebuild, "pre_build", lambda *a, **k: order.append("pre-build")
    )
    monkeypatch.setattr(
        cli.rebuild, "pin_flake_inputs", lambda r: order.append("flake-inputs")
    )
    monkeypatch.setattr(cli.rebuild, "pin_devshell", lambda r: order.append("devshell"))
    monkeypatch.setattr(
        cli.preflight, "linux_builder", lambda r: order.append("builder") or False
    )
    monkeypatch.setattr(
        cli.rebuild, "install_repo_root", lambda r, h: order.append("repo-root")
    )
    monkeypatch.setattr(cli.gates, "clear", lambda r, h: order.append("clear") or ())
    monkeypatch.setattr(
        cli.rebuild,
        "rebuild",
        lambda *a, **k: order.append("rebuild"),
    )
    monkeypatch.setattr(cli.gates, "repair", lambda r, h, t: order.append("repair"))
    monkeypatch.setattr(cli.terminal, "run", lambda r: order.append("terminal"))
    monkeypatch.setattr(cli, "_prek_hooks", lambda r: order.append("prek"))
    monkeypatch.setattr(
        cli, "_caddy_trust", lambda _mode, _prefix: order.append("caddy")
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
        "repo-root",
        "terminal",
        "prek",
        "caddy",
        "post-apply",
        "sudo-stop",
    ]
    assert delivered == [
        {
            "ai_sync": True,
            "replica_sync": False,
            "vm_sync": True,
            "vm_setup": False,
            "manual_host": "MacBook",
        }
    ]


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
    assert delivered == [
        {
            "ai_sync": False,
            "replica_sync": True,
            "vm_sync": False,
            "vm_setup": True,
            "manual_host": "MacBook",
        }
    ]


def test_plain_linux_home_manager_starts_sudo_session(
    empty_history: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Standalone home-manager applies start one session before elevated post steps."""
    order: list[str] = []
    _stub_sudo(monkeypatch, order)
    monkeypatch.setattr(cli, "_pre_rebuild", lambda _run, _options: order.append("pre"))
    monkeypatch.setattr(
        cli.gates, "clear", lambda _root, _host: order.append("clear") or ()
    )
    monkeypatch.setattr(
        cli.rebuild, "switch", lambda *_args, **_kwargs: order.append("switch")
    )
    monkeypatch.setattr(
        cli.gates,
        "repair",
        lambda _root, _host, _cleared: order.append("repair"),
    )

    def fake_post(
        _run: object,
        _options: object,
        trust: str,
        host: str,
        prefix: tuple[str, ...],
    ) -> None:
        """Record the post-rebuild arguments without touching the host."""
        order.append(f"post:{trust}:{host}:{prefix}")

    monkeypatch.setattr(cli, "_post_rebuild", fake_post)
    monkeypatch.setattr(cli.platform, "system", lambda: "Linux")
    monkeypatch.setattr(cli, "_nixos", lambda: False)
    monkeypatch.setattr(
        cli.env, "repository_root", lambda: empty_history.parent / "repo"
    )
    monkeypatch.setattr(cli.env, "host_name", lambda: "NixOS")
    monkeypatch.setattr(cli.env, "user_root", lambda: empty_history)
    assert cli.main(_invocation("--target-user=admin")) == 0
    assert order == [
        "sudo-start",
        "pre",
        "clear",
        "switch",
        "repair",
        "sudo-verify",
        "post:user:NixOS:('sudo', '-n')",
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
    _stub_sudo(monkeypatch, order, failure="sudo authentication failed with status 1")
    monkeypatch.setattr(cli.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(cli.env, "repository_root", lambda: root)
    monkeypatch.setattr(cli.env, "host_name", lambda: "MacBook")
    assert cli.main(_invocation()) == 1
    assert order == []
    err = capsys.readouterr().err
    assert err.endswith("apply: error: sudo authentication failed with status 1\n")


def test_caddy_trust_receives_the_session_prefix(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The apply wrapper hands its active session prefix to caddy trust."""
    seen: list[tuple[tuple[str, ...], object]] = []

    def fake_run(argv: tuple[str, ...], **options: object) -> int:
        """Record the arguments and report success."""
        seen.append((tuple(argv), options["sudo_prefix"]))
        return 0

    monkeypatch.setattr(cli.caddy_trust, "run", fake_run)
    cli._caddy_trust("sudo", ("sudo", "-n"))
    assert seen == [(("sudo",), ("sudo", "-n"))]


def test_audit_store_uses_one_session_prefix_on_darwin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The Darwin audit-store run starts one session and passes its prefix."""
    order: list[str] = []
    _stub_sudo(monkeypatch, order)
    seen: list[tuple[Path, Sequence[str]]] = []

    def fake_audit(root: Path, *, sudo_prefix: Sequence[str]) -> None:
        """Record the audit root and prefix in the session lifecycle order."""
        seen.append((root, sudo_prefix))
        order.append("audit")

    monkeypatch.setattr(cli.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(cli.env, "repository_root", lambda: Path("/repo"))
    monkeypatch.setattr(cli.store, "audit", fake_audit)
    assert cli._audit_store() == 0
    assert seen == [(Path("/repo"), ("sudo", "-n"))]
    assert order == ["sudo-start", "audit", "sudo-stop"]


def test_audit_store_skips_the_session_on_non_darwin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A non-Darwin audit-store run passes an empty prefix without a session."""
    order: list[str] = []
    _stub_sudo(monkeypatch, order)
    seen: list[tuple[Path, Sequence[str]]] = []

    def fake_audit(root: Path, *, sudo_prefix: Sequence[str]) -> None:
        """Record the audit root and prefix in the session lifecycle order."""
        seen.append((root, sudo_prefix))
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
        failure="sudo authentication failed with status 1",
    )
    monkeypatch.setattr(cli.env, "repository_root", lambda: root)
    monkeypatch.setattr(cli.health.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(cli.health.shutil, "which", lambda name: "/bin/nix")
    monkeypatch.setattr(cli.health, "_check_disk_space", lambda *args, **options: None)
    monkeypatch.setattr(cli.health, "_check_connectivity", lambda: None)
    monkeypatch.setattr(cli.health, "_check_secret_health", lambda root: None)
    assert cli.main(_invocation("health-check", "--store-audit")) == 1
    assert order == []
    err = capsys.readouterr().err
    assert "Traceback" not in err
    assert err.endswith("apply: error: sudo authentication failed with status 1\n")


def test_an_integration_error_returns_status_one(
    empty_history: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An integration error already emitted its line and ends apply cleanly."""

    def fail(_invocation: Invocation) -> int:
        """Raise the error the integration boundary emits before escaping."""
        raise IntegrationError("bad registry")

    monkeypatch.setattr(cli, "_dispatch", fail)

    assert cli.main(_invocation("status")) == 1


def test_an_integration_error_during_phases_returns_status_one(
    empty_history: Path,
) -> None:
    """A phase integration failure returns 1 after the history finalizer runs."""
    run = cli._HistoryState(root=Path("/nonexistent"), host="MacBook", user="admin")

    def phases() -> None:
        """Raise one integration error inside the phase boundary."""
        raise IntegrationError("bad registry")

    assert cli._with_signals(run, phases) == 1
    entry = history.read_entries()[-1]
    assert entry["result"] == "failure"
    assert entry["phase"] == "preflight"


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
    assert entry["phase"] == "preflight"


@pytest.mark.parametrize(
    ("args", "message"),
    (
        (("status", "--history"), "status: --history requires a value\n"),
        (
            ("status", "--history", "two"),
            "status: --history requires a non-negative integer\n",
        ),
        (
            ("status", "--history", " "),
            "status: --history requires a non-negative integer\n",
        ),
        (("status", "--nope"), "status: unsupported argument '--nope'\n"),
        (("health-check", "--nope"), "unsupported argument '--nope'\n"),
    ),
)
def test_subcommand_refusals_report_an_error(
    args: tuple[str, ...],
    message: str,
    empty_history: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Each refusal is one F1 error line and status 1."""
    assert cli.main(Invocation("apply", args, frozenset(), {})) == 1
    assert capsys.readouterr().err.endswith(f"apply: error: {message}")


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
    assert capsys.readouterr().err.endswith(
        "apply: error: --min-free-bytes requires a nonnegative integer value in bytes\n"
    )


def test_apply_parser_accepts_zero_min_free() -> None:
    """The apply flag grammar accepts a zero byte threshold."""
    assert cli._parse_apply(("--min-free-bytes", "0")).min_free_bytes == "0"


def test_health_check_accepts_zero_and_forwards_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A zero threshold reaches the health check instead of being rejected."""
    seen: list[dict[str, object]] = []

    def fake_run(root: Path, **options: object) -> None:
        """Record the health options without running host probes."""
        del root
        seen.append(options)

    monkeypatch.setattr(cli.health, "run", fake_run)
    monkeypatch.setattr(cli.env, "repository_root", lambda: Path("/repo"))
    assert cli.main(_invocation("health-check", "--min-free-bytes", "0")) == 0
    assert seen[0]["min_free_bytes"] == 0


def test_health_check_default_comes_from_the_shared_policy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An omitted threshold resolves through the shared policy loader."""
    seen: list[dict[str, object]] = []

    def fake_run(root: Path, **options: object) -> None:
        """Record the health options without running host probes."""
        del root
        seen.append(options)

    monkeypatch.setattr(cli.health, "run", fake_run)
    monkeypatch.setattr(cli.env, "repository_root", lambda: Path("/repo"))
    monkeypatch.setattr(cli.space, "load", lambda: cli.space.Policy(123, 456))
    assert cli.main(_invocation("health-check")) == 0
    assert seen[0]["min_free_bytes"] == 123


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
    assert cli.main(_invocation("record", "--result", "maybe")) != 0
    assert "--result must be success or failure" in capsys.readouterr().err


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
    """Each long apply phase announces itself under its own label before running."""
    root = empty_history.parent / "repo"
    _stub_darwin(monkeypatch, root, empty_history)
    assert cli.main(_invocation()) == 0
    out = capsys.readouterr().out
    preflight_at = out.index("preflight: checking pre-flight prerequisites...")
    rebuild_at = out.index("rebuild: switching host configuration...")
    post_apply_at = out.index("post-apply: running post-apply steps...")
    assert preflight_at < rebuild_at < post_apply_at


def test_apply_announces_phases_and_rebuild_argv(
    empty_history: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The rebuild phase announcement precedes the rebuild child's first line."""
    root = empty_history.parent / "repo"
    original = cli.rebuild.rebuild
    _stub_darwin(monkeypatch, root, empty_history)
    argv_seen: list[tuple[str, ...]] = []

    def fake_nix(root_arg: Path, arguments: tuple[str, ...], **options: object) -> int:
        """Record the argv and run one live child through the real runner."""
        del root_arg, options
        argv_seen.append(arguments)
        completed = stream.run(
            (sys.executable, "-c", "print('rebuild-child')"),
            display=stream.Display.LIVE,
            label="apply",
            check=False,
        )
        return completed.returncode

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
    assert written.index("rebuild: switching host configuration...") < written.index(
        "apply: rebuild-child"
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
