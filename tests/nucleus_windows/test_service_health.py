"""Pin the service health record port: its files, its verdicts, and its messages."""

import time
from pathlib import Path

import pytest

from nucleus.core import jsonio, process
from nucleus_windows import service_health

"""Public API of this test module (empty)."""
__all__ = ()

"""The value the stubbed OS boot identity answers with unless a test says otherwise."""
_BOOT = "2026-09-19T16:17:08.0000000+00:00"


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the USER root at ``tmp_path`` and return the state directory."""
    monkeypatch.setattr(service_health, "user_root", lambda _environ: str(tmp_path))
    return tmp_path / "state" / "service-stats"


@pytest.fixture
def boot(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Stub the scheduled-task probe with a boot identity tests may change."""
    value = [_BOOT]
    monkeypatch.setattr(service_health, "boot_id", lambda: value[0])
    return value


def test_state_file_keeps_a_plain_instance_id(root: Path) -> None:
    """A plain instance id stays its own file under the state directory."""
    assert service_health.state_file("ollama") == root / "ollama.json"


def test_state_file_flattens_a_folder_qualified_id(root: Path) -> None:
    """A folder-qualified task id becomes one file at the directory root."""
    path = service_health.state_file("\\NucleusCloudMount\\NucleusCloudMount-iCloud")

    assert path == root / "_NucleusCloudMount_NucleusCloudMount-iCloud.json"


def test_safe_instance_name_replaces_every_reserved_character(root: Path) -> None:
    """Every character reserved in a file name is replaced with an underscore."""
    assert service_health.safe_instance_name('a\\b/c:d*e?f"g<h>i|j') == (
        "a_b_c_d_e_f_g_h_i_j"
    )


def test_initialize_writes_the_fixed_key_set(root: Path, boot: list[str]) -> None:
    """A fresh record carries exactly the keys the setters may assign."""
    service_health.initialize("fresh")

    assert jsonio.read(root / "fresh.json") == {
        "attempts": 0,
        "boot": _BOOT,
        "class": None,
        "generation": None,
        "lastExit": 0,
        "lastLive": 0,
        "lastSuccess": 0,
        "remedy": None,
        "reportedState": None,
        "restarts": [],
        "state": "stopped",
    }


def test_initialize_never_rewrites_an_existing_record(
    root: Path, boot: list[str]
) -> None:
    """An existing record keeps the field set it has, absent fields included."""
    record = root / "legacy.json"
    jsonio.write_atomic(record, {"state": "stopped", "boot": "unknown"})

    service_health.initialize("legacy")

    assert jsonio.read(record) == {"state": "stopped", "boot": "unknown"}


def test_initialize_starts_generation_at_null(root: Path, boot: list[str]) -> None:
    """The generation sentinel is null, so a stored zero stays a real generation."""
    service_health.initialize("gen")

    assert service_health.field("gen", "generation") is None

    service_health.set_field("gen", "generation", 0)

    assert service_health.field("gen", "generation") == 0


def test_field_reads_null_for_a_missing_record(root: Path) -> None:
    """An instance with no record reads every field as null."""
    assert service_health.field("never-seen", "state") is None


def test_field_reads_null_for_an_absent_field(root: Path, boot: list[str]) -> None:
    """A field the record does not carry reads as null, not as a fault."""
    service_health.initialize("absent")

    assert service_health.field("absent", "lastLive") is not None
    assert service_health.field("absent", "failureOutput") is None


def test_set_field_initializes_a_missing_record(root: Path, boot: list[str]) -> None:
    """A setter creates the record rather than failing on its absence."""
    service_health.set_field("made-here", "lastExit", 78)

    assert service_health.field("made-here", "lastExit") == 78


def test_set_field_dry_run_leaves_no_record(root: Path, boot: list[str]) -> None:
    """A dry pass reports the write and creates nothing."""
    service_health.set_field("dry-set", "lastExit", 78, dry_run=True)

    assert not (root / "dry-set.json").exists()


def test_set_blocked_marks_the_record_and_this_boot(
    root: Path, boot: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    """A block stores its class and remedy, stamped with the current boot."""
    service_health.set_blocked("blocked", "crash-loop", "blocked")

    assert service_health.field("blocked", "state") == "blocked"
    assert service_health.field("blocked", "class") == "crash-loop"
    assert service_health.field("blocked", "remedy") == "blocked"
    assert service_health.field("blocked", "boot") == _BOOT
    assert service_health.field("blocked", "reportedState") is None
    assert capsys.readouterr().out == ""


def test_set_blocked_stores_null_for_an_empty_failure_output(
    root: Path, boot: list[str]
) -> None:
    """An empty failure tail is stored as null, never as an empty string."""
    service_health.set_blocked("no-output", "crash-loop", "blocked")

    assert service_health.field("no-output", "failureOutput") is None


def test_set_blocked_keeps_the_capture_tail(root: Path, boot: list[str]) -> None:
    """A failing tail taken while the capture file existed is stored verbatim."""
    service_health.set_blocked("tail", "crash-loop", "blocked", "error: boom")

    assert service_health.field("tail", "failureOutput") == "error: boom"


def test_set_blocked_dry_run_reports_the_would_be_write(
    root: Path, boot: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    """A dry pass names the target and the operation, as ``ShouldProcess`` did."""
    service_health.set_blocked("dry-block", "crash-loop", "blocked", dry_run=True)

    assert not (root / "dry-block.json").exists()
    assert capsys.readouterr().out == (
        'What if: Performing the operation "block the service health record" '
        'on target "dry-block".\n'
    )


def test_set_running_clears_the_blocker_fields(root: Path, boot: list[str]) -> None:
    """Running a blocked instance drops its class and remedy but not the tail."""
    service_health.set_blocked("run", "crash-loop", "blocked", "error: boom")

    service_health.set_running("run")

    assert service_health.field("run", "state") == "running"
    assert service_health.field("run", "class") is None
    assert service_health.field("run", "remedy") is None
    assert service_health.is_blocked("run") is False
    assert service_health.field("run", "failureOutput") == "error: boom"


def test_set_running_dry_run_message(
    root: Path, boot: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    """The running gate reports its own operation text."""
    service_health.set_running("dry-run", dry_run=True)

    assert capsys.readouterr().out == (
        'What if: Performing the operation "mark the service health record running" '
        'on target "dry-run".\n'
    )


def test_is_blocked_is_false_without_a_record(root: Path, boot: list[str]) -> None:
    """An instance with no record is not blocked."""
    assert service_health.is_blocked("never-seen") is False


def test_is_blocked_holds_within_one_boot(root: Path, boot: list[str]) -> None:
    """A block written during this boot still stands."""
    service_health.set_blocked("same-boot", "crash-loop", "blocked")

    assert service_health.is_blocked("same-boot") is True


def test_is_blocked_clears_on_a_new_boot(root: Path, boot: list[str]) -> None:
    """A reboot clears the block without rewriting the record."""
    service_health.set_blocked("reboot", "crash-loop", "blocked")

    boot[0] = "2026-09-20T09:00:00.0000000+00:00"

    assert service_health.is_blocked("reboot") is False
    assert service_health.field("reboot", "state") == "blocked"


def test_is_blocked_holds_when_the_boot_is_unavailable(
    root: Path, boot: list[str]
) -> None:
    """An unreadable boot source is not evidence of a reboot, so the block stays."""
    service_health.set_blocked("unknown-boot", "crash-loop", "blocked")

    boot[0] = "unknown"

    assert service_health.boot_id() == "unknown"
    assert service_health.is_blocked("unknown-boot") is True


def test_is_blocked_holds_when_the_record_carries_no_boot(
    root: Path, boot: list[str]
) -> None:
    """A record with no boot stamp keeps its block rather than failing open."""
    jsonio.write_atomic(root / "no-stamp.json", {"state": "blocked"})

    assert service_health.is_blocked("no-stamp") is True


def test_boot_id_reads_the_os_and_reports_differing_boots(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The boot identity is asked for on every call, never cached."""
    monkeypatch.setattr(service_health, "process", _Process(["first", "second"]))

    assert service_health.boot_id() == "first"
    assert service_health.boot_id() == "second"


def test_boot_id_reports_unknown_when_the_probe_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A probe that cannot answer yields the sentinel instead of a fabrication."""

    def refuse(*_args: str, **_kwargs: str) -> process.Completed:
        """Answer every command with a refused status."""
        raise process.CommandFailed(
            process.Completed(argv=("powershell",), returncode=1, stdout="", stderr="")
        )

    monkeypatch.setattr(service_health.process, "run", refuse)

    assert service_health.boot_id() == "unknown"


def test_boot_id_reports_unknown_for_blank_output(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An empty probe answer is an unavailable boot, not an empty identity."""
    monkeypatch.setattr(
        service_health.process,
        "run",
        lambda *_args, **_kwargs: process.Completed(
            argv=(), returncode=0, stdout="  \n", stderr=""
        ),
    )

    assert service_health.boot_id() == "unknown"


def test_set_reported_round_trips_and_clears_on_a_fresh_block(
    root: Path, boot: list[str]
) -> None:
    """A state is reported only once marked, and a fresh block drops the mark."""
    service_health.set_blocked("report", "crash-loop", "blocked")
    assert service_health.reported("report", "blocked") is False

    service_health.set_reported("report", "blocked")
    assert service_health.reported("report", "blocked") is True
    assert service_health.reported("report", "not-loaded") is False

    service_health.set_blocked("report", "crash-loop", "blocked")
    assert service_health.reported("report", "blocked") is False


def test_clear_rearms_the_record(root: Path, boot: list[str]) -> None:
    """The re-arm stops the instance, drops the block, and nulls the failure tail."""
    service_health.set_blocked("rearm", "crash-loop", "blocked", "error: boom")

    service_health.clear("rearm")

    assert service_health.field("rearm", "state") == "stopped"
    assert service_health.field("rearm", "class") is None
    assert service_health.field("rearm", "remedy") is None
    assert service_health.field("rearm", "reportedState") is None
    assert service_health.field("rearm", "failureOutput") is None
    assert service_health.is_blocked("rearm") is False


def test_clear_drops_the_loop_history(root: Path, boot: list[str]) -> None:
    """A re-arm that kept the history would be re-blocked on the next tick."""
    service_health.initialize("loop")
    service_health.set_field("loop", "restarts", [int(time.time())] * 10)
    assert service_health.is_looping("loop") is True

    service_health.clear("loop")

    assert service_health.restart_count("loop") == 0
    assert service_health.is_looping("loop") is False


def test_clear_keeps_the_liveness_stamp(root: Path, boot: list[str]) -> None:
    """A re-arm is not a liveness observation, so ``lastLive`` stays put."""
    service_health.initialize("live")
    service_health.set_field("live", "lastLive", 9)

    service_health.clear("live")

    assert service_health.field("live", "lastLive") == 9


def test_clear_is_a_no_op_without_a_record(root: Path) -> None:
    """Clearing an instance that never had a record writes nothing."""
    service_health.clear("never-seen")

    assert not (root / "never-seen.json").exists()


def test_clear_all_rearms_every_record(root: Path, boot: list[str]) -> None:
    """The apply-time sweep reaches every record, folder-qualified ids included."""
    instances = (
        "\\NucleusCloudMount\\NucleusCloudMount-iCloud",
        "\\nucleus\\service-watchdog",
        "ollama",
    )
    for instance in instances:
        service_health.set_blocked(instance, "crash-loop", "blocked")

    service_health.clear_all()

    for instance in instances:
        assert service_health.is_blocked(instance) is False


def test_add_restart_counts_and_prunes(root: Path, boot: list[str]) -> None:
    """A restart is recorded, and one older than the window is pruned."""
    service_health.initialize("prune")
    service_health.set_field("prune", "restarts", [int(time.time()) - 7200])

    service_health.add_restart("prune")

    assert service_health.restart_count("prune") == 1


def test_add_restart_reports_the_reason(
    root: Path, boot: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    """A non-empty reason is reported on stdout, where the capture collects it."""
    service_health.add_restart("loud", "crash-loop")

    assert capsys.readouterr().out == (
        "service-health: recorded restart for loud (crash-loop)\n"
    )


def test_add_restart_is_quiet_without_a_reason(
    root: Path, boot: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    """An empty reason writes no line at all."""
    service_health.add_restart("quiet")

    assert capsys.readouterr().out == ""


def test_restart_count_is_zero_without_a_record(root: Path) -> None:
    """An instance with no record recorded no restarts."""
    assert service_health.restart_count("never-seen") == 0


def test_consecutive_failure_count_counts_before_any_success(
    root: Path, boot: list[str]
) -> None:
    """Every restart is consecutive until a success is stamped."""
    service_health.initialize("consec")
    for _ in range(3):
        service_health.add_restart("consec")

    assert service_health.consecutive_failure_count("consec") == 3


def test_set_success_clears_the_consecutive_count(root: Path, boot: list[str]) -> None:
    """The stamps are cleared and the consecutive count restarts from zero."""
    service_health.initialize("success")
    service_health.add_restart("success")

    service_health.set_success("success")

    stamped = service_health.field("success", "lastSuccess")
    assert isinstance(stamped, int)
    assert stamped > 0
    assert service_health.consecutive_failure_count("success") == 0


def test_set_success_stamps_the_pair_from_one_clock_read(
    root: Path, boot: list[str]
) -> None:
    """One observation stamps both, so the pair stays comparable."""
    service_health.initialize("pair")

    service_health.set_success("pair")

    assert service_health.field("pair", "lastLive") == service_health.field(
        "pair", "lastSuccess"
    )


def test_set_success_dry_run_message(
    root: Path, boot: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    """The success gate reports its own operation text."""
    service_health.set_success("dry-stamp", dry_run=True)

    assert not (root / "dry-stamp.json").exists()
    assert capsys.readouterr().out == (
        'What if: Performing the operation "stamp the last-success and liveness '
        'times" on target "dry-stamp".\n'
    )


def test_consecutive_failure_count_is_zero_without_a_record(root: Path) -> None:
    """An instance with no record failed no times in a row."""
    assert service_health.consecutive_failure_count("never-seen") == 0


def test_is_looping_stays_below_both_thresholds(root: Path, boot: list[str]) -> None:
    """One failure below the consecutive threshold does not loop."""
    service_health.initialize("below")
    service_health.set_field("below", "restarts", [int(time.time())] * 4)

    assert service_health.is_looping("below") is False


def test_is_looping_when_the_consecutive_rule_trips(
    root: Path, boot: list[str]
) -> None:
    """Five failures without a success loop even below the hourly threshold."""
    service_health.initialize("consec-hit")
    service_health.set_field("consec-hit", "restarts", [int(time.time())] * 5)

    assert service_health.restart_count("consec-hit") < 10
    assert service_health.is_looping("consec-hit") is True


def test_is_looping_when_the_hourly_rule_trips(root: Path, boot: list[str]) -> None:
    """Ten restarts loop even when a later success empties the consecutive rule."""
    service_health.initialize("hour-hit")
    service_health.set_field("hour-hit", "restarts", [int(time.time())] * 10)
    service_health.set_field("hour-hit", "lastSuccess", int(time.time()) + 60)

    assert service_health.consecutive_failure_count("hour-hit") == 0
    assert service_health.is_looping("hour-hit") is True


def test_status_reports_ok_below_the_warning_threshold(
    root: Path, boot: list[str]
) -> None:
    """A record with no restarts is healthy."""
    service_health.initialize("status-ok")

    assert service_health.status("status-ok") == "OK"


def test_status_reports_the_hourly_rate_at_the_warning_threshold(
    root: Path, boot: list[str]
) -> None:
    """The warning threshold earns the rate, not ``OK``."""
    service_health.initialize("status-warn")
    service_health.set_field("status-warn", "restarts", [int(time.time())] * 5)
    service_health.set_field("status-warn", "lastSuccess", int(time.time()) + 60)

    assert service_health.status("status-warn") == "5/hr"


def test_status_reports_loop_exactly_when_the_predicate_is_true(
    root: Path, boot: list[str]
) -> None:
    """``LOOP`` is the verdict the watchdog acts on, so the two cannot disagree."""
    service_health.initialize("status-loop")
    service_health.set_field("status-loop", "restarts", [int(time.time())] * 10)

    assert service_health.is_looping("status-loop") is True
    assert service_health.status("status-loop") == "LOOP"


def test_set_last_exit_code_records_it(root: Path, boot: list[str]) -> None:
    """The last exit code is stored so a repair can classify it."""
    service_health.initialize("exit")

    service_health.set_last_exit_code("exit", 78)

    assert service_health.field("exit", "lastExit") == 78


def test_set_last_exit_code_dry_run_message(
    root: Path, boot: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    """The exit-code gate reports its own operation text."""
    service_health.set_last_exit_code("dry-exit", 78, dry_run=True)

    assert service_health.field("dry-exit", "lastExit") is None
    assert capsys.readouterr().out == (
        'What if: Performing the operation "record the last exit code" '
        'on target "dry-exit".\n'
    )


class _Process:
    """A :mod:`nucleus.core.process` stand-in driving one boot identity per call."""

    def __init__(self, identities: list[str]) -> None:
        """Record the identity names this fake reports."""
        self._identities = identities

    @staticmethod
    def executable(name: str) -> str:
        """Return the executable name unchanged."""
        return name

    def run(self, _argv: object, **_kwargs: object) -> process.Completed:
        """Answer one command from the recorded identities."""
        return process.Completed(
            argv=("powershell",),
            returncode=0,
            stdout=f"{self._identities.pop(0)}\n",
            stderr="",
        )
