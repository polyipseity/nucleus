"""The heartbeat task argument: every value named, through the live handover."""

import pathlib

from nucleus_windows import script_entries

"""Public API of this test module (empty)."""
__all__ = ()


def test_the_task_argument_hands_over_to_the_svc_daemon(tmp_path: pathlib.Path) -> None:
    """The action carries every value, because nothing else declares them."""
    argument = script_entries.camilladsp_heartbeat_arguments(
        tmp_path,
        port=1234,
        config_file=tmp_path / "config.yml",
        stdout_log=tmp_path / "stdout.log",
        stderr_log=tmp_path / "stderr.log",
    )
    assert f". '{tmp_path}/src/scripts/lib/python-handover.ps1'" in argument
    assert "Invoke-NucleusPythonHandover -Command 'camilladsp-heartbeat'" in argument
    assert f"-RepoRoot '{tmp_path}'" in argument
    assert (
        f"-Arguments @('{tmp_path}','1234','{tmp_path}/config.yml',"
        f"'{tmp_path}/stdout.log','{tmp_path}/stderr.log')"
    ) in argument
    assert "__" not in argument
