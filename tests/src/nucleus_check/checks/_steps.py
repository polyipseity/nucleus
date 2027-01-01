"""Fixture contexts, run directories, and child records for the check tests."""

import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Protocol, TextIO, cast, runtime_checkable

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
    step = next((step for step in registered_steps() if step.number == number), None)
    if step is None:
        raise LookupError(f"no check step numbered {number:02d}")
    return StepContext(
        number=number,
        label=step_label("check", number, step),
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


@runtime_checkable
class _TextSink(Protocol):
    """The write and flush surface a live stream sink must expose."""

    def write(self, text: str, /) -> object:
        """Write text to the sink."""
        ...

    def flush(self) -> object:
        """Flush buffered output."""
        ...


def _text_sink(value: object, default: TextIO, name: str) -> TextIO:
    """Return the real text sink for ``name``, or ``default`` when it was omitted.

    Raises:
        TypeError: When ``value`` is present but is not a text stream.
    """
    if value is None:
        return default
    if not isinstance(value, _TextSink):
        raise TypeError(f"{name} must be a real text sink, got {type(value).__name__}")
    return cast("TextIO", value)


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
            out_sink = _text_sink(_options.get("out"), sys.stdout, "out")
            err_sink = _text_sink(_options.get("err"), sys.stderr, "err")
            out_sink.write(
                "".join(
                    f"{label}: {line}\n" if line else f"{label}:\n"
                    for line in result.stdout.splitlines()
                )
            )
            err_sink.write(
                "".join(
                    f"{label}: {line}\n" if line else f"{label}:\n"
                    for line in result.stderr.splitlines()
                )
            )
        return Completed(
            argv=recorded,
            returncode=result.returncode,
            stdout=result.stdout,
            stderr=result.stderr,
        )

    monkeypatch.setattr(stream, "run", fake_run)
    return calls
