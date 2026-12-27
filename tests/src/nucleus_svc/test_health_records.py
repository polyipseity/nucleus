"""Pin the service health record contract: its files, its verdicts, and its messages."""

import time
from pathlib import Path

import pytest

from nucleus.core import jsonio, process, stream
from nucleus_svc import health_records

"""Public API of this test module (empty)."""
__all__ = ()

"""The value the stubbed OS boot identity answers with unless a test says otherwise."""
_BOOT = "2026-09-19T16:17:08.0000000+00:00"


@pytest.fixture
def store(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> health_records.HealthStore:
    """Return a USER-scope store under ``tmp_path`` with both roots redirected."""
    monkeypatch.setattr(health_records.context, "user_root", lambda: tmp_path)
    monkeypatch.setattr(
        health_records.context, "system_root", lambda: tmp_path / "system"
    )
    return health_records.HealthStore(scope="user", root=tmp_path)


@pytest.fixture
def root(store: health_records.HealthStore) -> Path:
    """Return the record directory of the temporary USER store."""
    return store.state_dir


@pytest.fixture
def boot(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Stub the scheduled-task probe with a boot identity tests may change."""
    value = [_BOOT]
    monkeypatch.setattr(health_records, "boot_id", lambda **kwargs: value[0])
    return value


def test_state_file_keeps_a_plain_instance_id(
    root: Path, store: health_records.HealthStore
) -> None:
    """A plain instance id stays its own file under the state directory."""
    assert store.state_file("ollama") == root / "ollama.json"


def test_state_file_flattens_a_folder_qualified_id(
    root: Path, store: health_records.HealthStore
) -> None:
    """A folder-qualified task id becomes one file at the directory root."""
    path = store.state_file("\\NucleusCloudMount\\NucleusCloudMount-iCloud")

    assert path == root / "_NucleusCloudMount_NucleusCloudMount-iCloud.json"


def test_safe_instance_name_replaces_every_reserved_character(root: Path) -> None:
    """Every character reserved in a file name is replaced with an underscore."""
    assert health_records.safe_instance_name('a\\b/c:d*e?f"g<h>i|j') == (
        "a_b_c_d_e_f_g_h_i_j"
    )


def test_initialize_writes_the_fixed_key_set(
    root: Path, boot: list[str], store: health_records.HealthStore
) -> None:
    """A fresh record carries exactly the keys the setters may assign."""
    store.initialize("fresh")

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
    root: Path, boot: list[str], store: health_records.HealthStore
) -> None:
    """An existing record keeps the field set it has, absent fields included."""
    record = root / "legacy.json"
    jsonio.write_atomic(record, {"state": "stopped", "boot": "unknown"})

    store.initialize("legacy")

    assert jsonio.read(record) == {"state": "stopped", "boot": "unknown"}


def test_initialize_starts_generation_at_null(
    root: Path, boot: list[str], store: health_records.HealthStore
) -> None:
    """The generation sentinel is null, so a stored zero stays a real generation."""
    store.initialize("gen")

    assert store.field("gen", "generation") is None

    store.set_field("gen", "generation", 0)

    assert store.field("gen", "generation") == 0


def test_field_reads_null_for_a_missing_record(
    root: Path, store: health_records.HealthStore
) -> None:
    """An instance with no record reads every field as null."""
    assert store.field("never-seen", "state") is None


def test_field_reads_null_for_an_absent_field(
    root: Path, boot: list[str], store: health_records.HealthStore
) -> None:
    """A field the record does not carry reads as null, not as a fault."""
    store.initialize("absent")

    assert store.field("absent", "lastLive") is not None
    assert store.field("absent", "failureOutput") is None


def test_set_field_initializes_a_missing_record(
    root: Path, boot: list[str], store: health_records.HealthStore
) -> None:
    """A setter creates the record rather than failing on its absence."""
    store.set_field("made-here", "lastExit", 78)

    assert store.field("made-here", "lastExit") == 78


def test_set_field_dry_run_leaves_no_record(
    root: Path, boot: list[str], store: health_records.HealthStore
) -> None:
    """A dry pass reports the write and creates nothing."""
    store.set_field("dry-set", "lastExit", 78, dry_run=True)

    assert not (root / "dry-set.json").exists()


def test_set_blocked_marks_the_record_and_this_boot(
    root: Path,
    boot: list[str],
    capsys: pytest.CaptureFixture[str],
    store: health_records.HealthStore,
) -> None:
    """A block stores its class and remedy, stamped with the current boot."""
    store.set_blocked("blocked", "crash-loop", "blocked")

    assert store.field("blocked", "state") == "blocked"
    assert store.field("blocked", "class") == "crash-loop"
    assert store.field("blocked", "remedy") == "blocked"
    assert store.field("blocked", "boot") == _BOOT
    assert store.field("blocked", "reportedState") is None
    assert capsys.readouterr().out == ""


def test_set_blocked_stores_null_for_an_empty_failure_output(
    root: Path, boot: list[str], store: health_records.HealthStore
) -> None:
    """An empty failure tail is stored as null, never as an empty string."""
    store.set_blocked("no-output", "crash-loop", "blocked")

    assert store.field("no-output", "failureOutput") is None


def test_set_blocked_keeps_the_capture_tail(
    root: Path, boot: list[str], store: health_records.HealthStore
) -> None:
    """A failing tail taken while the capture file existed is stored verbatim."""
    store.set_blocked("tail", "crash-loop", "blocked", "error: boom")

    assert store.field("tail", "failureOutput") == "error: boom"


def test_set_blocked_dry_run_reports_the_would_be_write(
    root: Path,
    boot: list[str],
    capsys: pytest.CaptureFixture[str],
    store: health_records.HealthStore,
) -> None:
    """A dry pass names the target and the operation."""
    store.set_blocked("dry-block", "crash-loop", "blocked", dry_run=True)

    assert not (root / "dry-block.json").exists()
    assert capsys.readouterr().out == (
        'What if: Performing the operation "block the service health record" '
        'on target "dry-block".\n'
    )


def test_set_running_clears_the_blocker_fields(
    root: Path, boot: list[str], store: health_records.HealthStore
) -> None:
    """Running a blocked instance drops its class and remedy but not the tail."""
    store.set_blocked("run", "crash-loop", "blocked", "error: boom")

    store.set_running("run")

    assert store.field("run", "state") == "running"
    assert store.field("run", "class") is None
    assert store.field("run", "remedy") is None
    assert store.is_blocked("run") is False
    assert store.field("run", "failureOutput") == "error: boom"


def test_set_running_dry_run_message(
    root: Path,
    boot: list[str],
    capsys: pytest.CaptureFixture[str],
    store: health_records.HealthStore,
) -> None:
    """The running gate reports its own operation text."""
    store.set_running("dry-run", dry_run=True)

    assert capsys.readouterr().out == (
        'What if: Performing the operation "mark the service health record running" '
        'on target "dry-run".\n'
    )


def test_is_blocked_is_false_without_a_record(
    root: Path, boot: list[str], store: health_records.HealthStore
) -> None:
    """An instance with no record is not blocked."""
    assert store.is_blocked("never-seen") is False


def test_is_blocked_holds_within_one_boot(
    root: Path, boot: list[str], store: health_records.HealthStore
) -> None:
    """A block written during this boot still stands."""
    store.set_blocked("same-boot", "crash-loop", "blocked")

    assert store.is_blocked("same-boot") is True


def test_is_blocked_clears_on_a_new_boot(
    root: Path, boot: list[str], store: health_records.HealthStore
) -> None:
    """A reboot clears the block without rewriting the record."""
    store.set_blocked("reboot", "crash-loop", "blocked")

    boot[0] = "2026-09-20T09:00:00.0000000+00:00"

    assert store.is_blocked("reboot") is False
    assert store.field("reboot", "state") == "blocked"


def test_is_blocked_holds_when_the_boot_is_unavailable(
    root: Path, boot: list[str], store: health_records.HealthStore
) -> None:
    """An unreadable boot source is not evidence of a reboot, so the block stays."""
    store.set_blocked("unknown-boot", "crash-loop", "blocked")

    boot[0] = "unknown"

    assert health_records.boot_id() == "unknown"
    assert store.is_blocked("unknown-boot") is True


def test_is_blocked_holds_when_the_record_carries_no_boot(
    root: Path, boot: list[str], store: health_records.HealthStore
) -> None:
    """A record with no boot stamp keeps its block rather than failing open."""
    jsonio.write_atomic(root / "no-stamp.json", {"state": "blocked"})

    assert store.is_blocked("no-stamp") is True


def test_boot_id_reads_the_os_and_reports_differing_boots(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The boot identity is asked for on every call, never cached."""
    monkeypatch.setattr(stream, "run", _Process(["first", "second"]).run)

    assert health_records.boot_id() == "first"
    assert health_records.boot_id() == "second"


def test_boot_id_reports_unknown_when_the_probe_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A probe that cannot answer yields the sentinel instead of a fabrication."""

    def refuse(*_args: str, **_kwargs: str) -> process.Completed:
        """Answer every command with a refused status."""
        raise process.CommandFailed(
            process.Completed(argv=("powershell",), returncode=1, stdout="", stderr="")
        )

    monkeypatch.setattr(health_records.stream, "run", refuse)

    assert health_records.boot_id() == "unknown"


def test_boot_id_reports_unknown_for_blank_output(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An empty probe answer is an unavailable boot, not an empty identity."""
    monkeypatch.setattr(
        health_records.stream,
        "run",
        lambda *_args, **_kwargs: process.Completed(
            argv=(), returncode=0, stdout="  \n", stderr=""
        ),
    )

    assert health_records.boot_id() == "unknown"


def test_set_reported_round_trips_and_clears_on_a_fresh_block(
    root: Path, boot: list[str], store: health_records.HealthStore
) -> None:
    """A state is reported only once marked, and a fresh block drops the mark."""
    store.set_blocked("report", "crash-loop", "blocked")
    assert store.reported("report", "blocked") is False

    store.set_reported("report", "blocked")
    assert store.reported("report", "blocked") is True
    assert store.reported("report", "not-loaded") is False

    store.set_blocked("report", "crash-loop", "blocked")
    assert store.reported("report", "blocked") is False


def test_clear_rearms_the_record(
    root: Path, boot: list[str], store: health_records.HealthStore
) -> None:
    """The re-arm stops the instance, drops the block, and nulls the failure tail."""
    store.set_blocked("rearm", "crash-loop", "blocked", "error: boom")

    store.clear("rearm")

    assert store.field("rearm", "state") == "stopped"
    assert store.field("rearm", "class") is None
    assert store.field("rearm", "remedy") is None
    assert store.field("rearm", "reportedState") is None
    assert store.field("rearm", "failureOutput") is None
    assert store.is_blocked("rearm") is False


def test_clear_drops_the_loop_history(
    root: Path, boot: list[str], store: health_records.HealthStore
) -> None:
    """A re-arm that kept the history would be re-blocked on the next tick."""
    store.initialize("loop")
    store.set_field("loop", "restarts", [int(time.time())] * 10)
    assert store.is_looping("loop") is True

    store.clear("loop")

    assert store.restart_count("loop") == 0
    assert store.is_looping("loop") is False


def test_clear_keeps_the_liveness_stamp(
    root: Path, boot: list[str], store: health_records.HealthStore
) -> None:
    """A re-arm is not a liveness observation, so ``lastLive`` stays put."""
    store.initialize("live")
    store.set_field("live", "lastLive", 9)

    store.clear("live")

    assert store.field("live", "lastLive") == 9


def test_clear_is_a_no_op_without_a_record(
    root: Path, store: health_records.HealthStore
) -> None:
    """Clearing an instance that never had a record writes nothing."""
    store.clear("never-seen")

    assert not (root / "never-seen.json").exists()


def test_clear_all_rearms_every_record(
    root: Path, boot: list[str], store: health_records.HealthStore
) -> None:
    """The apply-time sweep reaches every record, folder-qualified ids included."""
    instances = (
        "\\NucleusCloudMount\\NucleusCloudMount-iCloud",
        "\\nucleus\\service-watchdog",
        "ollama",
    )
    for instance in instances:
        store.set_blocked(instance, "crash-loop", "blocked")

    store.clear_all()

    for instance in instances:
        assert store.is_blocked(instance) is False


def test_add_restart_counts_and_prunes(
    root: Path, boot: list[str], store: health_records.HealthStore
) -> None:
    """A restart is recorded, and one older than the window is pruned."""
    store.initialize("prune")
    store.set_field("prune", "restarts", [int(time.time()) - 7200])

    store.add_restart("prune")

    assert store.restart_count("prune") == 1


def test_add_restart_reports_the_reason(
    root: Path,
    boot: list[str],
    capsys: pytest.CaptureFixture[str],
    store: health_records.HealthStore,
) -> None:
    """A non-empty reason is reported on stdout, where the capture collects it."""
    store.add_restart("loud", "crash-loop")

    assert capsys.readouterr().out == (
        "service-health: recorded restart for loud (crash-loop)\n"
    )


def test_add_restart_is_quiet_without_a_reason(
    root: Path,
    boot: list[str],
    capsys: pytest.CaptureFixture[str],
    store: health_records.HealthStore,
) -> None:
    """An empty reason writes no line at all."""
    store.add_restart("quiet")

    assert capsys.readouterr().out == ""


def test_restart_count_is_zero_without_a_record(
    root: Path, store: health_records.HealthStore
) -> None:
    """An instance with no record recorded no restarts."""
    assert store.restart_count("never-seen") == 0


def test_consecutive_failure_count_counts_before_any_success(
    root: Path, boot: list[str], store: health_records.HealthStore
) -> None:
    """Every restart is consecutive until a success is stamped."""
    store.initialize("consec")
    for _ in range(3):
        store.add_restart("consec")

    assert store.consecutive_failure_count("consec") == 3


def test_set_success_clears_the_consecutive_count(
    root: Path, boot: list[str], store: health_records.HealthStore
) -> None:
    """The stamps are cleared and the consecutive count restarts from zero."""
    store.initialize("success")
    store.add_restart("success")

    store.set_success("success")

    stamped = store.field("success", "lastSuccess")
    assert isinstance(stamped, int)
    assert stamped > 0
    assert store.consecutive_failure_count("success") == 0


def test_set_success_stamps_the_pair_from_one_clock_read(
    root: Path, boot: list[str], store: health_records.HealthStore
) -> None:
    """One observation stamps both, so the pair stays comparable."""
    store.initialize("pair")

    store.set_success("pair")

    assert store.field("pair", "lastLive") == store.field("pair", "lastSuccess")


def test_set_success_dry_run_message(
    root: Path,
    boot: list[str],
    capsys: pytest.CaptureFixture[str],
    store: health_records.HealthStore,
) -> None:
    """The success gate reports its own operation text."""
    store.set_success("dry-stamp", dry_run=True)

    assert not (root / "dry-stamp.json").exists()
    assert capsys.readouterr().out == (
        'What if: Performing the operation "stamp the last-success and liveness '
        'times" on target "dry-stamp".\n'
    )


def test_consecutive_failure_count_is_zero_without_a_record(
    root: Path, store: health_records.HealthStore
) -> None:
    """An instance with no record failed no times in a row."""
    assert store.consecutive_failure_count("never-seen") == 0


def test_is_looping_stays_below_both_thresholds(
    root: Path, boot: list[str], store: health_records.HealthStore
) -> None:
    """One failure below the consecutive threshold does not loop."""
    store.initialize("below")
    store.set_field("below", "restarts", [int(time.time())] * 4)

    assert store.is_looping("below") is False


def test_is_looping_when_the_consecutive_rule_trips(
    root: Path, boot: list[str], store: health_records.HealthStore
) -> None:
    """Five failures without a success loop even below the hourly threshold."""
    store.initialize("consec-hit")
    store.set_field("consec-hit", "restarts", [int(time.time())] * 5)

    assert store.restart_count("consec-hit") < 10
    assert store.is_looping("consec-hit") is True


def test_is_looping_when_the_hourly_rule_trips(
    root: Path, boot: list[str], store: health_records.HealthStore
) -> None:
    """Ten restarts loop even when a later success empties the consecutive rule."""
    store.initialize("hour-hit")
    store.set_field("hour-hit", "restarts", [int(time.time())] * 10)
    store.set_field("hour-hit", "lastSuccess", int(time.time()) + 60)

    assert store.consecutive_failure_count("hour-hit") == 0
    assert store.is_looping("hour-hit") is True


def test_status_reports_ok_below_the_warning_threshold(
    root: Path, boot: list[str], store: health_records.HealthStore
) -> None:
    """A record with no restarts is healthy."""
    store.initialize("status-ok")

    assert store.status("status-ok") == "OK"


def test_status_reports_the_hourly_rate_at_the_warning_threshold(
    root: Path, boot: list[str], store: health_records.HealthStore
) -> None:
    """The warning threshold earns the rate, not ``OK``."""
    store.initialize("status-warn")
    store.set_field("status-warn", "restarts", [int(time.time())] * 5)
    store.set_field("status-warn", "lastSuccess", int(time.time()) + 60)

    assert store.status("status-warn") == "5/hr"


def test_status_reports_loop_when_the_consecutive_rule_trips(
    root: Path, boot: list[str], store: health_records.HealthStore
) -> None:
    """The consecutive rule marks status LOOP even below the hourly threshold."""
    store.initialize("status-consec")
    store.set_field("status-consec", "restarts", [int(time.time())] * 5)

    assert store.restart_count("status-consec") < 10
    assert store.status("status-consec") == "LOOP"


def test_status_reports_loop_exactly_when_the_predicate_is_true(
    root: Path, boot: list[str], store: health_records.HealthStore
) -> None:
    """``LOOP`` is the verdict the watchdog acts on, so the two cannot disagree."""
    store.initialize("status-loop")
    store.set_field("status-loop", "restarts", [int(time.time())] * 10)

    assert store.is_looping("status-loop") is True
    assert store.status("status-loop") == "LOOP"


def test_set_last_exit_code_records_it(
    root: Path, boot: list[str], store: health_records.HealthStore
) -> None:
    """The last exit code is stored so a repair can classify it."""
    store.initialize("exit")

    store.set_last_exit_code("exit", 78)

    assert store.field("exit", "lastExit") == 78


def test_set_last_exit_code_dry_run_message(
    root: Path,
    boot: list[str],
    capsys: pytest.CaptureFixture[str],
    store: health_records.HealthStore,
) -> None:
    """The exit-code gate reports its own operation text."""
    store.set_last_exit_code("dry-exit", 78, dry_run=True)

    assert store.field("dry-exit", "lastExit") is None
    assert capsys.readouterr().out == (
        'What if: Performing the operation "record the last exit code" '
        'on target "dry-exit".\n'
    )


def test_health_store_bound_to_each_scope_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each scope selects its own root and keeps its state directory below it."""
    user = tmp_path / "user"
    system = tmp_path / "system"
    monkeypatch.setattr(health_records.context, "user_root", lambda: user)
    monkeypatch.setattr(health_records.context, "system_root", lambda: system)

    user_store = health_records.HealthStore.for_scope("user")
    system_store = health_records.HealthStore.for_scope("system")

    assert user_store == health_records.HealthStore(scope="user", root=user)
    assert system_store == health_records.HealthStore(scope="system", root=system)
    assert user_store.state_dir == user / "state" / "service-stats"
    assert system_store.state_dir == system / "state" / "service-stats"


def test_clear_all_only_clears_bound_scope(tmp_path: Path, boot: list[str]) -> None:
    """Clearing one store leaves the other scope's record blocked."""
    user_store = health_records.HealthStore(scope="user", root=tmp_path / "user")
    system_store = health_records.HealthStore(scope="system", root=tmp_path / "system")
    user_store.set_blocked("shared", "crash-loop", "restart-loop")
    system_store.set_blocked("shared", "crash-loop", "restart-loop")

    user_store.clear_all()

    assert user_store.is_blocked("shared") is False
    assert system_store.is_blocked("shared") is True
    assert system_store.state_file("shared").is_file()


def test_reset_scope_clears_only_the_named_scope(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    boot: list[str],
) -> None:
    """The shared reset clears one scope's store and leaves the other blocked."""
    user_root = tmp_path / "user"
    system_root = tmp_path / "system"
    monkeypatch.setattr(health_records.context, "user_root", lambda: user_root)
    monkeypatch.setattr(health_records.context, "system_root", lambda: system_root)
    user_store = health_records.HealthStore(scope="user", root=user_root)
    system_store = health_records.HealthStore(scope="system", root=system_root)
    user_store.set_blocked("shared", "crash-loop", "restart-loop")
    system_store.set_blocked("shared", "crash-loop", "restart-loop")

    health_records.reset_scope("user")

    assert user_store.is_blocked("shared") is False
    assert system_store.is_blocked("shared") is True

    user_store.set_blocked("shared", "crash-loop", "restart-loop")
    health_records.reset_scope("system")

    assert user_store.is_blocked("shared") is True
    assert system_store.is_blocked("shared") is False


def test_reset_scope_threads_report_and_stage_to_clear_all(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The shared reset forwards the caller's report and stage to the store sweep."""
    monkeypatch.setattr(health_records.context, "user_root", lambda: tmp_path / "user")
    seen: list[tuple[stream.Report | None, str]] = []
    original = health_records.HealthStore.clear_all

    def recording_clear_all(
        self: health_records.HealthStore,
        *,
        report: stream.Report | None = None,
        stage: str = "rebuild",
    ) -> None:
        """Record the threaded report and stage and run the real sweep."""
        seen.append((report, stage))
        original(self, report=report, stage=stage)

    monkeypatch.setattr(health_records.HealthStore, "clear_all", recording_clear_all)
    report = stream.Report(frozenset(), tmp_path / "apply.log")

    health_records.reset_scope("user", report=report, stage="health")

    assert seen == [(report, "health")]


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
