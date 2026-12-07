"""Pin the SCM supervisor adapter: its eight functions, their answers, and their spawns."""

from collections.abc import Sequence

import pytest

from nucleus.core import process
from nucleus_windows import supervisor_scm

"""Public API of this test module (empty)."""
__all__ = ()

"""The enable denial the process helper raises when ``check`` is on."""
_COMMAND_FAILED = process.CommandFailed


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

    monkeypatch.setattr(supervisor_scm.process, "run", _run)
    return seen


@pytest.fixture
def answer(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Answer every ``Get-Service`` read with one fixed status and start type."""
    value = [""]

    def _run(argv: Sequence[str], **kwargs: object) -> process.Completed:
        """Answer each service read from the fixed status line."""
        del kwargs
        if "Get-Service" in argv[-1]:
            return _completed(stdout=value[0])
        return _completed()

    monkeypatch.setattr(supervisor_scm.process, "run", _run)
    return value


def test_kind_identifies_the_adapter() -> None:
    """The adapter answers the kind the watchdog's table registers."""
    assert supervisor_scm.kind() == "scm"


def test_enabled_is_false_for_an_unregistered_service(answer: list[str]) -> None:
    """An unregistered service is an expected state, not a failure."""
    answer[0] = ""

    assert supervisor_scm.enabled("ghost") is False


def test_enabled_is_false_for_a_disabled_service(answer: list[str]) -> None:
    """A service the user disabled is explicit intent and reports as not enabled."""
    answer[0] = "Stopped Disabled\n"

    assert supervisor_scm.enabled("ollama") is False


def test_enabled_is_true_for_an_enabled_service(answer: list[str]) -> None:
    """An automatic or manual service is allowed to start."""
    answer[0] = "Stopped Automatic\n"

    assert supervisor_scm.enabled("ollama") is True


def test_live_is_true_only_while_the_service_runs(answer: list[str]) -> None:
    """The running status is the live answer."""
    answer[0] = "Running Automatic\n"

    assert supervisor_scm.live("ollama") is True
    answer[0] = "Stopped Automatic\n"
    assert supervisor_scm.live("ollama") is False


def test_live_is_false_for_an_unregistered_service(answer: list[str]) -> None:
    """An unregistered name has no status, so it is not live."""
    answer[0] = ""

    assert supervisor_scm.live("ghost") is False


def test_generation_reports_the_service_process_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The generation token is the process id, which changes on every restart."""

    def _run(argv: Sequence[str], **kwargs: object) -> process.Completed:
        """Answer one PowerShell program without spawning it."""
        del kwargs
        return _completed(stdout="4242\n")

    monkeypatch.setattr(supervisor_scm.process, "run", _run)

    assert supervisor_scm.generation("ollama") == 4242


def test_generation_is_zero_when_the_service_has_no_process(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A service with no running process answers zero, as the original's ``$null`` test did."""

    def _run(argv: Sequence[str], **kwargs: object) -> process.Completed:
        """Answer one PowerShell program without spawning it."""
        del kwargs
        return _completed(stdout="\n")

    monkeypatch.setattr(supervisor_scm.process, "run", _run)

    assert supervisor_scm.generation("ghost") == 0


@pytest.mark.parametrize("target", ["", " ", "\t"])
def test_generation_skips_a_blank_target(target: str, scripts: list[str]) -> None:
    """A blank name answers zero without asking SCM, as the whitespace guard did."""
    assert supervisor_scm.generation(target) == 0
    assert scripts == []


def test_generation_quotes_the_filter_name(monkeypatch: pytest.MonkeyPatch) -> None:
    """A name with a quote reaches the CIM filter as one quoted PowerShell string."""
    seen: list[str] = []

    def _run(argv: Sequence[str], **kwargs: object) -> process.Completed:
        """Answer one PowerShell program without spawning it."""
        del kwargs
        seen.append(argv[-1])
        return _completed(stdout="7\n")

    monkeypatch.setattr(supervisor_scm.process, "run", _run)
    supervisor_scm.generation("it's")

    assert "Name='it''s'" in seen[0]


def test_last_exit_is_always_zero(scripts: list[str]) -> None:
    """SCM exposes no exit code, so the probe reports zero."""
    assert supervisor_scm.last_exit("ollama") == 0
    assert scripts == []


def test_last_exit_is_zero_for_a_blank_target(scripts: list[str]) -> None:
    """A blank name answers zero without asking SCM."""
    assert supervisor_scm.last_exit(" ") == 0
    assert scripts == []


def test_start_starts_the_named_service(scripts: list[str]) -> None:
    """``target`` becomes the ``Start-Service`` name."""
    supervisor_scm.start("nucleus-caddy")

    assert scripts == ["Start-Service -Name 'nucleus-caddy'"]


def test_start_raises_when_scm_refuses(monkeypatch: pytest.MonkeyPatch) -> None:
    """A refused start raises, as ``-ErrorAction Stop`` did."""

    def _run(argv: Sequence[str], **kwargs: object) -> process.Completed:
        """Raise when checked, as a refused cmdlet child does."""
        if kwargs.get("check"):
            raise _COMMAND_FAILED(_completed(returncode=1, argv=("powershell",)))
        return _completed()

    monkeypatch.setattr(supervisor_scm.process, "run", _run)

    with pytest.raises(process.CommandFailed):
        supervisor_scm.start("nucleus-caddy")


def test_stop_stops_the_named_service(scripts: list[str]) -> None:
    """``target`` becomes the ``Stop-Service`` name, with ``-Force`` as the original had it."""
    supervisor_scm.stop("nucleus-caddy")

    assert scripts == [
        "Stop-Service -Name 'nucleus-caddy' -Force -ErrorAction SilentlyContinue"
    ]


def test_stop_ignores_a_refusal(monkeypatch: pytest.MonkeyPatch) -> None:
    """A stop racing an already-stopped service is not a convergence failure."""
    seen: list[bool] = []

    def _run(argv: Sequence[str], **kwargs: object) -> process.Completed:
        """Record whether the stop asked for a checked child."""
        seen.append(bool(kwargs.get("check")))
        return _completed(returncode=1)

    monkeypatch.setattr(supervisor_scm.process, "run", _run)

    supervisor_scm.stop("nucleus-caddy")

    assert seen == [False]


def test_repair_stops_then_starts(monkeypatch: pytest.MonkeyPatch) -> None:
    """The repair transition is one stop, a one-second wait, then one start."""
    calls: list[str] = []

    def _run(argv: Sequence[str], **kwargs: object) -> process.Completed:
        """Answer one PowerShell program without spawning it."""
        del kwargs
        calls.append(argv[-1])
        return _completed()

    monkeypatch.setattr(supervisor_scm.process, "run", _run)
    monkeypatch.setattr(supervisor_scm.time, "sleep", lambda _s: calls.append("sleep"))

    supervisor_scm.repair("nucleus-caddy")

    assert calls == [
        "Stop-Service -Name 'nucleus-caddy' -Force -ErrorAction SilentlyContinue",
        "sleep",
        "Start-Service -Name 'nucleus-caddy'",
    ]


def test_repair_waits_one_second(monkeypatch: pytest.MonkeyPatch) -> None:
    """The wait between the stop and the start is one second, as ``Start-Sleep`` had it."""
    waits: list[float] = []
    monkeypatch.setattr(supervisor_scm.process, "run", lambda *_a, **_k: _completed())
    monkeypatch.setattr(supervisor_scm.time, "sleep", waits.append)

    supervisor_scm.repair("nucleus-caddy")

    assert waits == [1]
