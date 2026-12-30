"""The macOS post-activation job list: its order, names, and immutability."""

import dataclasses
import importlib
import subprocess
import sys
from dataclasses import FrozenInstanceError

import pytest

from nucleus.core.post_activation import Job
from nucleus_macos import post_activation

"""Public API of this test module (empty)."""
__all__ = ()

"""The job names in the order the jobs run: universal access, Safari, Passwords."""
_EXPECTED_NAMES = (
    "macos-configure-universal-access",
    "macos-configure-safari-defaults",
    "macos-configure-passwords-defaults",
)


def test_the_jobs_run_universal_access_safari_then_passwords() -> None:
    """The three jobs run universal access, safari defaults, then passwords defaults."""
    assert tuple(job.name for job in post_activation.JOBS) == _EXPECTED_NAMES


def test_every_job_module_is_a_package_subcommand() -> None:
    """Each job names a ``nucleus_macos`` subcommand, which is a module with a run."""
    for job in post_activation.JOBS:
        module = importlib.import_module(f"nucleus_macos.{job.module}")
        assert callable(getattr(module, "run", None)), job.module


def test_every_job_name_is_the_step_name() -> None:
    """A job reports the name its step module declares, so a rename cannot drift."""
    for job in post_activation.JOBS:
        module = importlib.import_module(f"nucleus_macos.{job.module}")
        assert job.name == module.NAME, job.module


def test_no_job_hands_its_module_an_argument() -> None:
    """Every job passes an empty argument vector, because all three steps reject argv."""
    for job in post_activation.JOBS:
        assert job.args == (), job.module


def test_the_job_list_is_immutable() -> None:
    """``JOBS`` is a tuple of frozen jobs, so nothing can append or edit one."""
    assert isinstance(post_activation.JOBS, tuple)
    job: Job = post_activation.JOBS[0]
    for field in dataclasses.fields(job):
        with pytest.raises(FrozenInstanceError):
            setattr(job, field.name, ())


def test_the_production_entry_point_hands_its_arguments_to_the_step() -> None:
    """``python -m nucleus_macos`` runs the named step with exactly the rest."""
    named = subprocess.run(
        (sys.executable, "-m", "nucleus_macos", "universal_access", "extra"),
        capture_output=True,
        text=True,
        check=False,
    )
    # WHY the usage error: the step rejects an argument vector that is not empty,
    # so this line proves the extra word travelled past the dispatcher as argv[0].
    assert named.returncode == 1
    assert named.stderr.strip() == (
        "macos-configure-universal-access: error: usage:"
        " macos-configure-universal-access"
    )
    unnamed = subprocess.run(
        (sys.executable, "-m", "nucleus_macos"),
        capture_output=True,
        text=True,
        check=False,
    )
    # WHY the status and the line: a dispatcher handed its whole ``sys.argv`` would
    # import the entry point's own path and trace instead of reporting this.
    assert unnamed.returncode == 2
    assert unnamed.stderr.strip() == (
        "nucleus apply internal macos: error: no step module given"
    )
