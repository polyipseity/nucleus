"""Pin the Task Scheduler supervisor adapter: its eight functions, their answers, and their spawns."""

from collections.abc import Sequence

import pytest

from nucleus.core import process
from nucleus_windows import supervisor_schtask

"""Public API of this test module (empty)."""
__all__ = ()

"""The refusal the process helper raises when ``check`` is on."""
_COMMAND_FAILED = process.CommandFailed

"""A task id in a nested folder, which the watchdog hands the adapter."""
_NESTED = "\\nucleus\\camilladsp"


def _completed(
    returncode: int = 0,
    stdout: str = "",
    stderr: str = "",
    argv: tuple[str, ...] = (),
) -> process.Completed:
    """Return a canned child result."""
    return process.Completed(
        argv=argv, returncode=returncode, stdout=stdout, stderr=stderr
    )


@pytest.fixture
def scripts(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Capture every PowerShell program the adapter runs and answer it empty."""
    seen: list[str] = []

    def _run(argv: Sequence[str], **kwargs: object) -> process.Completed:
        """Answer one PowerShell program without spawning it."""
        del kwargs
        seen.append(argv[-1])
        return _completed()

    monkeypatch.setattr(supervisor_schtask.process, "run", _run)
    return seen


@pytest.fixture
def answer(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Answer every task read with one fixed ``Enabled`` and ``State`` line."""
    value = [""]

    def _run(argv: Sequence[str], **kwargs: object) -> process.Completed:
        """Answer each task read from the fixed line."""
        del kwargs
        if "Get-ScheduledTask" in argv[-1]:
            return _completed(stdout=value[0])
        return _completed()

    monkeypatch.setattr(supervisor_schtask.process, "run", _run)
    return value


def test_kind_identifies_the_adapter() -> None:
    """The adapter answers the kind the watchdog's table registers."""
    assert supervisor_schtask.kind() == "schtask"


def test_enabled_is_false_for_an_unregistered_task(answer: list[str]) -> None:
    """An unregistered task is an expected state, not a failure."""
    answer[0] = ""

    assert supervisor_schtask.enabled(_NESTED) is False


def test_enabled_is_false_for_a_disabled_task(answer: list[str]) -> None:
    """A task the user disabled is explicit intent, so the watchdog skips it."""
    answer[0] = "False Ready\n"

    assert supervisor_schtask.enabled(_NESTED) is False


def test_enabled_is_true_for_an_enabled_task(answer: list[str]) -> None:
    """An enabled task, running or not, is allowed to start."""
    answer[0] = "True Running\n"

    assert supervisor_schtask.enabled(_NESTED) is True


def test_live_is_true_only_while_the_task_runs(answer: list[str]) -> None:
    """The ``Running`` state is the live answer, which crash recovery then keys on."""
    answer[0] = "True Running\n"

    assert supervisor_schtask.live(_NESTED) is True
    answer[0] = "True Ready\n"
    assert supervisor_schtask.live(_NESTED) is False


def test_live_is_false_for_an_unregistered_task(answer: list[str]) -> None:
    """An unregistered id has no state, so it is not live."""
    answer[0] = ""

    assert supervisor_schtask.live(_NESTED) is False


def test_generation_reports_the_last_run_time(monkeypatch: pytest.MonkeyPatch) -> None:
    """The token is the last run time in unix seconds, which advances on every start."""

    def _run(argv: Sequence[str], **kwargs: object) -> process.Completed:
        """Answer the run-info read with one token and result."""
        del kwargs
        return _completed(stdout="1735689600 0\n")

    monkeypatch.setattr(supervisor_schtask.process, "run", _run)

    assert supervisor_schtask.generation(_NESTED) == 1735689600


def test_generation_is_zero_for_a_task_that_never_ran(answer: list[str]) -> None:
    """A task that never ran answers the scheduler's zero token."""
    answer[0] = "0 267009\n"

    assert supervisor_schtask.generation(_NESTED) == 0


def test_generation_is_zero_for_an_unregistered_task(answer: list[str]) -> None:
    """An unregistered id answers zero without a last run time."""
    answer[0] = ""

    assert supervisor_schtask.generation(_NESTED) == 0


def test_last_exit_reports_the_last_result_code(answer: list[str]) -> None:
    """The last result code is the exit probe's answer."""
    answer[0] = "1735689600 1\n"

    assert supervisor_schtask.last_exit(_NESTED) == 1


def test_last_exit_is_zero_for_an_unregistered_task(answer: list[str]) -> None:
    """An unregistered id has no result code, so the probe reports zero."""
    answer[0] = ""

    assert supervisor_schtask.last_exit(_NESTED) == 0


def test_start_starts_the_named_task(scripts: list[str]) -> None:
    """``target`` becomes the ``TaskPath`` and ``TaskName`` the cmdlet takes."""
    supervisor_schtask.start(_NESTED)

    assert scripts == [
        (
            "Start-ScheduledTask -TaskPath '\\nucleus' -TaskName 'camilladsp' "
            "-ErrorAction Stop"
        )
    ]


def test_start_raises_when_the_scheduler_refuses(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A refused start raises, as ``-ErrorAction Stop`` did."""

    def _run(argv: Sequence[str], **kwargs: object) -> process.Completed:
        """Raise when checked, as a refused cmdlet child does."""
        if kwargs.get("check"):
            raise _COMMAND_FAILED(_completed(returncode=1, argv=("powershell",)))
        return _completed()

    monkeypatch.setattr(supervisor_schtask.process, "run", _run)

    with pytest.raises(process.CommandFailed):
        supervisor_schtask.start(_NESTED)


def test_stop_stops_the_named_task(scripts: list[str]) -> None:
    """``target`` becomes the ``TaskPath`` and ``TaskName``, with a refusal discarded."""
    supervisor_schtask.stop(_NESTED)

    assert scripts == [
        (
            "Stop-ScheduledTask -TaskPath '\\nucleus' -TaskName 'camilladsp' "
            "-ErrorAction SilentlyContinue"
        )
    ]


def test_stop_ignores_a_refusal(monkeypatch: pytest.MonkeyPatch) -> None:
    """A stop racing an already-stopped task is not a convergence failure."""
    seen: list[bool] = []

    def _run(argv: Sequence[str], **kwargs: object) -> process.Completed:
        """Record whether the stop asked for a checked child."""
        del argv
        seen.append(bool(kwargs.get("check")))
        return _completed(returncode=1)

    monkeypatch.setattr(supervisor_schtask.process, "run", _run)

    supervisor_schtask.stop(_NESTED)

    assert seen == [False]


def test_repair_stops_then_starts(monkeypatch: pytest.MonkeyPatch) -> None:
    """The repair transition is one stop, a one-second wait, then one start."""
    calls: list[str] = []

    def _run(argv: Sequence[str], **kwargs: object) -> process.Completed:
        """Answer one PowerShell program without spawning it."""
        del kwargs
        calls.append(argv[-1])
        return _completed()

    monkeypatch.setattr(supervisor_schtask.process, "run", _run)
    monkeypatch.setattr(
        supervisor_schtask.time, "sleep", lambda _s: calls.append("sleep")
    )

    supervisor_schtask.repair(_NESTED)

    assert calls == [
        (
            "Stop-ScheduledTask -TaskPath '\\nucleus' -TaskName 'camilladsp' "
            "-ErrorAction SilentlyContinue"
        ),
        "sleep",
        (
            "Start-ScheduledTask -TaskPath '\\nucleus' -TaskName 'camilladsp' "
            "-ErrorAction Stop"
        ),
    ]


def test_repair_waits_one_second(monkeypatch: pytest.MonkeyPatch) -> None:
    """The wait between the stop and the start is one second, as ``Start-Sleep`` had it."""
    waits: list[float] = []
    monkeypatch.setattr(
        supervisor_schtask.process, "run", lambda *_a, **_k: _completed()
    )
    monkeypatch.setattr(supervisor_schtask.time, "sleep", waits.append)

    supervisor_schtask.repair(_NESTED)

    assert waits == [1]


def test_a_root_task_splits_into_the_root_path(scripts: list[str]) -> None:
    """An id without a separator names a root-folder task, as the original did."""
    supervisor_schtask.stop("NucleusCamillaDSP")

    assert "TaskPath '\\' -TaskName 'NucleusCamillaDSP'" in scripts[0]


def test_a_leading_separator_splits_into_the_root_path(scripts: list[str]) -> None:
    """A one-component id's empty leading path is the root folder."""
    supervisor_schtask.stop("\\NucleusCamillaDSP")

    assert "TaskPath '\\' -TaskName 'NucleusCamillaDSP'" in scripts[0]


def test_an_id_quotes_both_cmdlet_arguments(scripts: list[str]) -> None:
    """A quote in either component reaches the cmdlet as one quoted PowerShell string."""
    supervisor_schtask.start("\\it's\\na'me")

    assert "TaskPath '\\it''s'" in scripts[0]
    assert "TaskName 'na''me'" in scripts[0]
