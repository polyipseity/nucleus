"""Contract tests for the generated NixOS mount units in ``cloud-drives.nix``.

The units delegate every per-mount value to the positional daemon CLI and
delegate revival to systemd ``Restart=always``, mirroring launchd ``KeepAlive``
on macOS. Every pin is static because rendering the units needs nixpkgs, which
is unreachable offline here. The mount-loop argv guarantee is covered by
``tests/src/nucleus_svc/test_daemons.py``.
"""

import re
from collections.abc import Sequence

from tests.scripts_support import REPO_ROOT

"""Public API of this test module (empty)."""
__all__ = ()

"""The cloud-drives module under test."""
_NIX_FILE = REPO_ROOT / "src/nucleus_cloud/cloud-drives.nix"

"""The full module text."""
_TEXT = _NIX_FILE.read_text(encoding="utf-8")

"""The module text split into lines."""
_LINES = _TEXT.splitlines()


def _service_block(lines: Sequence[str]) -> str:
    """Return the cloud-mount Service block from its opening through its brace."""
    result: list[str] = []
    in_mount = False
    in_service = False
    for line in lines:
        if 'Description = "rclone cloud mount:' in line:
            in_mount = True
        if in_mount and re.search(r"Service = \{", line):
            in_service = True
        if in_service:
            result.append(line)
        if in_service and re.match(r"^ +};[ \t]*$", line):
            break
    return "\n".join(result)


def _exec_start_pre(service_block: str) -> str:
    """Return the ExecStartPre expression from the service block."""
    result: list[str] = []
    in_pre = False
    for line in service_block.splitlines():
        if "ExecStartPre =" in line:
            in_pre = True
        if in_pre:
            result.append(line)
            if re.match(r"^ *\);", line):
                break
    return "\n".join(result)


def _cli_list(lines: Sequence[str]) -> str:
    """Return the shared mkMountCliArgs list body."""
    result: list[str] = []
    in_fn = False
    in_list = False
    for line in lines:
        if "mkMountCliArgs =" in line:
            in_fn = True
        if in_fn and line == "    in":
            in_list = True
            continue
        if in_list:
            result.append(line)
            if "mount.extraArgs;" in line:
                break
    return "\n".join(result)


def _first_cli_token(cli_list: str) -> str:
    """Return the first token of the shared mkMountCliArgs list."""
    lines = cli_list.splitlines()
    for index, line in enumerate(lines):
        if line == "    [":
            if index + 1 < len(lines):
                return "".join(lines[index + 1].split())
            return ""
    return ""


def _exec_start(service_block: str) -> str:
    """Return the ExecStart expression from the service block."""
    result: list[str] = []
    in_start = False
    for line in service_block.splitlines():
        if "ExecStart =" in line:
            in_start = True
        if in_start:
            result.append(line)
            if re.match(r"^ *\);", line):
                break
    return "\n".join(result)


"""The cloud-mount Service block."""
_SERVICE_BLOCK = _service_block(_LINES)

"""The clean-pass ExecStartPre expression."""
_CLEAN_PRE = _exec_start_pre(_SERVICE_BLOCK)

"""The shared mkMountCliArgs list body."""
_CLI_LIST = _cli_list(_LINES)

"""The ExecStart expression."""
_START_CMD = _exec_start(_SERVICE_BLOCK)


def test_cloud_mount_service_block_extracted() -> None:
    """The cloud-mount Service block exists."""
    assert _SERVICE_BLOCK, (
        "cloud-mount Service block extracted: no cloud-mount unit found in cloud-drives.nix"
    )


def test_systemd_owns_revival_with_restart_always() -> None:
    """The service block sets Restart=always."""
    assert 'Restart = "always"' in _SERVICE_BLOCK, 'no Restart = "always" in the unit'


def test_restart_backoff_is_30_seconds() -> None:
    """The service block sets RestartSec=30."""
    assert "RestartSec = 30" in _SERVICE_BLOCK, "no RestartSec = 30 in the unit"


def test_clean_pre_runs_wrapper_clean_pass() -> None:
    """ExecStartPre runs the escaped wrapper clean pass on the mount point."""
    ok = (
        "escapeShellArgs" in _CLEAN_PRE
        and "rcloneMount" in _CLEAN_PRE
        and '"clean"' in _CLEAN_PRE
    )
    assert ok, (
        "the clean-mode ExecStartPre lost escapeShellArgs, rcloneMount, or its clean word"
    )


def test_argument_list_starts_with_mount_mode_word() -> None:
    """The shared CLI list starts with the mount mode token."""
    first_token = _first_cli_token(_CLI_LIST)
    assert first_token == '"mount"', f"first token was {first_token or '<none>'}"


def test_exec_start_carries_shared_cli() -> None:
    """ExecStart carries the shared positional CLI with escaped words."""
    ok = "escapeShellArgs" in _START_CMD and "mkMountCliArgs mount" in _START_CMD
    assert ok, "ExecStart does not escape mkMountCliArgs mount"


def test_mount_unit_names_python_rclone_mount_daemon() -> None:
    """The mount unit names the Python rclone-mount command package."""
    ok = "service-commands.nix" in _TEXT and "commands.rcloneMount" in _TEXT
    assert ok, "no nucleus-rclone-mount command in cloud-drives.nix"


def test_mount_units_carry_strict_env_with_plain_nucleus_argv() -> None:
    """The rclone mount and scheduled sync units set strict mode without env wrappers."""
    ok = (
        "NUCLEUS_NONINTERACTIVE" in _TEXT
        and "NUCLEUS_NONINTERACTIVE=1" in _TEXT
        and "/usr/bin/env" not in _TEXT
    )
    assert ok, "cloud-drives units must set strict mode without /usr/bin/env"


def test_mk_mount_cli_args_includes_base_flag_set() -> None:
    """The shared argument list includes the base flag set."""
    assert "++ baseMountArgs" in _TEXT, "no ++ baseMountArgs in cloud-drives.nix"


def test_base_flag_set_carries_cache_mode_poll_interval_and_notice() -> None:
    """The base five flags are present in cloud-drives.nix."""
    ok = (
        "--vfs-cache-mode" in _TEXT
        and "--poll-interval" in _TEXT
        and '"NOTICE"' in _TEXT
    )
    assert ok, "one of the base five flags is missing from cloud-drives.nix"


def test_no_exec_stop_remains() -> None:
    """No ExecStop remains in cloud-drives.nix."""
    offenders = [
        f"{number}: {line}"
        for number, line in enumerate(_LINES, start=1)
        if "ExecStop" in line
    ]
    assert not offenders, "\n".join(offenders)


def test_no_fusermount_unmount_or_mkdir_helper_remains() -> None:
    """No fusermount unmount or mkdir helper remains."""
    pattern = re.compile(r"fusermount|mkFusermountUnmount|mkEnsureMountPoint")
    offenders = [
        f"{number}: {line}"
        for number, line in enumerate(_LINES, start=1)
        if pattern.search(line)
    ]
    assert not offenders, "\n".join(offenders)


def test_no_sh_c_quoting_in_generated_unit_commands() -> None:
    """No unit command nests a command inside sh -c quoting."""
    # WHY skip comments: the WHY comments that describe this defect would
    # otherwise register as occurrences of it.
    offenders = [
        f"{number}: {line}"
        for number, line in enumerate(_LINES, start=1)
        if "sh -c '" in line and re.match(r"^[ \t]*#", line) is None
    ]
    assert not offenders, "\n".join(offenders)


def test_no_backend_flag_or_extension_registration() -> None:
    """No backend flag or macFUSE extension registration exists in the module."""
    pattern = re.compile(r"backend=(fskit|nfs|smb)|registerFskitExtension|pluginkit")
    if pattern.search(_TEXT) is None:
        return
    details = sorted(
        set(
            re.findall(
                r"backend=[a-z]+|registerFskitExtension|pluginkit",
                _TEXT,
            )
        )
    )
    raise AssertionError(f"found: {' '.join(details)}")
