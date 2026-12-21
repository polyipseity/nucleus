"""The heartbeat task argument: every value named, through the live handover."""

import pathlib

from nucleus_windows import script_entries

"""Public API of this test module (empty)."""
__all__ = ()


def test_the_task_argument_hands_over_to_the_svc_daemon(tmp_path: pathlib.Path) -> None:
    """The action carries every value, because nothing else declares them."""
    config = tmp_path / "config.yml"
    stdout_log = tmp_path / "stdout.log"
    stderr_log = tmp_path / "stderr.log"
    argument = script_entries.camilladsp_heartbeat_arguments(
        tmp_path,
        port=1234,
        config_file=config,
        stdout_log=stdout_log,
        stderr_log=stderr_log,
    )
    # WHY: the task stores one command string, so its paths carry the host's own
    # separator and the expectation joins them the same way instead of spelling
    # a POSIX path the Windows action would never hold.
    handover = tmp_path / "src" / "nucleus_utils" / "shell" / "python-handover.ps1"
    assert f". '{handover}'" in argument
    assert "Invoke-NucleusPythonHandover -Command 'camilladsp-heartbeat'" in argument
    assert f"-RepoRoot '{tmp_path}'" in argument
    assert (
        f"-Arguments @('{tmp_path}','1234','{config}','{stdout_log}','{stderr_log}')"
    ) in argument
    assert "__" not in argument
