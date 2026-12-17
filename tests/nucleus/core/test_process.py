"""Behavioural tests for `nucleus.core.process`."""

import copy
import os
import pickle
import subprocess
import sys
import time
from collections.abc import Sequence
from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest

from nucleus.core import process
from nucleus.core.process import CommandFailed, executable, run

"""Public API of this test module (empty)."""
__all__ = ()


def test_run_captures_stdout_and_stderr_separately() -> None:
    """Both streams arrive on their own field, with the argv and exit status recorded."""
    script = "import sys; sys.stdout.write('out'); sys.stderr.write('err')"
    result = run([sys.executable, "-c", script])
    assert result.ok
    assert result.returncode == 0
    assert result.stdout == "out"
    assert result.stderr == "err"
    assert result.argv == (sys.executable, "-c", script)


def test_run_passes_arguments_unexpanded() -> None:
    """Shell metacharacters reach the child as one literal argument."""
    payload = "$HOME; echo * `id` | grep x > /dev/null"
    script = "import sys; sys.stdout.write(sys.argv[1])"
    result = run([sys.executable, "-c", script, payload])
    assert result.stdout == payload


def test_run_feeds_input_to_the_child() -> None:
    """A caller-supplied string reaches the child on stdin."""
    completed = run(["cat"], input="hello\n", check=True)
    assert completed.stdout == "hello\n"


def test_run_leaves_stdin_alone_when_input_is_none() -> None:
    """Without ``input`` the child inherits this process's stdin."""
    completed = run(["true"], check=True)
    assert completed.ok


def test_run_passes_the_given_environment() -> None:
    """A variable from the `env` mapping is visible to the child."""
    script = "import os; print(os.environ['NUCLEUS_TEST'], end='')"
    env = dict(os.environ)
    env["NUCLEUS_TEST"] = "child-value"
    result = run([sys.executable, "-c", script], env=env)
    assert result.stdout == "child-value"


def test_run_uses_the_requested_working_directory(tmp_path: Path) -> None:
    """The child starts in `cwd`."""
    script = "import os; print(os.getcwd(), end='')"
    result = run([sys.executable, "-c", script], cwd=tmp_path)
    assert Path(result.stdout).samefile(tmp_path)


def test_run_returns_a_failed_result_when_check_is_disabled() -> None:
    """A non-zero exit is data rather than an exception when `check` is false."""
    result = run([sys.executable, "-c", "raise SystemExit(3)"], check=False)
    assert result.returncode == 3
    assert not result.ok


def test_run_raises_with_the_completed_record_when_check_is_enabled() -> None:
    """A non-zero exit under `check` raises, and the record stays inspectable."""
    with pytest.raises(CommandFailed) as raised:
        run([sys.executable, "-c", "raise SystemExit(4)"])
    assert raised.value.completed.returncode == 4
    assert not raised.value.completed.ok
    assert sys.executable in str(raised.value)
    attribute = "completed"
    with pytest.raises(FrozenInstanceError):
        setattr(raised.value, attribute, raised.value.completed)


def test_command_failed_carries_its_message_into_args() -> None:
    """`args` holds the same text as `str`, naming the program and exit status."""
    with pytest.raises(CommandFailed) as raised:
        run([sys.executable, "-c", "raise SystemExit(5)"])
    assert raised.value.args == (str(raised.value),)
    assert sys.executable in raised.value.args[0]
    assert "5" in raised.value.args[0]


def test_command_failed_keeps_its_message_through_raise_and_except() -> None:
    """Raising and catching the exception preserves both `args` and `str`."""
    completed = run([sys.executable, "-c", "raise SystemExit(6)"], check=False)
    with pytest.raises(CommandFailed) as raised:
        raise CommandFailed(completed)
    assert raised.value.completed is completed
    assert raised.value.args == (str(raised.value),)
    assert "6" in raised.value.args[0]


def test_command_failed_survives_pickling() -> None:
    """A round-tripped exception keeps its record and its message in `args`."""
    completed = run([sys.executable, "-c", "raise SystemExit(7)"], check=False)
    original = CommandFailed(completed)
    restored = pickle.loads(pickle.dumps(original))
    assert isinstance(restored, CommandFailed)
    assert restored.completed == original.completed
    assert restored.args == (str(original),)


def test_command_failed_survives_shallow_and_deep_copy() -> None:
    """Both copy modes reconstruct the record instead of reusing `args` as arguments."""
    completed = run([sys.executable, "-c", "raise SystemExit(8)"], check=False)
    original = CommandFailed(completed)
    for duplicate in (copy.copy(original), copy.deepcopy(original)):
        assert isinstance(duplicate, CommandFailed)
        assert duplicate.completed == original.completed
        assert duplicate.args == (str(original),)


def test_run_replaces_undecodable_output() -> None:
    """Bytes that are not UTF-8 are replaced instead of failing the call."""
    script = "import sys; sys.stdout.buffer.write(b'\\xff')"
    result = run([sys.executable, "-c", script])
    assert result.stdout == "\ufffd"


def test_run_raises_timeout_error_naming_the_command() -> None:
    """A timeout surfaces as `TimeoutError` and the message identifies the argv."""
    script = "import time; time.sleep(30)"
    with pytest.raises(TimeoutError) as raised:
        run([sys.executable, "-c", script], timeout=0.2)
    # WHY the repr: the message renders the argv tuple, which reprs each element,
    # so a Windows path there carries its backslashes escaped.
    assert repr(sys.executable) in str(raised.value)


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="bash is absent here, and Windows has no process group to signal",
)
def test_run_kills_the_whole_group_on_timeout(tmp_path: Path) -> None:
    """`new_session` makes the deadline end the child's grandchildren too."""
    pid_file = tmp_path / "grandchild.pid"
    script = f"sleep 300 & echo $! >{pid_file}; wait"

    with pytest.raises(TimeoutError):
        run(["bash", "-c", script], timeout=0.3, new_session=True)

    assert not _alive(int(pid_file.read_text(encoding="utf-8")))


def test_end_tree_ends_the_windows_tree_by_pid(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A Windows child keeps no process group, so the tree is ended by PID."""
    child = subprocess.Popen([sys.executable, "-c", "pass"])
    child.wait()
    calls: list[tuple[str, ...]] = []

    def record(
        argv: Sequence[str], **_options: object
    ) -> subprocess.CompletedProcess[str]:
        """Record one command and answer it."""
        calls.append(tuple(argv))
        return subprocess.CompletedProcess(argv, 0)

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(process.subprocess, "run", record)

    process.end_tree(child, grace=0.0)

    assert calls == [("taskkill", "/T", "/F", "/PID", str(child.pid))]


def _alive(pid: int) -> bool:
    """Return whether ``pid`` runs, allowing for the signal to be delivered."""
    for _ in range(100):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        time.sleep(0.05)
    return True


def test_run_rejects_an_empty_argv() -> None:
    """An empty argv is a caller error, reported before anything is spawned."""
    with pytest.raises(ValueError, match="argv"):
        run([])


def test_executable_names_the_windows_program_file(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A Windows host names the ``.exe`` file; every other host keeps the name."""
    monkeypatch.setattr(sys, "platform", "win32")
    assert executable("sops") == "sops.exe"
    monkeypatch.setattr(sys, "platform", "linux")
    assert executable("sops") == "sops"
