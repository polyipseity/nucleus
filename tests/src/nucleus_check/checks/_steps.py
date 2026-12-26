"""Fixture contexts, run directories, and child records for the check tests."""

import io
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TextIO, cast

import pytest

from nucleus.core import stream
from nucleus.core.process import Completed
from nucleus.core.steps import step_label
from nucleus_check.checks import registered as registered_steps
from nucleus_check.execute import Files
from nucleus_check.registration import StepContext

"""Public API of this module."""
__all__ = (
    "completed",
    "make_context",
    "stub_run",
    "write_files",
)


def write_files(directory: Path) -> Files:
    """Create the run directory a step writes into and return the prepared state."""
    wave = directory / "wave"
    wave.mkdir(parents=True, exist_ok=True)
    return Files(
        wave=wave,
        nix_config="",
        cached_nix_paths=(),
        cached_yaml_paths=(),
        cached_json_paths=(),
        cached_shell_paths=(),
    )


def make_context(
    tmp_path: Path,
    *,
    number: int = 1,
    repo_root: Path | None = None,
    has_args: bool = False,
    online: bool = False,
    deadline: float | None = None,
    nix_config: str = "",
    nix_paths: tuple[str, ...] = (),
    cached_nix_paths: tuple[str, ...] = (),
    powershell_paths: tuple[str, ...] = (),
    packer_paths: tuple[str, ...] = (),
    cached_json_paths: tuple[str, ...] = (),
    cached_yaml_paths: tuple[str, ...] = (),
    cached_shell_paths: tuple[str, ...] = (),
) -> StepContext:
    """Return a step context under ``tmp_path``, empty except what the test sets."""
    root = tmp_path if repo_root is None else repo_root
    name = next(
        (step.name for step in registered_steps() if step.number == number), "Step"
    )
    return StepContext(
        number=number,
        label=step_label("check", number, name),
        repo_root=root,
        wave=tmp_path / "wave",
        nix_config=nix_config,
        has_args=has_args,
        online=online,
        deadline=deadline,
        shell_paths=(),
        powershell_paths=powershell_paths,
        packer_paths=packer_paths,
        nix_paths=nix_paths,
        cached_nix_paths=cached_nix_paths,
        cached_yaml_paths=cached_yaml_paths,
        cached_json_paths=cached_json_paths,
        cached_shell_paths=cached_shell_paths,
    )


def completed(returncode: int = 0, *, stdout: str = "", stderr: str = "") -> Completed:
    """Return a child result carrying ``returncode`` and its two streams."""
    return Completed(
        argv=("stub",), returncode=returncode, stdout=stdout, stderr=stderr
    )


def stub_run(
    monkeypatch: pytest.MonkeyPatch,
    *results: Completed,
    options: list[dict[str, Mapping[str, str] | Path | str | float | bool | None]]
    | None = None,
) -> list[tuple[str, ...]]:
    """Replace ``stream.run`` with a recorder replaying ``results``.

    Returns the list the fake appends each argv to, so a test can assert what the
    step invoked without starting ``treefmt``, ``pwsh``, or ``git``. Passing
    ``options`` also records the keyword options of every call.
    """
    calls: list[tuple[str, ...]] = []
    queue = list(results)

    def fake_run(
        argv: Sequence[str],
        **_options: Mapping[str, str] | Path | str | float | bool | None,
    ) -> Completed:
        """Record ``argv`` and its options, then return the next prepared result."""
        recorded = tuple(argv)
        calls.append(recorded)
        if options is not None:
            options.append(dict(_options))
        result = queue.pop(0)
        if _options.get("display") == stream.Display.LIVE and (
            result.stdout or result.stderr
        ):
            label = str(_options["label"])
            out = _options.get("out")
            err = _options.get("err")
            out_sink = cast(
                "TextIO", out if isinstance(out, io.TextIOBase) else sys.stdout
            )
            err_sink = cast(
                "TextIO", err if isinstance(err, io.TextIOBase) else sys.stderr
            )
            out_sink.writelines(
                f"{label}: {line}\n" if line else f"{label}:\n"
                for line in result.stdout.splitlines()
            )
            err_sink.writelines(
                f"{label}: {line}\n" if line else f"{label}:\n"
                for line in result.stderr.splitlines()
            )
        return Completed(
            argv=recorded,
            returncode=result.returncode,
            stdout=result.stdout,
            stderr=result.stderr,
        )

    monkeypatch.setattr(stream, "run", fake_run)
    return calls
