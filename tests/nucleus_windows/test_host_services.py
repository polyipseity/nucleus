"""The Windows service carriers' state, warnings, and verbs.

Every probe is stubbed, so these assert the parsing and classification that the
PowerShell this replaces performed: which failure counts as absence, how each
carrier's output is read, and which verbs each carrier may honour.
"""

from collections.abc import Sequence

import pytest

from nucleus_windows import host_services

"""Public API of this test module."""
__all__: tuple[str, ...] = ()


class Recording:
    """A process runner that answers from a scripted table and records argv."""

    def __init__(self, answers: dict[tuple[str, ...], tuple[int, str]]) -> None:
        """Keep the answers and start with no calls recorded."""
        self.answers = answers
        self.calls: list[tuple[str, ...]] = []

    def __call__(
        self,
        argv: Sequence[str],
        *,
        cwd: object = None,
        env: object = None,
        input: object = None,
        timeout: object = None,
        check: bool = True,
        new_session: bool = False,
    ) -> object:
        """Record ``argv`` and return the scripted result."""
        key = tuple(argv)
        self.calls.append(key)
        returncode, stdout = self.answers.get(key, (1, ""))
        return _Completed(returncode, stdout)


class _Completed:
    """The subset of ``process.Completed`` these helpers read."""

    def __init__(self, returncode: int, stdout: str) -> None:
        """Keep the exit status and the captured output."""
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = ""
        self.ok = returncode == 0


@pytest.fixture()
def runner(monkeypatch: pytest.MonkeyPatch) -> Recording:
    """Install a recording runner and hand it back."""
    recording = Recording({})
    monkeypatch.setattr(host_services.process, "run", recording)
    return recording


"""A native SCM service entry."""
_NATIVE = {"type": "windows-native", "service": "nucleus-liteLLM"}
"""A scheduled task entry."""
_SCHTASK = {"type": "windows-schtask", "taskPath": "\\nucleus\\sccache-gc"}
"""A per-user logon carrier entry."""
_AUTOSTART = {"type": "windows-user-autostart", "service": "nucleus-agent"}


def test_native_running_reports_active_with_pid(runner: Recording) -> None:
    """A RUNNING SCM service reports active and carries its process id."""
    runner.answers[("sc.exe", "queryex", "nucleus-liteLLM")] = (
        0,
        (
            "SERVICE_NAME: nucleus-liteLLM\n"
            "        TYPE               : 10  WIN32_OWN_PROCESS\n"
            "        STATE              : 4  RUNNING\n"
            "        WIN32_EXIT_CODE    : 0  (0x0)\n"
            "        PID                : 4242\n"
        ),
    )
    runner.answers[("sc.exe", "qc", "nucleus-liteLLM")] = (
        0,
        "        START_TYPE         : 2   AUTO_START\n",
    )

    answer = host_services.status(_NATIVE)

    assert answer == {
        "status": "active",
        "running": True,
        "enabled": True,
        "pid": 4242,
        "state": "RUNNING",
        "exitCode": None,
    }


def test_native_stopped_disabled_reports_inactive(runner: Recording) -> None:
    """A stopped service with a DISABLED start type reports inactive and disabled."""
    runner.answers[("sc.exe", "queryex", "nucleus-liteLLM")] = (
        0,
        "        STATE              : 1  STOPPED\n",
    )
    runner.answers[("sc.exe", "qc", "nucleus-liteLLM")] = (
        0,
        "        START_TYPE         : 4   DISABLED\n",
    )

    answer = host_services.status(_NATIVE)

    assert answer["status"] == "inactive"
    assert answer["running"] is False
    assert answer["enabled"] is False
    assert answer["pid"] is None


def test_native_absent_is_not_found(runner: Recording) -> None:
    """A clear "does not exist" answer is absence, not an unknown state."""
    runner.answers[("sc.exe", "queryex", "nucleus-liteLLM")] = (
        1060,
        "[SC] OpenService FAILED 1060:\nThe specified service does not exist",
    )

    assert host_services.status(_NATIVE)["status"] == "not-found"


def test_native_read_failure_is_unknown(runner: Recording) -> None:
    """Access denied is a read failure, so the state stays unknown."""
    runner.answers[("sc.exe", "queryex", "nucleus-liteLLM")] = (
        5,
        "[SC] OpenService FAILED 5:\nAccess is denied.",
    )

    answer = host_services.status(_NATIVE)

    assert answer["status"] == "unknown"
    assert answer["enabled"] is None


def test_schtask_running_and_disabled(runner: Recording) -> None:
    """A task reports its scheduler status, mapping Disabled to a disabled state."""
    runner.answers[
        ("schtasks.exe", "/query", "/tn", "\\nucleus\\sccache-gc", "/fo", "list")
    ] = (
        0,
        (
            "\nFolder: \\nucleus\nHostName:  MACHINE\nTaskName:  \\sccache-gc\n"
            "Status:  Running\n"
        ),
    )

    running = host_services.status(_SCHTASK)

    assert running["status"] == "active"
    assert running["running"] is True
    assert running["enabled"] is True

    runner.answers[
        ("schtasks.exe", "/query", "/tn", "\\nucleus\\sccache-gc", "/fo", "list")
    ] = (
        0,
        "Status:  Disabled\n",
    )

    disabled = host_services.status(_SCHTASK)

    assert disabled["status"] == "disabled"
    assert disabled["enabled"] is False


def test_schtask_absent_names_the_task(runner: Recording) -> None:
    """A scheduler answer that says the task cannot be found is absence."""
    runner.answers[
        ("schtasks.exe", "/query", "/tn", "\\nucleus\\sccache-gc", "/fo", "list")
    ] = (
        1,
        "ERROR: The system cannot find the file specified.",
    )

    assert host_services.status(_SCHTASK)["status"] == "not-found"


def test_autostart_reads_the_run_value(runner: Recording) -> None:
    """An HKCU Run value is the carrier's enabled command, and nothing else."""
    runner.answers[("reg", "query", host_services._RUN_KEY, "/v", "nucleus-agent")] = (
        0,
        (
            "HKEY_CURRENT_USER\\Software\\Microsoft\\Windows\\CurrentVersion\\Run\n"
            "    nucleus-agent    REG_SZ    C:\\Program Files\\nucleus\\agent.exe --flag\n"
        ),
    )

    answer = host_services.status(_AUTOSTART)

    assert answer["status"] == "user-autostart"
    assert answer["enabled"] is True
    assert answer["running"] is False


def test_autostart_absent_value_is_not_found(runner: Recording) -> None:
    """A missing value never registers a command, so the carrier is not found."""
    runner.answers[("reg", "query", host_services._RUN_KEY, "/v", "nucleus-agent")] = (
        1,
        "ERROR: The system was unable to find the specified registry key or value.",
    )

    assert host_services.status(_AUTOSTART)["status"] == "not-found"


def test_run_value_keeps_spaces_in_the_path(runner: Recording) -> None:
    """The command keeps runs of spaces, because a path may contain them."""
    runner.answers[("reg", "query", host_services._RUN_KEY, "/v", "nucleus-agent")] = (
        0,
        '    nucleus-agent    REG_SZ    "C:\\Program Files\\nucleus\\a.exe" x\n',
    )

    assert (
        host_services.autostart_command("nucleus-agent")
        == '"C:\\Program Files\\nucleus\\a.exe" x'
    )


def test_stop_warning_applies_to_a_task_only(runner: Recording) -> None:
    """A stopped task is re-fired by its trigger; a native service is not."""
    assert "--disable" in host_services.warning("stop", _SCHTASK, None)
    assert host_services.warning("stop", _NATIVE, None) == ""


def test_start_warning_reports_a_disabled_service(runner: Recording) -> None:
    """Starting a not-enabled service warns before the action."""
    assert "--enable" in host_services.warning("start", _NATIVE, False)
    assert host_services.warning("start", _NATIVE, True) == ""


def test_autostart_has_no_start(runner: Recording) -> None:
    """A logon carrier refuses a verb it cannot honour instead of claiming success."""
    with pytest.raises(host_services.HostServiceError, match="logon carrier"):
        host_services.action(_AUTOSTART, "start")


def test_native_disable_configures_a_disabled_start(runner: Recording) -> None:
    """Disabling a native service sets its SCM start type to disabled."""
    runner.answers[("sc.exe", "config", "nucleus-liteLLM", "start=", "disabled")] = (
        0,
        "",
    )

    assert host_services.action(_NATIVE, "disable") is True
    assert runner.calls == [
        ("sc.exe", "config", "nucleus-liteLLM", "start=", "disabled")
    ]


def test_task_enable_changes_the_task(runner: Recording) -> None:
    """Enabling a task asks the scheduler, addressed by its folder and leaf."""
    runner.answers[
        ("schtasks.exe", "/change", "/tn", "\\nucleus\\sccache-gc", "/enable")
    ] = (0, "")

    assert host_services.action(_SCHTASK, "enable") is True


def test_unsupported_type_is_an_error(runner: Recording) -> None:
    """A type this module does not own is reported, never guessed at."""
    with pytest.raises(
        host_services.HostServiceError, match="unsupported service type"
    ):
        host_services.status({"type": "macos-launchctl"})
