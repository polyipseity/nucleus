"""End-to-end resolution behavior of ``nucleus svc``.

A prefix-match registry entry resolves to concrete instance ids that list,
status, action, log, and verify all agree on. Fake launchctl, systemctl, and
journalctl binaries make the POSIX service-manager contracts deterministic.
"""

import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path

import pytest

from tests.scripts_support import (
    REPO_ROOT,
    environment,
    nucleus_command,
)

"""Public API of this test module (empty)."""
__all__ = ()

"""The covered launchd and systemd stubs are POSIX service-manager behavior."""
pytestmark = pytest.mark.skipif(
    sys.platform == "win32",
    reason="fake launchctl/systemctl/journalctl endpoints are POSIX-only",
)

"""The fake launchctl stub keeps loaded labels, gate state, and the invocation log in files."""
_LAUNCHCTL_STUB = """#!/usr/bin/env bash
_gate() { cat "${FAKE_GATE_FILE:?}" 2>/dev/null || printf 'enabled\\n'; }
_failing() { printf '%s\\n' "${FAKE_FAILING:-}" | tr ' ' '\\n' | grep -qxF "$1"; }
case "${1:-}" in
list)
  printf 'PID\\tStatus\\tLabel\\n'
  for _label in $(cat "${FAKE_LOADED:?}" 2>/dev/null); do printf '4242\\t0\\t%s\\n' "$_label"; done
  for _label in ${FAKE_FAILING:-}; do printf -- '-\\t113\\t%s\\n' "$_label"; done
  ;;
print)
  for _label in ${FAKE_FAILING:-}; do
    case "${2:-}" in
    *"$_label")
      printf 'Could not find service "%s" in domain\\n' "$_label"
      exit 113
      ;;
    esac
  done
  for _label in $(cat "${FAKE_LOADED:?}" 2>/dev/null); do
    case "${2:-}" in
    *"$_label")
      printf 'state = running\\n\\tpid = 4242\\n'
      exit 0
      ;;
    esac
  done
  printf 'state = not running\\n\\tlast exit code = 0\\n'
  exit 1
  ;;
print-disabled)
  printf '\\n\\tdisabled services = {\\n'
  for _label in $(cat "${FAKE_LOADED:?}" 2>/dev/null); do
    printf '\\t\\t"%s" => %s\\n' "$_label" "$(_gate)"
  done
  printf '\\t}\\n'
  ;;
disable | enable)
  printf '%s\\n' "$*" >>"${FAKE_LAUNCHCTL_LOG:?}"
  if [ "$1" = "disable" ]; then printf 'disabled' >"${FAKE_GATE_FILE:?}"; else printf 'enabled' >"${FAKE_GATE_FILE:?}"; fi
  ;;
bootout)
  printf '%s\\n' "$*" >>"${FAKE_LAUNCHCTL_LOG:?}"
  _target="${*: -1}"
  _kept=""
  for _label in $(cat "${FAKE_LOADED:?}" 2>/dev/null); do
    if [ "$(_gate)" = "disabled" ]; then
      case "$_target" in
      *"$_label") continue ;;
      esac
    fi
    _kept="${_kept:+$_kept }$_label"
  done
  printf '%s\\n' "$_kept" >"${FAKE_LOADED:?}"
  ;;
kill | bootstrap | start | kickstart)
  printf '%s\\n' "$*" >>"${FAKE_LAUNCHCTL_LOG:?}"
  ;;
*)
  exit 1
  ;;
esac
"""

"""The fake systemctl stub reports the configured units as running."""
_SYSTEMCTL_STUB = """#!/usr/bin/env bash
for _arg in "$@"; do
  case "$_arg" in
  list-units)
    for _unit in ${FAKE_UNITS:-}; do printf '%s loaded active running fake\\n' "$_unit"; done
    exit 0
    ;;
  is-active)
    printf 'active\\n'
    exit 0
    ;;
  is-enabled)
    printf 'enabled\\n'
    exit 0
    ;;
  show)
    printf 'MainPID=4242\\n'
    exit 0
    ;;
  esac
done
exit 1
"""

"""The fake journalctl stub records invocations and prints a line."""
_JOURNALCTL_STUB = """#!/usr/bin/env bash
printf '%s\\n' "$*" >>"${FAKE_JOURNALCTL_LOG:?}"
printf 'journald line for %s\\n' "$*"
"""


@dataclass(frozen=True, slots=True)
class _Workspace:
    """The stub repository, fake managers, home, and log state."""

    root: Path
    repo: Path
    bin_dir: Path
    home: Path
    log_dir: Path
    loaded_file: Path
    gate_file: Path
    launchctl_log: Path
    journalctl_log: Path

    def run_cli(
        self,
        *args: str,
        host: str = "MacBook",
        sudo_user: str = "svc-test-nomounts",
        live: str = "",
        failing: str = "",
        units: str = "",
    ) -> tuple[int, str]:
        """Run one svc CLI invocation against the fake managers."""
        self.loaded_file.write_text(live + "\n", encoding="utf-8")
        self.gate_file.write_text("enabled\n", encoding="utf-8")
        env = environment(
            NUCLEUS_HOST=host,
            NUCLEUS_REPO_ROOT=str(self.repo),
            NUCLEUS_USER_ROOT=str(self.home / ".local/share/nucleus"),
            HOME=str(self.home),
            NUCLEUS_LOG_DIR=str(self.log_dir),
            SUDO_USER=sudo_user,
            PATH=f"{self.bin_dir}{os.pathsep}{os.environ['PATH']}",
            FAKE_LIVE=live,
            FAKE_FAILING=failing,
            FAKE_UNITS=units,
            FAKE_LOADED=str(self.loaded_file),
            FAKE_GATE_FILE=str(self.gate_file),
            FAKE_LAUNCHCTL_LOG=str(self.launchctl_log),
            FAKE_JOURNALCTL_LOG=str(self.journalctl_log),
            NO_COLOR="1",
        )
        result = nucleus_command("svc", args, env=env)
        return result.returncode, result.stdout + result.stderr

    def clear_launchctl_log(self) -> None:
        """Truncate the fake launchctl invocation log."""
        self.launchctl_log.write_text("", encoding="utf-8")

    def clear_journalctl_log(self) -> None:
        """Truncate the fake journalctl invocation log."""
        self.journalctl_log.write_text("", encoding="utf-8")

    def count_launchctl(self, verb: str) -> int:
        """Count recorded launchctl invocations of ``verb``."""
        count = 0
        for line in self.launchctl_log.read_text(encoding="utf-8").splitlines():
            if line.split(maxsplit=1)[0] == verb:
                count += 1
        return count

    def disable_before_bootout(self, label: str) -> bool:
        """Whether the gate write for ``label`` precedes its bootout."""
        disable_line: int | None = None
        bootout_line: int | None = None
        for index, line in enumerate(
            self.launchctl_log.read_text(encoding="utf-8").splitlines(), start=1
        ):
            fields = line.split()
            if len(fields) < 2:
                continue
            if (
                fields[0] == "disable"
                and fields[-1].endswith(label)
                and disable_line is None
            ):
                disable_line = index
            if (
                fields[0] == "bootout"
                and fields[-1].endswith(label)
                and bootout_line is None
            ):
                bootout_line = index
        return (
            disable_line is not None
            and bootout_line is not None
            and disable_line < bootout_line
        )


def _write_stub(path: Path, content: str) -> None:
    """Write an executable shell stub."""
    path.write_text(content, encoding="utf-8")
    path.chmod(0o755)


def _workspace(tmp_path: Path) -> _Workspace:
    """Build the stub repo, service registry, and fake managers."""
    root = tmp_path / "svc"
    repo = root / "repo"
    bin_dir = root / "bin"
    home = root / "home"
    log_dir = root / "log"
    for directory in (
        repo / "src/nucleus_svc",
        bin_dir,
        home,
        log_dir,
    ):
        directory.mkdir(parents=True)
    (repo / "src/flake.nix").write_text("", encoding="utf-8")
    (repo / "src/nucleus_utils").symlink_to(REPO_ROOT / "src/nucleus_utils")
    (repo / "src/users").symlink_to(
        REPO_ROOT / "tests/fixtures/user-registry/src/users"
    )
    services = {
        "$logging": {
            "MacBook": {
                "logDir": str(log_dir),
                "systemLogDir": str(root / "syslog"),
            }
        },
        "cloud-drive": {
            "displayName": "Cloud Drive Mounts",
            "hosts": {
                "MacBook": {
                    "type": "macos-launchctl",
                    "prefixMatch": True,
                    "service": "local.cloud-mount.",
                    "scope": "user",
                    "launchdDomain": "gui",
                    "logging": {"instanceDirs": {"user": ["cloud-mount-<instance>"]}},
                },
                "NixOS": {
                    "type": "nixos-systemctl",
                    "prefixMatch": True,
                    "service": "cloud-mount-",
                    "scope": "user",
                },
            },
        },
        "plain-service": {
            "displayName": "Plain Service",
            "hosts": {
                "MacBook": {
                    "type": "macos-launchctl",
                    "service": "local.plain",
                    "scope": "user",
                }
            },
        },
    }
    (repo / "src/nucleus_svc/services.json").write_text(
        json.dumps(services, indent=2) + "\n", encoding="utf-8"
    )
    _write_stub(bin_dir / "launchctl", _LAUNCHCTL_STUB)
    _write_stub(bin_dir / "sleep", "#!/usr/bin/env bash\nexit 0\n")
    _write_stub(bin_dir / "systemctl", _SYSTEMCTL_STUB)
    _write_stub(bin_dir / "journalctl", _JOURNALCTL_STUB)
    return _Workspace(
        root=root,
        repo=repo,
        bin_dir=bin_dir,
        home=home,
        log_dir=log_dir,
        loaded_file=root / "launchd.loaded",
        gate_file=root / "launchd.gate",
        launchctl_log=root / "launchctl.log",
        journalctl_log=root / "journalctl.log",
    )


def test_live_instances_list_and_status(tmp_path: Path) -> None:
    """A prefix-match entry lists its live instances and status resolves an id."""
    ws = _workspace(tmp_path)
    live = "local.cloud-mount.iCloud local.cloud-mount.OneDrive"
    rc, output = ws.run_cli("list", "--user", live=live)
    assert rc == 0, output
    assert "local.cloud-mount.iCloud" in output and (
        "local.cloud-mount.OneDrive" in output
    ), output
    assert "n/a" not in output, output
    rc, output = ws.run_cli("status", "local.cloud-mount.iCloud", live=live)
    assert rc == 0 and "active" in output, f"rc={rc} out={output}"


def test_actions_touch_one_instance_and_aggregate_disable_orders_gate(
    tmp_path: Path,
) -> None:
    """Stopping one instance touches one target; aggregate disable gates before unload."""
    ws = _workspace(tmp_path)
    live = "local.cloud-mount.iCloud local.cloud-mount.OneDrive"
    ws.clear_launchctl_log()
    rc, output = ws.run_cli("stop", "local.cloud-mount.iCloud", live=live)
    assert rc == 0, output
    log_lines = ws.launchctl_log.read_text(encoding="utf-8").splitlines()
    assert len(log_lines) == 1, log_lines
    assert "local.cloud-mount.iCloud" in log_lines[0], log_lines
    ws.clear_launchctl_log()
    rc, output = ws.run_cli("disable", "cloud-drive", live=live)
    assert rc == 0, output
    assert ws.count_launchctl("disable") == 2, ws.launchctl_log.read_text(
        encoding="utf-8"
    )
    assert ws.count_launchctl("bootout") == 2, ws.launchctl_log.read_text(
        encoding="utf-8"
    )
    log = ws.launchctl_log.read_text(encoding="utf-8")
    assert "local.cloud-mount.iCloud" in log and (
        "local.cloud-mount.OneDrive" in log
    ), log
    for instance in (
        "local.cloud-mount.iCloud",
        "local.cloud-mount.OneDrive",
    ):
        assert ws.disable_before_bootout(instance), log


def test_zero_instances_list_restart_and_verify(tmp_path: Path) -> None:
    """No live instances reports n/a, fails restart, and verify counts nothing."""
    ws = _workspace(tmp_path)
    rc, output = ws.run_cli("list", "--user", live="")
    assert rc == 0, output
    assert "n/a" in output, output
    assert re.search(r"^cloud-drive .* n/a ", output, re.MULTILINE), output
    rc, output = ws.run_cli("restart", "cloud-drive", live="")
    assert rc == 1, output
    assert "no instances found (prefix 'local.cloud-mount.')" in output, output
    rc, output = ws.run_cli("verify", "cloud-drive", live="")
    assert rc == 0, output
    assert "no instances found" in output, output
    assert "verify summary: 0 changed, 0 unchanged" in output, output


def test_unknown_names_and_mistyped_instances_fail(tmp_path: Path) -> None:
    """Unknown services and undeclared instance ids fail without placeholders."""
    ws = _workspace(tmp_path)
    rc, output = ws.run_cli("status", "cloud-driv", live="")
    assert rc == 1, output
    assert "cloud-driv" in output, output
    assert "unknown —" not in output, output
    rc, output = ws.run_cli("verify", "cloud-driv", live="")
    assert rc == 1, output
    live = "local.cloud-mount.iCloud"
    rc, output = ws.run_cli("status", "local.cloud-mount.nope", live=live)
    assert rc == 1 and "no such instance" in output, f"rc={rc} out={output}"


def test_ordinary_service_resolves(tmp_path: Path) -> None:
    """An ordinary registry entry still resolves and reports its state."""
    ws = _workspace(tmp_path)
    rc, output = ws.run_cli("status", "plain-service", live="")
    assert rc == 0 and "plain-service" in output, f"rc={rc} out={output}"


def test_per_instance_and_aggregate_logs(tmp_path: Path) -> None:
    """Log paths and log content resolve per instance and aggregate across them."""
    ws = _workspace(tmp_path)
    live = "local.cloud-mount.iCloud local.cloud-mount.OneDrive"
    icloud_dir = ws.log_dir / "cloud-mount-iCloud"
    onedrive_dir = ws.log_dir / "cloud-mount-OneDrive"
    icloud_dir.mkdir()
    onedrive_dir.mkdir()
    (icloud_dir / "stdout.log").write_text("icloud line\n", encoding="utf-8")
    (onedrive_dir / "stdout.log").write_text("onedrive line\n", encoding="utf-8")
    rc, output = ws.run_cli("log-paths", "local.cloud-mount.iCloud", live=live)
    assert rc == 0, output
    assert str(icloud_dir / "stdout.log") in output, output
    assert "cloud-mount-OneDrive" not in output, output
    rc, output = ws.run_cli("logs", "local.cloud-mount.iCloud", live=live)
    assert rc == 0, output
    assert "icloud line" in output, output
    assert "onedrive line" not in output, output
    rc, output = ws.run_cli("log-paths", "cloud-drive", live=live)
    assert rc == 0, output
    assert "cloud-mount-iCloud" in output and "cloud-mount-OneDrive" in output, output
    rc, output = ws.run_cli("logs", live=live)
    assert rc == 0, output
    assert "local.cloud-mount.iCloud" in output, output
    assert (
        "local.cloud-mount.iCloud                    capture=all      (no logs yet)"
        not in output
    ), output
    rc, output = ws.run_cli("log-paths", "cloud-drive", live="")
    assert rc == 0 and "cloud-mount" not in output, f"rc={rc} out={output}"


def test_nixos_journald_logs(tmp_path: Path) -> None:
    """NixOS instance and aggregate logs target the live systemd unit."""
    ws = _workspace(tmp_path)
    ws.clear_journalctl_log()
    rc, output = ws.run_cli(
        "logs",
        "cloud-mount-iCloud.service",
        host="NixOS",
        units="cloud-mount-iCloud.service",
    )
    assert rc == 0, output
    assert "journald line" in output, output
    journal = ws.journalctl_log.read_text(encoding="utf-8")
    assert "-u cloud-mount-iCloud.service" in journal, journal
    ws.clear_journalctl_log()
    rc, output = ws.run_cli(
        "logs", "cloud-drive", host="NixOS", units="cloud-mount-iCloud.service"
    )
    assert rc == 0, output
    journal = ws.journalctl_log.read_text(encoding="utf-8")
    assert "-u cloud-mount-iCloud.service" in journal, journal


def test_configured_but_not_loaded_mounts(tmp_path: Path) -> None:
    """Declared mounts list as not-loaded, fail named actions, and verify changed."""
    ws = _workspace(tmp_path)
    rc, output = ws.run_cli("list", "--user", sudo_user="test-user", live="")
    assert rc == 0, output
    for instance in (
        "local.cloud-mount.iCloud",
        "local.cloud-mount.OneDrive",
        "local.cloud-mount.GoogleDrive",
    ):
        assert instance in output, output
    assert "not-loaded" in output, output
    declared_line = next(
        line for line in output.splitlines() if "local.cloud-mount.iCloud" in line
    )
    assert "not-loaded" in declared_line and re.search(r"\sn/a$", declared_line), (
        declared_line
    )
    rc, output = ws.run_cli("list", "--user", "--json", sudo_user="test-user", live="")
    assert rc == 0, output
    assert '"configured":true' in output and '"status":"not-loaded"' in output, output
    rc, output = ws.run_cli(
        "status", "local.cloud-mount.iCloud", sudo_user="test-user", live=""
    )
    assert rc == 0 and "not-loaded" in output, f"rc={rc} out={output}"
    rc, output = ws.run_cli(
        "restart", "local.cloud-mount.iCloud", sudo_user="test-user", live=""
    )
    assert rc == 1, output
    assert "configured but not loaded" in output, output
    assert "nucleus apply" in output, output
    ws.clear_launchctl_log()
    rc, output = ws.run_cli("restart", "cloud-drive", sudo_user="test-user", live="")
    assert rc == 0 and "configured but not loaded" in output, f"rc={rc} out={output}"
    log_lines = ws.launchctl_log.read_text(encoding="utf-8").splitlines()
    assert len(log_lines) == 0, log_lines
    rc, output = ws.run_cli("verify", "cloud-drive", sudo_user="test-user", live="")
    assert rc == 1, output
    assert "configured but not loaded" in output, output
    assert "verify summary: 3 changed, 0 unchanged" in output, output
    rc, output = ws.run_cli(
        "status", "local.cloud-mount.NotDeclared", sudo_user="test-user", live=""
    )
    assert rc == 1 and "no such instance" in output, f"rc={rc} out={output}"


def test_verify_reports_inactive_and_active_diagnostics(tmp_path: Path) -> None:
    """Verify changes inactive diagnostics and leaves an active service unchanged."""
    ws = _workspace(tmp_path)
    rc, output = ws.run_cli("verify", "plain-service", live="", failing="local.plain")
    assert rc == 1, output
    assert "plain-service" in output and "inactive" in output, output
    assert "verify summary: 1 changed, 0 unchanged" in output, output
    rc, output = ws.run_cli("verify", "plain-service", live="local.plain", failing="")
    assert rc == 0, output
    assert "verify summary: 0 changed, 1 unchanged" in output, output
