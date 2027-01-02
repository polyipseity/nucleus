"""Hermes restore guard, apply-only restore gating, and the keep-20 contract.

Fixtures only: no case touches this host's live Hermes home. The static checks
cover the documentation, module markers, Windows gate reference, and service
registry wiring; the POSIX activation script and shell restore guard run against
temporary homes.
"""

import json
import os
import re
import shlex
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import cast

import pytest

from tests.scripts_support import (
    REPO_ROOT,
    capture,
    environment,
    nucleus_command,
    require_tool,
)

"""Public API of this test module (empty)."""
__all__ = ()

"""The owner implementation of ``hermes-restore`` and backup wrappers."""
_OWNER = REPO_ROOT / "src/nucleus_utils/hermes.py"

"""The module that carries the restore gate and config provisioning."""
_MODULE = REPO_ROOT / "src/nucleus_utils/hermes-agent.nix"

"""The files that state the upstream keep-20 retention contract."""
_KEEP20_FILES = (
    "src/nucleus_utils/hermes.py",
    "src/nucleus_macos/platform/launchd-agents.nix",
    "src/nucleus_nixos/platform/default.nix",
    "src/nucleus_windows/host/system/scheduler.dsc.yml",
    "src/nucleus_macos/host/MANUAL.md",
    "src/nucleus_nixos/host/MANUAL.md",
    "src/nucleus_windows/host/MANUAL.md",
)

"""Stale wording the keep-20 check rejects."""
_STALE_RETENTION = (
    "under upstream retention",
    "with its own retention",
    "keeps its own snapshots",
)


def _reset(path: Path) -> None:
    """Truncate a capture log."""
    path.write_text("", encoding="utf-8")


def _write_restore_stub(tmp_path: Path, bin_dir: Path, log: Path) -> None:
    """Write a fake ``hermes`` that logs each argv item on its own line."""
    bin_dir.mkdir(parents=True, exist_ok=True)
    stub = tmp_path / "hermes-stub.py"
    stub.write_text(
        "import os\n"
        "import sys\n"
        "from pathlib import Path\n"
        "with Path(os.environ['HERMES_TEST_LOG']).open('a', encoding='utf-8') as f:\n"
        "    for arg in sys.argv[1:]:\n"
        "        f.write(arg + '\\n')\n"
        "print('hermes-stub-stdout', flush=True)\n"
        "sys.stderr.write('hermes-stub-stderr\\n')\n",
        encoding="utf-8",
    )
    if sys.platform == "win32":
        wrapper = bin_dir / "hermes.cmd"
        wrapper.write_text(
            f'@echo off\r\n"{sys.executable}" "{stub}" %*\r\n',
            encoding="utf-8",
            newline="",
        )
    else:
        wrapper = bin_dir / "hermes"
        wrapper.write_text(
            "#!/bin/sh\n"
            f'exec {shlex.quote(sys.executable)} {shlex.quote(str(stub))} "$@"\n',
            encoding="utf-8",
        )
        wrapper.chmod(0o700)


def _restore_env(
    home: Path, hermes_home: Path, bin_dir: Path, log: Path
) -> dict[str, str]:
    """Build the isolated environment for one restore invocation."""
    base = os.environ.get("PATH", "")
    path = f"{bin_dir}{os.pathsep}{base}" if base else str(bin_dir)
    return environment(
        HOME=str(home),
        USERPROFILE=str(home),
        HERMES_HOME=str(hermes_home),
        HERMES_TEST_LOG=str(log),
        PATH=path,
    )


def test_quick_keep_20_is_stated_without_stale_retention_wording() -> None:
    """The owner, platform comments, and host MANUALs state upstream keep 20."""
    for rel in _KEEP20_FILES:
        text = (REPO_ROOT / rel).read_text(encoding="utf-8")
        assert "keep 20" in text, f"{rel} does not document upstream keep 20"
        for stale in _STALE_RETENTION:
            assert stale not in text, f"{rel} still says '{stale}'"


def test_restore_refuses_newer_live_state_and_force_overrides(
    tmp_path: Path,
) -> None:
    """The newest full archive imports only when not older than live state."""
    home = tmp_path / "home"
    hermes_home = home / ".hermes"
    backup_dir = home / "data" / "hermes-agent" / "backups"
    bin_dir = tmp_path / "bin"
    log = tmp_path / "hermes-args.log"
    for directory in (hermes_home, backup_dir, bin_dir):
        directory.mkdir(parents=True, exist_ok=True)
    _reset(log)
    _write_restore_stub(tmp_path, bin_dir, log)
    older = backup_dir / "hermes-backup-full-20260101-000000.zip"
    newer = backup_dir / "hermes-backup-full-20260102-000000.zip"
    older.write_text("fixture\n", encoding="utf-8")
    newer.write_text("fixture\n", encoding="utf-8")
    os.utime(older, (1_000_000, 1_000_000))
    os.utime(newer, (2_000_000, 2_000_000))
    state_db = hermes_home / "state.db"
    state_db.write_text("fixture\n", encoding="utf-8")
    os.utime(state_db, (3_000_000, 3_000_000))
    env = _restore_env(home, hermes_home, bin_dir, log)

    refused = nucleus_command("utils", ("hermes-restore",), env=env)
    output = refused.stdout + refused.stderr
    assert refused.returncode != 0, "restore exited zero with newer state"
    assert log.read_text(encoding="utf-8") == "", "refused restore called import"
    assert "newer" in output, output

    os.utime(state_db, (1_000_000, 1_000_000))
    _reset(log)
    accepted = nucleus_command("utils", ("hermes-restore",), env=env)
    assert accepted.returncode == 0, accepted.stdout + accepted.stderr
    assert log.read_text(encoding="utf-8").splitlines() == [
        "import",
        str(newer),
        "--force",
    ], log.read_text(encoding="utf-8")

    os.utime(state_db, (3_000_000, 3_000_000))
    _reset(log)
    forced = nucleus_command("utils", ("hermes-restore", "--force"), env=env)
    assert forced.returncode == 0, forced.stdout + forced.stderr


def test_hermes_streams_user_commands(tmp_path: Path) -> None:
    """Backup and restore stream both child channels live under their labels."""
    home = tmp_path / "home"
    hermes_home = home / ".hermes"
    backup_dir = home / "data" / "hermes-agent" / "backups"
    bin_dir = tmp_path / "bin"
    log = tmp_path / "hermes-args.log"
    for directory in (hermes_home, backup_dir, bin_dir):
        directory.mkdir(parents=True, exist_ok=True)
    _reset(log)
    _write_restore_stub(tmp_path, bin_dir, log)
    archive = backup_dir / "hermes-backup-full-20260101-000000.zip"
    archive.write_text("fixture\n", encoding="utf-8")
    env = _restore_env(home, hermes_home, bin_dir, log)

    restore = nucleus_command("utils", ("hermes-restore",), env=env)
    assert restore.returncode == 0, restore.stdout + restore.stderr
    assert restore.stderr.startswith("hermes-restore: hermes-stub-stderr")
    assert "hermes-restore: hermes-stub-stdout" in restore.stdout
    assert "hermes-restore: hermes-stub-stderr" in restore.stderr

    _reset(log)
    backup = nucleus_command("utils", ("hermes-backup", "quick"), env=env)
    assert backup.returncode == 0, backup.stdout + backup.stderr
    assert backup.stderr.startswith("hermes-backup: hermes-stub-stderr")
    assert "hermes-backup: hermes-stub-stdout" in backup.stdout
    assert "hermes-backup: hermes-stub-stderr" in backup.stderr


def test_windows_manual_names_the_one_restore_implementation() -> None:
    """Windows documents the one restore verb, and the package implements it."""
    manual = (REPO_ROOT / "src/nucleus_windows/host/MANUAL.md").read_text(
        encoding="utf-8"
    )
    owner = _OWNER.read_text(encoding="utf-8")
    assert "nucleus utils hermes-restore" in manual, (
        "Windows MANUAL does not name the restore command"
    )
    assert "def run_restore" in owner, "the restore verb has no implementation"


def test_config_yaml_is_a_local_file_and_soul_is_not_seeded() -> None:
    """Provisioning deploys both local config files and leaves SOUL to Hermes."""
    text = _MODULE.read_text(encoding="utf-8")
    required = (
        '"$HOME/.hermes/config.yaml"',
        '"$HOME/.hermes/profiles/gateway/config.yaml"',
    )
    missing = [line for line in required if line not in text]
    starts = list(
        re.finditer(r"^  home\.activation\.([A-Za-z0-9_]+)\s*=", text, re.MULTILINE)
    )
    seed = next(
        (
            text[
                match.end() : starts[i + 1].start()
                if i + 1 < len(starts)
                else len(text)
            ]
            for i, match in enumerate(starts)
            if match.group(1) == "seedHermesUserConfig"
        ),
        None,
    )
    assert seed is not None, "no seedHermesUserConfig activation entry"
    assert "hermesConfigShell" in seed, "seed does not run the config deployment block"
    assert "symlinks seed-writable" not in seed, (
        "the gateway cannot read a checkout symlink through iCloud Drive"
    )
    assert not missing, "missing provisioning: " + ", ".join(missing)
    assert '_seed_local "$HOME/.hermes/config.yaml"' not in text, (
        "config.yaml is still copied as a local file"
    )
    for rel in ("SOUL.md", "profiles/gateway/SOUL.md"):
        assert f'_seed_local "$HOME/.hermes/{rel}"' not in text, (
            f"activation seeds Hermes-owned {rel}"
        )
    assert 'selectFile "hermes" "SOUL.md"' not in text, (
        "activation selects Hermes-owned SOUL.md for seeding"
    )


def test_hermes_home_is_created_as_a_real_directory() -> None:
    """The prepare step creates ``~/.hermes`` without a symlink target."""
    assert 'mkdir -p "${config.home.homeDirectory}/.hermes"' in _MODULE.read_text(
        encoding="utf-8"
    ), "no mkdir for ~/.hermes"


def test_both_backup_oneshots_are_registered_on_all_three_hosts() -> None:
    """Both backup jobs are user-scoped timers on every host."""
    loaded: object = json.loads(
        (REPO_ROOT / "src/nucleus_svc/services.json").read_text(encoding="utf-8")
    )
    assert isinstance(loaded, Mapping), "services.json is not an object"
    services = cast("Mapping[str, object]", loaded)
    kinds = (
        ("MacBook", "macos-launchctl"),
        ("NixOS", "nixos-systemctl"),
        ("Windows", "windows-schtask"),
    )
    for name in ("hermes-backup-full", "hermes-backup-quick"):
        raw_entry = services.get(name)
        assert isinstance(raw_entry, Mapping), f"{name} is absent from services.json"
        entry = cast("Mapping[str, object]", raw_entry)
        assert entry.get("firing") == "timer", f"{name} is not a timer oneshot"
        logging = entry.get("logging")
        assert isinstance(logging, Mapping), f"{name} has no logging block"
        logging_map = cast("Mapping[str, object]", logging)
        assert logging_map.get("capture") == "all", f"{name} does not capture logs"
        dirs = logging_map.get("dirs")
        assert isinstance(dirs, Mapping), f"{name} logging has no dirs"
        assert cast("Mapping[str, object]", dirs).get("user") == [name], (
            f"{name} logging dir is {dirs}"
        )
        hosts = entry.get("hosts")
        assert isinstance(hosts, Mapping), f"{name} has no hosts block"
        hosts_map = cast("Mapping[str, object]", hosts)
        for host, expected_type in kinds:
            raw_host = hosts_map.get(host, {})
            assert isinstance(raw_host, Mapping), f"{name}/{host} bad entry"
            host_entry = cast("Mapping[str, object]", raw_host)
            assert host_entry.get("type") == expected_type, (
                f"{name}/{host}: type is {host_entry.get('type')}"
            )
            assert host_entry.get("scope") == "user", (
                f"{name}/{host}: scope is {host_entry.get('scope')}"
            )
    mac = (REPO_ROOT / "src/nucleus_macos/platform/launchd-agents.nix").read_text(
        encoding="utf-8"
    )
    nixos = (REPO_ROOT / "src/nucleus_nixos/platform/default.nix").read_text(
        encoding="utf-8"
    )
    windows = (
        REPO_ROOT / "src/nucleus_windows/host/system/scheduler.dsc.yml"
    ).read_text(encoding="utf-8")
    for name in ("hermes-backup-full", "hermes-backup-quick"):
        assert name in mac and name in nixos and name in windows, (
            f"{name} is missing a platform unit"
        )


def _extract_restore_gate(destination: Path) -> None:
    """Extract the marked restore shell block, dedented four spaces."""
    text = _MODULE.read_text(encoding="utf-8")
    begin = "# hermes-restore-shell-begin"
    end = "# hermes-restore-shell-end"
    assert begin in text and end in text, "module has no restore gate markers"
    body = text[text.index(begin) : text.index(end) + len(end)]
    lines = [line.removeprefix("    ") for line in body.splitlines()]
    destination.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _extract_prepare_guard(destination: Path) -> str:
    """Extract the POSIX prepare body and substitute HOME for the Nix home path."""
    text = _MODULE.read_text(encoding="utf-8")
    block = text[
        text.index("home.activation.prepareHermesProfileDirs") : text.index(
            "home.activation.seedHermesUserConfig"
        )
    ]
    body = re.search(r"entryBefore.*?''(.*?)''", block, re.DOTALL)
    assert body is not None, "prepare block has no shell body"
    captured = body.group(1)
    assert isinstance(captured, str), "prepare block capture is not text"
    shell = captured.replace("${config.home.homeDirectory}", "$HOME")
    destination.write_text(shell + "\n", encoding="utf-8")
    return shell


def test_restore_gate_extracts_from_module(tmp_path: Path) -> None:
    """The activation module carries the marked restore shell block."""
    gate = tmp_path / "restore-gate.sh"
    _extract_restore_gate(gate)
    text = gate.read_text(encoding="utf-8")
    assert text.startswith("# hermes-restore-shell-begin"), text[:40]
    assert '"$nucleus_command" utils hermes-restore' in text, text


def test_prepare_guard_extracts_from_module(tmp_path: Path) -> None:
    """The activation prepare body extracts with the home path substituted."""
    guard = tmp_path / "prepare-guard.sh"
    shell = _extract_prepare_guard(guard)
    assert 'mkdir -p "$HOME/.hermes"' in shell, shell
    assert '"$HOME/.hermes/profiles/gateway"' in shell, shell
    assert guard.read_text(encoding="utf-8").strip() == shell.strip()


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the restore gate is the POSIX activation shell block",
)
def test_restore_gate_skips_missing_archive_or_existing_state(
    tmp_path: Path,
) -> None:
    """The activation gate calls restore only for a fresh home with an archive."""
    sh = require_tool("sh")
    gate = tmp_path / "restore-gate.sh"
    _extract_restore_gate(gate)
    stub_bin = tmp_path / "bin"
    stub_bin.mkdir()
    call_log = tmp_path / "call.log"
    _reset(call_log)
    stub_restore = tmp_path / "stub-restore.sh"
    stub_restore.write_text(
        "#!/bin/sh\nset -eu\nprintf 'restore\\n' >> \"$HERMES_TEST_LOG\"\n",
        encoding="utf-8",
    )
    stub_restore.chmod(0o700)
    # The gate checks for a hermes CLI on PATH before calling the helper.
    hermes = stub_bin / "hermes"
    hermes.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    hermes.chmod(0o700)
    base = os.environ.get("PATH", "")
    path = f"{stub_bin}{os.pathsep}{base}" if base else str(stub_bin)

    empty_home = tmp_path / "empty-home"
    (empty_home / ".hermes").mkdir(parents=True)
    backups = empty_home / "data" / "hermes-agent" / "backups"
    backups.mkdir(parents=True)
    (backups / "hermes-backup-full-20260104-000000.zip").write_text(
        "fixture\n", encoding="utf-8"
    )

    def run_gate(home: Path) -> str:
        """Run the extracted gate against one temporary home and return its log."""
        completed = capture(
            (sh, str(gate), str(home / ".hermes"), str(stub_restore)),
            cwd=tmp_path,
            env=environment(
                HOME=str(home),
                HERMES_TEST_LOG=str(call_log),
                PATH=path,
            ),
        )
        assert completed.returncode == 0, completed.stdout + completed.stderr
        return call_log.read_text(encoding="utf-8")

    assert run_gate(empty_home).splitlines() == ["restore"], (
        "empty home with an archive did not call restore"
    )

    fresh_home = tmp_path / "fresh-home"
    (fresh_home / ".hermes").mkdir(parents=True)
    _reset(call_log)
    assert run_gate(fresh_home) == "", "fresh home with no archive called restore"

    (empty_home / ".hermes" / "state.db").write_text("fixture\n", encoding="utf-8")
    _reset(call_log)
    assert run_gate(empty_home) == "", "existing state.db called restore"


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the prepare guard is the POSIX activation shell block",
)
def test_posix_apply_refuses_old_hermes_symlink_with_remedy(tmp_path: Path) -> None:
    """An old ``~/.hermes`` symlink is refused and names the operator remedy."""
    sh = require_tool("sh")
    guard = tmp_path / "prepare-guard.sh"
    _extract_prepare_guard(guard)
    guard_home = tmp_path / "guard-home"
    guard_home.mkdir()
    (guard_home / ".hermes").symlink_to(tmp_path / "no-such-hermes-target")
    completed = capture(
        (sh, str(guard)),
        cwd=tmp_path,
        env=environment(HOME=str(guard_home)),
    )
    output = completed.stdout + completed.stderr
    assert completed.returncode != 0, "guard exited zero"
    assert re.search(r"symlink.*move it aside", output, re.DOTALL), output
