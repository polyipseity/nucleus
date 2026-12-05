"""Fixture step files and run files shared by the ``nucleus check`` tests."""

from pathlib import Path

from nucleus_check.execute import Files

"""Public API of this module."""
__all__ = ("write_files", "write_step")


def write_step(
    directory: Path,
    filename: str,
    *,
    name: str,
    function: str,
    body: str = "return 0",
) -> Path:
    """Write one fixture step file and return its path.

    The declaration sits inside an uncalled function, so discovery still reads
    it as text while sourcing the file needs no ``check-lib.sh``: only the
    function body runs.
    """
    path = directory / filename
    path.write_text(
        "fixture_registration() {\n"
        f'  register_step "fixture" "{name}" {function} posix any none\n'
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
