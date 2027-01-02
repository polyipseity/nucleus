"""Behavioural tests for the Python iCloud zsh hooks."""

import json
import os
import subprocess
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

from nucleus.core import process, stream
from nucleus_logs import activity
from nucleus_macos import _support, icloud_exclusions, icloud_hooks
from nucleus_utils import shell, shell_startup
from tests.src.nucleus_utils.support import invoke_utils

"""Public API of this test module (empty)."""
__all__ = ()

"""The managed root relative path used by hook tests."""
_MANAGED_ROOT = "Library/Mobile Documents/root"

"""The temporary log root name each test points ``NUCLEUS_LOG_DIR`` at."""
_LOG_DIR = "logs"

"""The plain iCloud log file name."""
_PLAIN_LOG = "shell-iCloud.log"

"""The plain iCloud log identity."""
_PLAIN_IDENTITY = "shell-iCloud"

"""The structured iCloud event log file name."""
_EVENT_LOG = "shell-iCloud.events.log"

"""The structured iCloud event log identity."""
_EVENT_IDENTITY = "shell-iCloud.events"


@pytest.fixture(autouse=True)
def _isolated_logs(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Point the USER activity log root at the test's temporary directory."""
    monkeypatch.setenv("NUCLEUS_LOG_DIR", str(tmp_path / _LOG_DIR))


def _plain_records(tmp_path: Path) -> list[activity.PlainRecord]:
    """Decode every plain iCloud activity line written by the test."""
    path = tmp_path / _LOG_DIR / _PLAIN_LOG
    if not path.exists():
        return []
    return [
        activity.decode_plain(_PLAIN_IDENTITY, line, path=str(path), line_number=index)
        for index, line in enumerate(
            path.read_text(encoding="utf-8").splitlines(), start=1
        )
    ]


def _event_records(tmp_path: Path) -> list[activity.ActivityRecord]:
    """Decode every structured iCloud event line written by the test."""
    path = tmp_path / _LOG_DIR / _EVENT_LOG
    if not path.exists():
        return []
    return [
        activity.decode_line(_EVENT_IDENTITY, line, path=str(path), line_number=index)
        for index, line in enumerate(
            path.read_text(encoding="utf-8").splitlines(), start=1
        )
    ]


def _scan_records(tmp_path: Path) -> list[activity.ICloudScan]:
    """Decode every structured iCloud event line as a scan record."""
    records: list[activity.ICloudScan] = []
    for record in _event_records(tmp_path):
        if not isinstance(record, activity.ICloudScan):
            raise TypeError(f"expected an iCloud scan, got {type(record).__name__}")
        records.append(record)
    return records


def _config(
    names: Sequence[str] = ("node_modules",),
    roots: Sequence[str] = (_MANAGED_ROOT,),
) -> icloud_hooks.Config:
    """Build one hook configuration with the given names and roots."""
    return icloud_hooks.Config(
        excluded_names=frozenset(names),
        managed_roots=tuple(roots),
    )


def _xattr_runner(
    monkeypatch: pytest.MonkeyPatch,
    *,
    marks: Mapping[Path, str] | None = None,
    write_status: int = 0,
) -> list[tuple[str, ...]]:
    """Replace ``_support.capture`` with an xattr recorder and return its call log."""
    calls: list[tuple[str, ...]] = []
    existing = {} if marks is None else dict(marks)

    def fake(
        argv: Sequence[str], *, label: str | None = None
    ) -> subprocess.CompletedProcess[str]:
        """Record one xattr call and answer probe or write deterministically."""
        del label
        call = tuple(argv)
        calls.append(call)
        if len(call) == 4 and call[1] == "-p":
            value = existing.get(Path(call[3]), "")
            status = 0 if value else 1
            return subprocess.CompletedProcess(list(call), status, value, "")
        if len(call) == 5 and call[1] == "-w":
            return subprocess.CompletedProcess(list(call), write_status, "", "")
        raise AssertionError(f"unexpected call: {call}")

    monkeypatch.setattr(_support, "capture", fake)
    return calls


def _run_runner(
    monkeypatch: pytest.MonkeyPatch,
    *,
    marks: Mapping[Path, str] | None = None,
    write_status: int = 0,
) -> list[tuple[str, ...]]:
    """Replace ``_support.capture`` with an xattr recorder and return its call log."""
    calls: list[tuple[str, ...]] = []
    existing = {} if marks is None else dict(marks)

    def fake(
        argv: Sequence[str], *, label: str | None = None
    ) -> subprocess.CompletedProcess[str]:
        """Record one xattr call and answer probe or write deterministically."""
        del label
        call = tuple(argv)
        calls.append(call)
        if len(call) == 4 and call[1] == "-p":
            value = existing.get(Path(call[3]), "")
            status = 0 if value else 1
            return subprocess.CompletedProcess(list(call), status, value, "")
        if len(call) == 5 and call[1] == "-w":
            return subprocess.CompletedProcess(list(call), write_status, "", "")
        raise AssertionError(f"unexpected call: {call}")

    monkeypatch.setattr(_support, "capture", fake)
    return calls


def _environment(
    names: str = '["node_modules"]',
    roots: str = f'["{_MANAGED_ROOT}"]',
) -> dict[str, str]:
    """Build the hook environment variables for one test configuration."""
    return {
        icloud_hooks.EXCLUDED_NAMES_VARIABLE: names,
        icloud_hooks.MANAGED_ROOTS_VARIABLE: roots,
    }


def test_load_config_decodes_json_arrays_and_treats_absent_as_none() -> None:
    """Both JSON arrays decode, while missing or empty values are a no-op."""
    config = icloud_hooks.load_config(
        _environment('["node_modules", "with space"]', '["a/root"]')
    )
    assert config == icloud_hooks.Config(
        excluded_names=frozenset({"node_modules", "with space"}),
        managed_roots=("a/root",),
    )
    assert icloud_hooks.load_config({}) is None
    assert (
        icloud_hooks.load_config(
            {
                icloud_hooks.EXCLUDED_NAMES_VARIABLE: "",
                icloud_hooks.MANAGED_ROOTS_VARIABLE: '["a/root"]',
            }
        )
        is None
    )
    assert (
        icloud_hooks.load_config({icloud_hooks.EXCLUDED_NAMES_VARIABLE: "[]"}) is None
    )


@pytest.mark.parametrize(
    ("raw", "fragment"),
    [
        ("not-json", "invalid JSON"),
        ("{}", "expected a JSON array of strings"),
        ('["ok", 1]', "expected a JSON array of strings"),
    ],
)
def test_load_config_rejects_malformed_excluded_names(raw: str, fragment: str) -> None:
    """Malformed excluded names raise a config error naming the variable."""
    environment = _environment(raw, '["a/root"]')
    with pytest.raises(icloud_hooks.ConfigError) as failure:
        icloud_hooks.load_config(environment)
    assert icloud_hooks.EXCLUDED_NAMES_VARIABLE in str(failure.value)
    assert fragment in str(failure.value)


def test_load_config_rejects_malformed_managed_roots() -> None:
    """Malformed managed roots raise a config error naming the variable."""
    environment = _environment('["node_modules"]', '{"bad": true}')
    with pytest.raises(icloud_hooks.ConfigError) as failure:
        icloud_hooks.load_config(environment)
    assert icloud_hooks.MANAGED_ROOTS_VARIABLE in str(failure.value)
    assert "expected a JSON array of strings" in str(failure.value)


def test_is_managed_path_accepts_root_and_descendants_only(tmp_path: Path) -> None:
    """Managed roots match exactly or by a path component boundary."""
    home = tmp_path
    config = _config()
    root = home / _MANAGED_ROOT
    assert icloud_hooks.is_managed_path(root, config, home)
    assert icloud_hooks.is_managed_path(root / "project/node_modules", config, home)
    assert not icloud_hooks.is_managed_path(root.parent, config, home)
    assert not icloud_hooks.is_managed_path(home / f"{_MANAGED_ROOT}2", config, home)
    assert not icloud_hooks.is_managed_path(
        home / "Library/Mobile Documents/other/node_modules", config, home
    )


def test_normalize_path_joins_relative_and_strips_trailing_slash(
    tmp_path: Path,
) -> None:
    """Relative paths join the cwd and normalization removes trailing slashes."""
    cwd = tmp_path / "cwd"
    assert icloud_hooks.normalize_path(cwd, "node_modules/") == cwd / "node_modules"
    assert icloud_hooks.normalize_path(cwd, "/a//b/") == Path("/a/b")


def test_mark_path_marks_only_excluded_basenames(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An excluded basename is marked, while near misses and other roots are not."""
    home = tmp_path
    config = _config()
    root = home / _MANAGED_ROOT
    matched = root / "project/node_modules"
    near = root / "project/node_modules_extra"
    other = root / "project/src"
    unmanaged = home / "elsewhere/node_modules"
    for path in (matched, near, other, unmanaged):
        path.mkdir(parents=True)
    calls = _xattr_runner(monkeypatch)

    for path in (matched, near, other, unmanaged):
        icloud_hooks.mark_path(path, config, home)

    attribute = icloud_exclusions.ATTRIBUTE
    assert calls == [
        (_support.XATTR, "-p", attribute, str(matched)),
        (_support.XATTR, "-w", attribute, "1", str(matched)),
    ]


def test_mark_path_normalizes_parent_segments_before_probing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Parent segments collapse before the managed-root check and xattr probe."""
    home = tmp_path
    config = _config()
    root = home / _MANAGED_ROOT
    matched = root / "node_modules"
    matched.mkdir(parents=True)
    calls = _xattr_runner(monkeypatch)
    unnormalized = matched / ".." / "node_modules"

    icloud_hooks.mark_path(unnormalized, config, home)

    attribute = icloud_exclusions.ATTRIBUTE
    assert calls == [
        (_support.XATTR, "-p", attribute, str(matched)),
        (_support.XATTR, "-w", attribute, "1", str(matched)),
    ]


def test_mark_path_skips_an_existing_mark_of_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An existing value of one writes only the unchanged plain and event records."""
    home = tmp_path
    config = _config()
    target = home / _MANAGED_ROOT / "node_modules"
    target.mkdir(parents=True)
    calls = _xattr_runner(monkeypatch, marks={target: " 1 \n"})

    icloud_hooks.mark_path(target, config, home)

    assert calls == [(_support.XATTR, "-p", icloud_exclusions.ATTRIBUTE, str(target))]
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""
    records = _plain_records(tmp_path)
    assert [(record.level, record.message) for record in records] == [
        ("notice", f"unchanged {target}")
    ]
    events = _event_records(tmp_path)
    assert events == [
        activity.ICloudTarget(
            timestamp=events[0].timestamp,
            path=str(target),
            outcome="unchanged",
            message=f"unchanged {target}",
        )
    ]


def test_mark_path_changed_prints_and_logs_target(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A successful write prints the marked notice and logs plain plus target records."""
    home = tmp_path
    config = _config()
    target = home / _MANAGED_ROOT / "node_modules"
    target.mkdir(parents=True)
    calls = _xattr_runner(monkeypatch)

    icloud_hooks.mark_path(target, config, home)

    attribute = icloud_exclusions.ATTRIBUTE
    assert calls == [
        (_support.XATTR, "-p", attribute, str(target)),
        (_support.XATTR, "-w", attribute, "1", str(target)),
    ]
    captured = capsys.readouterr()
    assert captured.out == f"nucleus: iCloud: marked {target}\n"
    assert captured.err == ""
    records = _plain_records(tmp_path)
    assert [(record.level, record.message) for record in records] == [
        ("notice", f"marked {target}")
    ]
    events = _event_records(tmp_path)
    assert events == [
        activity.ICloudTarget(
            timestamp=events[0].timestamp,
            path=str(target),
            outcome="changed",
            message=f"marked {target}",
        )
    ]


def test_mark_path_failure_prints_and_logs_error_event(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A failed write prints an iCloud error and appends the error event."""
    home = tmp_path
    config = _config()
    target = home / _MANAGED_ROOT / "node_modules"
    target.mkdir(parents=True)
    calls = _xattr_runner(monkeypatch, write_status=1)

    icloud_hooks.mark_path(target, config, home)

    attribute = icloud_exclusions.ATTRIBUTE
    assert calls == [
        (_support.XATTR, "-p", attribute, str(target)),
        (_support.XATTR, "-w", attribute, "1", str(target)),
    ]
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == (
        f"nucleus: iCloud: error: failed to mark iCloud exclusion for {target}\n"
    )
    records = _plain_records(tmp_path)
    assert [(record.level, record.message) for record in records] == [
        ("error", f"failed to mark iCloud exclusion for {target}")
    ]
    events = _event_records(tmp_path)
    assert events == [
        activity.ICloudTarget(
            timestamp=events[0].timestamp,
            path=str(target),
            outcome="error",
            message=f"failed to mark iCloud exclusion for {target}",
        )
    ]


def test_recursive_scan_prunes_matched_directories(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Matched directories are marked and never descended into."""
    home = tmp_path
    config = _config()
    root = home / _MANAGED_ROOT
    outer = root / "project/node_modules"
    inner = outer / "nested/node_modules"
    deep = root / "project/src/node_modules"
    near = root / "project/src/node_modules_extra"
    for path in (inner, deep, near):
        path.mkdir(parents=True)
    calls = _xattr_runner(monkeypatch)

    icloud_hooks.scan_recursive(root, config, home)

    attribute = icloud_exclusions.ATTRIBUTE
    probed = {call[3] for call in calls if call[1] == "-p"}
    written = {call[4] for call in calls if call[1] == "-w"}
    assert probed == {str(outer), str(deep)}
    assert written == {str(outer), str(deep)}
    assert len(calls) == 4
    assert all(call[0] == _support.XATTR and call[2] == attribute for call in calls)


def test_recursive_scan_records_scan_events_and_plain_target_outcomes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Recursive scans log scan start/end events and target outcomes without target events."""
    home = tmp_path
    config = _config()
    root = home / _MANAGED_ROOT
    changed = root / "project/new/node_modules"
    unchanged = root / "project/old/node_modules"
    for path in (changed, unchanged):
        path.mkdir(parents=True)
    _xattr_runner(monkeypatch, marks={unchanged: "1"})

    icloud_hooks.scan_recursive(root, config, home)

    captured = capsys.readouterr()
    assert captured.out == f"nucleus: iCloud: marked {changed}\n"
    assert captured.err == ""
    records = _plain_records(tmp_path)
    assert {(record.level, record.message) for record in records} == {
        ("notice", f"marked {changed}"),
        ("notice", f"unchanged {unchanged}"),
    }
    events = _scan_records(tmp_path)
    assert len(events) == 2
    assert [event.phase for event in events] == ["start", "end"]
    assert events[0].roots == 1
    assert events[1].roots == 1
    assert events[1].scanned == 2
    assert events[1].changed == 1
    assert events[1].unchanged == 1
    assert events[1].errors == 0


def test_recursive_scan_counts_target_errors(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A failed recursive mark still records the target error and end error count."""
    home = tmp_path
    config = _config()
    root = home / _MANAGED_ROOT
    target = root / "project/node_modules"
    target.mkdir(parents=True)
    _xattr_runner(monkeypatch, write_status=1)

    icloud_hooks.scan_recursive(root, config, home)

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == (
        f"nucleus: iCloud: error: failed to mark iCloud exclusion for {target}\n"
    )
    records = _plain_records(tmp_path)
    assert [(record.level, record.message) for record in records] == [
        ("error", f"failed to mark iCloud exclusion for {target}")
    ]
    events = _scan_records(tmp_path)
    assert [event.phase for event in events] == ["start", "end"]
    assert events[1].scanned == 1
    assert events[1].errors == 1
    assert events[1].changed == 0


def test_immediate_scan_records_target_events(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Immediate scans record target events and no scan start/end events."""
    home = tmp_path
    config = _config()
    root = home / _MANAGED_ROOT
    target = root / "node_modules"
    target.mkdir(parents=True)
    _xattr_runner(monkeypatch)

    icloud_hooks.scan_immediate(root, config, home)

    events = _event_records(tmp_path)
    assert events == [
        activity.ICloudTarget(
            timestamp=events[0].timestamp,
            path=str(target),
            outcome="changed",
            message=f"marked {target}",
        )
    ]


def test_recursive_scan_marks_matching_root_and_prunes_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The scan root itself is considered and pruned when its name matches."""
    home = tmp_path
    config = _config()
    root = home / _MANAGED_ROOT / "node_modules"
    nested = root / "nested/node_modules"
    nested.mkdir(parents=True)
    calls = _xattr_runner(monkeypatch)

    icloud_hooks.scan_recursive(root, config, home)

    attribute = icloud_exclusions.ATTRIBUTE
    assert calls == [
        (_support.XATTR, "-p", attribute, str(root)),
        (_support.XATTR, "-w", attribute, "1", str(root)),
    ]


def test_recursive_scan_does_not_follow_directory_symlinks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A symlinked directory is not walked even when it points inside home."""
    home = tmp_path
    config = _config()
    root = home / _MANAGED_ROOT
    root.mkdir(parents=True)
    target = home / "outside/node_modules"
    target.mkdir(parents=True)
    (root / "linked").symlink_to(target, target_is_directory=True)
    root_link = root / "node_modules"
    root_link.symlink_to(target, target_is_directory=True)
    calls = _xattr_runner(monkeypatch)

    icloud_hooks.scan_recursive(root, config, home)
    icloud_hooks.scan_recursive(root_link, config, home)

    assert calls == []
    events = _scan_records(tmp_path)
    assert [event.phase for event in events] == ["start", "end"]
    assert events[1].scanned == 0


def test_immediate_scan_checks_pwd_and_depth_one_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The prompt scan marks direct children without a recursive walk."""
    home = tmp_path
    config = _config()
    root = home / _MANAGED_ROOT
    direct = root / "node_modules"
    deep = root / "project/node_modules"
    deep.mkdir(parents=True)
    direct.mkdir(parents=True)
    calls = _xattr_runner(monkeypatch)

    icloud_hooks.scan_immediate(root, config, home)

    attribute = icloud_exclusions.ATTRIBUTE
    assert calls == [
        (_support.XATTR, "-p", attribute, str(direct)),
        (_support.XATTR, "-w", attribute, "1", str(direct)),
    ]


def test_immediate_scan_marks_matching_pwd_itself(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A prompt directory whose own basename is excluded is marked too."""
    home = tmp_path
    config = _config()
    root = home / _MANAGED_ROOT / "node_modules"
    (root / "nested").mkdir(parents=True)
    calls = _xattr_runner(monkeypatch)

    icloud_hooks.scan_immediate(root, config, home)

    attribute = icloud_exclusions.ATTRIBUTE
    assert calls == [
        (_support.XATTR, "-p", attribute, str(root)),
        (_support.XATTR, "-w", attribute, "1", str(root)),
    ]


def test_scans_noop_outside_managed_roots_or_without_names(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Outside managed roots or with no excluded names nothing runs."""
    home = tmp_path
    root = home / _MANAGED_ROOT
    outside = home / "elsewhere/node_modules"
    matched = root / "node_modules"
    outside.mkdir(parents=True)
    matched.mkdir(parents=True)
    calls = _xattr_runner(monkeypatch)
    config = _config()
    empty = _config(names=())

    icloud_hooks.scan_recursive(outside, config, home)
    icloud_hooks.scan_immediate(outside, config, home)
    icloud_hooks.scan_recursive(root, empty, home)
    icloud_hooks.scan_immediate(root, empty, home)

    assert calls == []


def test_run_mkdir_mark_marks_matching_directories(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The mark helper scans arguments without running any mkdir."""
    home = tmp_path
    root = home / _MANAGED_ROOT
    cwd = root / "project"
    relative = cwd / "node_modules"
    absolute = root / "other/node_modules"
    option_named = cwd / "-p"
    for path in (relative, absolute, option_named):
        path.mkdir(parents=True)
    calls = _xattr_runner(monkeypatch)

    status = icloud_hooks.run_mkdir_mark(
        cwd,
        ("-p", "node_modules/", str(absolute)),
        environment=_environment('["node_modules", "-p"]'),
        home=home,
    )

    attribute = icloud_exclusions.ATTRIBUTE
    assert status == 0
    assert calls == [
        (_support.XATTR, "-p", attribute, str(relative)),
        (_support.XATTR, "-w", attribute, "1", str(relative)),
        (_support.XATTR, "-p", attribute, str(absolute)),
        (_support.XATTR, "-w", attribute, "1", str(absolute)),
    ]


def test_run_mkdir_mark_with_missing_config_is_a_noop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without iCloud markers the mark helper scans nothing."""
    cwd = tmp_path / _MANAGED_ROOT / "project"
    (cwd / "node_modules").mkdir(parents=True)
    calls = _xattr_runner(monkeypatch)

    assert (
        icloud_hooks.run_mkdir_mark(
            cwd,
            ("node_modules",),
            environment=_environment("", ""),
            home=tmp_path,
        )
        == 0
    )
    assert calls == []


def test_run_mkdir_mark_with_malformed_config_reports_error_and_returns_success(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Malformed config is reported without failing the mark helper."""
    home = tmp_path
    cwd = home / _MANAGED_ROOT / "project"
    (cwd / "node_modules").mkdir(parents=True)
    calls = _xattr_runner(monkeypatch)

    status = icloud_hooks.run_mkdir_mark(
        cwd,
        ("node_modules",),
        environment=_environment("not-json"),
        home=home,
    )

    assert status == 0
    assert calls == []
    assert capsys.readouterr().err.startswith(
        f"nucleus: iCloud: error: {icloud_hooks.EXCLUDED_NAMES_VARIABLE}: invalid JSON"
    )


def test_run_mkdir_mark_never_creates_directories(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The mark helper only marks existing matching paths and never runs mkdir."""
    home = tmp_path
    cwd = home / _MANAGED_ROOT / "project"
    cwd.mkdir(parents=True)
    target = cwd / "node_modules"
    calls = _xattr_runner(monkeypatch)

    assert (
        icloud_hooks.run_mkdir_mark(
            cwd,
            ("node_modules",),
            environment=_environment(),
            home=home,
        )
        == 0
    )
    assert not target.exists()
    assert all(call[1] == "-p" for call in calls)


def test_run_hook_missing_config_is_a_noop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without configured env variables every hook event does nothing."""
    home = tmp_path
    target = home / _MANAGED_ROOT / "node_modules"
    target.mkdir(parents=True)
    calls = _xattr_runner(monkeypatch)

    for event in ("startup", "chpwd", "precmd"):
        assert icloud_hooks.run_hook(event, target, environment={}, home=home) == 0

    assert calls == []


@pytest.mark.parametrize("event", ["startup", "chpwd", "precmd"])
def test_run_hook_malformed_config_reports_error_and_returns_zero(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    event: str,
) -> None:
    """Malformed config reports a clear error and never crashes the hook."""
    home = tmp_path
    target = home / _MANAGED_ROOT / "node_modules"
    target.mkdir(parents=True)
    calls = _xattr_runner(monkeypatch)
    environment = _environment('["node_modules"]', "bad-json")

    assert icloud_hooks.run_hook(event, target, environment=environment, home=home) == 0
    assert calls == []
    assert capsys.readouterr().err.startswith(
        f"nucleus: iCloud: error: {icloud_hooks.MANAGED_ROOTS_VARIABLE}: invalid JSON"
    )


def test_hook_verb_runs_icloud_scan_for_each_event(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The nucleus utils shell hook verb reaches the iCloud scans."""
    home = tmp_path
    root = home / _MANAGED_ROOT
    target = root / "node_modules"
    target.mkdir(parents=True)
    monkeypatch.setattr(_support, "home", lambda: home)
    for name, value in _environment().items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(shell_startup.shutil, "which", lambda _name: None)
    calls = _xattr_runner(monkeypatch)
    attribute = icloud_exclusions.ATTRIBUTE

    for event in ("startup", "chpwd", "precmd"):
        calls.clear()
        assert invoke_utils(shell, ("hook", event, str(root))) == 0
        assert calls == [
            (_support.XATTR, "-p", attribute, str(target)),
            (_support.XATTR, "-w", attribute, "1", str(target)),
        ]
        capsys.readouterr()


def test_zsh_mkdir_mark_verb_marks_matches_without_mkdir(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The nucleus utils shell zsh-mkdir-mark verb marks matches without mkdir."""
    home = tmp_path
    cwd = home / _MANAGED_ROOT / "project"
    target = cwd / "node_modules"
    target.mkdir(parents=True)
    monkeypatch.setattr(_support, "home", lambda: home)
    for name, value in _environment().items():
        monkeypatch.setenv(name, value)

    def fail_exec(*_args: object, **_kwargs: object) -> object:
        """Fail if the mark verb attempts to execute mkdir."""
        raise AssertionError("zsh-mkdir-mark must not exec mkdir")

    monkeypatch.setattr(shell_startup.os, "execve", fail_exec)
    calls = _xattr_runner(monkeypatch)
    attribute = icloud_exclusions.ATTRIBUTE

    assert invoke_utils(shell, ("zsh-mkdir-mark", str(cwd), "node_modules")) == 0
    assert calls == [
        (_support.XATTR, "-p", attribute, str(target)),
        (_support.XATTR, "-w", attribute, "1", str(target)),
    ]


def test_zsh_mkdir_verb_is_removed(capsys: pytest.CaptureFixture[str]) -> None:
    """The retired zsh-mkdir verb is rejected as an unknown command."""
    assert invoke_utils(shell, ("zsh-mkdir", "/tmp", "-p", "node_modules")) == 2
    assert capsys.readouterr().err != ""


def test_activation_scan_records_scan_events_and_plain_target_outcomes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The activation scan logs scan start/end events and plain target outcomes only."""
    home = tmp_path
    root = home / _MANAGED_ROOT
    changed = root / "a/skip"
    unchanged = root / "b/skip"
    for path in (changed, unchanged):
        path.mkdir(parents=True)
    monkeypatch.setattr(_support, "home", lambda: home)
    _run_runner(monkeypatch, marks={unchanged: "1"})

    status = icloud_exclusions.run(
        ("jq", "find", json.dumps(["skip"]), json.dumps([_MANAGED_ROOT]))
    )

    assert status == 0
    captured = capsys.readouterr()
    assert captured.out.startswith(
        f"{icloud_exclusions.NAME}: iCloud exclusion applied to 1 directories in "
    )
    assert captured.err == ""
    records = _plain_records(tmp_path)
    assert {(record.level, record.message) for record in records} == {
        ("notice", f"marked {changed}"),
        ("notice", f"unchanged {unchanged}"),
    }
    events = _scan_records(tmp_path)
    assert len(events) == 2
    assert [event.phase for event in events] == ["start", "end"]
    assert events[0].roots == 1
    assert events[1].roots == 1
    assert events[1].scanned == 2
    assert events[1].changed == 1
    assert events[1].unchanged == 1
    assert events[1].errors == 0


def test_activation_scan_is_silent_when_nothing_changed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An already marked activation scan writes no terminal summary."""
    home = tmp_path
    root = home / _MANAGED_ROOT
    unchanged = root / "b/skip"
    unchanged.mkdir(parents=True)
    monkeypatch.setattr(_support, "home", lambda: home)
    _run_runner(monkeypatch, marks={unchanged: "1"})

    status = icloud_exclusions.run(
        ("jq", "find", json.dumps(["skip"]), json.dumps([_MANAGED_ROOT]))
    )

    assert status == 0
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""
    records = _plain_records(tmp_path)
    assert [(record.level, record.message) for record in records] == [
        ("notice", f"unchanged {unchanged}")
    ]
    events = _scan_records(tmp_path)
    assert [event.phase for event in events] == ["start", "end"]
    assert events[1].changed == 0
    assert events[1].unchanged == 1
    assert events[1].errors == 0


def test_activation_scan_failure_hard_fails_with_icloud_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A failed activation xattr write reports an iCloud error and fails the step."""
    home = tmp_path
    root = home / _MANAGED_ROOT
    target = root / "a/skip"
    target.mkdir(parents=True)
    monkeypatch.setattr(_support, "home", lambda: home)
    _run_runner(monkeypatch, write_status=1)

    with pytest.raises(_support.ActivationError):
        icloud_exclusions.run(
            ("jq", "find", json.dumps(["skip"]), json.dumps([_MANAGED_ROOT]))
        )

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == (
        f"nucleus: iCloud: error: failed to mark iCloud exclusion for {target}\n"
    )
    records = _plain_records(tmp_path)
    assert [(record.level, record.message) for record in records] == [
        ("error", f"failed to mark iCloud exclusion for {target}")
    ]
    events = _scan_records(tmp_path)
    assert [event.phase for event in events] == ["start", "end"]
    assert events[1].scanned == 1
    assert events[1].changed == 0
    assert events[1].errors == 1


def test_support_capture_hides_xattr_children_without_running_trace(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """xattr capture runs hidden with a background reason while normal runs stay live."""
    calls: list[tuple[tuple[str, ...], dict[str, object]]] = []

    def fake(argv: Sequence[str], **options: object) -> process.Completed:
        """Record one stream invocation and report success."""
        calls.append((tuple(argv), options))
        return process.Completed(argv=tuple(argv), returncode=0, stdout="", stderr="")

    monkeypatch.setattr(_support.stream, "run", fake)

    assert (
        _support.capture((_support.XATTR, "-p", "a", "/x"), label="iCloud").returncode
        == 0
    )
    assert calls[0][1] == {
        "display": stream.Display.HIDDEN,
        "reason": stream.HiddenReason.BACKGROUND,
        "label": "iCloud",
        "env": None,
        "check": False,
    }
    assert _support.run(("/bin/echo",)).returncode == 0
    assert calls[1][1]["display"] is stream.Display.LIVE
    assert calls[1][1]["label"] == "echo"


def test_support_capture_runs_children_silently(
    capfd: pytest.CaptureFixture[str],
) -> None:
    """Hidden child capture returns output without printing child lines."""
    script = (
        "import sys; sys.stdout.write('out-marker\\n'); "
        "sys.stderr.write('err-marker\\n')"
    )
    completed = _support.capture((sys.executable, "-c", script))
    printed = capfd.readouterr()
    assert completed.returncode == 0
    assert completed.stdout == f"out-marker{os.linesep}"
    assert completed.stderr == f"err-marker{os.linesep}"
    assert printed.out == ""
    assert printed.err == ""


def test_zsh_mkdir_mark_verb_requires_cwd(capsys: pytest.CaptureFixture[str]) -> None:
    """A missing cwd prints the `shell` usage and fails."""
    assert invoke_utils(shell, ("zsh-mkdir-mark",)) == 2
    assert capsys.readouterr().err != ""
