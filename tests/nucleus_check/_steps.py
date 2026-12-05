"""Fixture step files, run files, contexts, and child records for the tests."""

from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

from nucleus.core import process
from nucleus.core.process import Completed
from nucleus_check import registration
from nucleus_check.execute import Files
from nucleus_check.registration import StepContext

"""Public API of this module."""
__all__ = (
    "completed",
    "isolated_registry",
    "make_context",
    "stub_run",
    "write_files",
    "write_step",
)


def write_step(
    directory: Path,
    filename: str,
    *,
    name: str,
    function: str,
    body: str = "return 0",
    mode: str = "any",
) -> Path:
    """Write one fixture step file and return its path.

    The declaration sits inside an uncalled function, so discovery still reads
    it as text while sourcing the file needs no ``check-lib.sh``: only the
    function body runs. ``mode`` is the declaration's applicability token, so a
    test can declare a whole-repository step.
    """
    path = directory / filename
    path.write_text(
        "fixture_registration() {\n"
        f'  register_step "fixture" "{name}" {function} posix {mode} none\n'
        "}\n"
        f"{function}() {{\n  {body}\n}}\n",
        encoding="utf-8",
    )
    return path


def write_files(directory: Path) -> Files:
    """Create the run files a step child reads and return them."""
    cache = directory / "cache"
    wave = directory / "wave"
    cache.mkdir(parents=True, exist_ok=True)
    wave.mkdir(parents=True, exist_ok=True)
    for name in (
        "CACHED_NIX_FILES",
        "CACHED_YAML_FILES",
        "CACHED_JSON_FILES",
        "CACHED_SHELL_FILES",
    ):
        (cache / name).write_bytes(b"")
    return Files(cache=cache, wave=wave, nix_config="")


def isolated_registry(monkeypatch: pytest.MonkeyPatch) -> None:
    """Give this test a registration table of its own, restored after it.

    The real table is populated at import, so a test that records a step would
    otherwise collide with the steps ``nucleus_check.checks`` registers.
    """
    monkeypatch.setattr(registration, "_REGISTERED", {})


def make_context(
    tmp_path: Path,
    *,
    number: int = 1,
    repo_root: Path | None = None,
    has_args: bool = False,
    deadline: float | None = None,
    nix_config: str = "",
    nix_paths: tuple[str, ...] = (),
    cached_nix_paths: tuple[str, ...] = (),
    powershell_paths: tuple[str, ...] = (),
    packer_paths: tuple[str, ...] = (),
    cached_json_paths: tuple[str, ...] = (),
    cached_yaml_paths: tuple[str, ...] = (),
) -> StepContext:
    """Return a step context under ``tmp_path``, empty except what the test sets."""
    root = tmp_path if repo_root is None else repo_root
    return StepContext(
        number=number,
        repo_root=root,
        cache=tmp_path / "cache",
        wave=tmp_path / "wave",
        nix_config=nix_config,
        has_args=has_args,
        deadline=deadline,
        shell_paths=(),
        powershell_paths=powershell_paths,
        packer_paths=packer_paths,
        nix_paths=nix_paths,
        cached_nix_paths=cached_nix_paths,
        cached_yaml_paths=cached_yaml_paths,
        cached_json_paths=cached_json_paths,
        cached_shell_paths=(),
    )


def completed(returncode: int = 0, *, stdout: str = "", stderr: str = "") -> Completed:
    """Return a child result carrying ``returncode`` and its two streams."""
    return Completed(
        argv=("stub",), returncode=returncode, stdout=stdout, stderr=stderr
    )


def stub_run(
    monkeypatch: pytest.MonkeyPatch,
    *results: Completed,
    options: list[dict[str, Mapping[str, str] | Path | float | bool | None]]
    | None = None,
) -> list[tuple[str, ...]]:
    """Replace ``process.run`` with a recorder that replays ``results`` in order.

    Returns the list the fake appends each argv to, so a test can assert what the
    step invoked without starting ``treefmt``, ``pwsh``, or ``git``. Passing
    ``options`` also records the keyword options of every call.
    """
    calls: list[tuple[str, ...]] = []
    queue = list(results)

    def fake_run(
        argv: Sequence[str],
        **_options: Mapping[str, str] | Path | float | bool | None,
    ) -> Completed:
        """Record ``argv`` and its options, then return the next prepared result."""
        recorded = tuple(argv)
        calls.append(recorded)
        if options is not None:
            options.append(dict(_options))
        result = queue.pop(0)
        return Completed(
            argv=recorded,
            returncode=result.returncode,
            stdout=result.stdout,
            stderr=result.stderr,
        )

    monkeypatch.setattr(process, "run", fake_run)
    return calls
