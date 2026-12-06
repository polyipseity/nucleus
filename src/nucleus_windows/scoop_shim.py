"""Whether a Scoop package produced at least one command on the managed shim PATH.

Scoop creates a shim per entry in the manifest's ``bin`` list, and a manifest is
free to name executables that differ from the package name: the ``whisper-cpp``
manifest declares ``whisper-cli.exe``, ``whisper-stream.exe`` and six others,
none of which is ``whisper-cpp.exe``. Guessing a single shim name from the
package name therefore reports a healthy install as broken.

So the name guess is only the fast path. When it misses, this falls back to the
authoritative record: each shim's sibling ``.shim`` file records the app path it
was created for, so a shim belongs to the package when its ``.shim`` file names
that package's app directory.
"""

import re
from pathlib import Path

"""Public API of this module."""
__all__ = ("has_shim",)


def has_shim(shims_dir: Path, package_name: str) -> bool:
    """Return whether ``package_name`` owns at least one shim in ``shims_dir``.

    The fast path probes ``<package>.cmd`` and ``<package>.exe`` by name. A
    missing shims directory, or an unreadable ``.shim`` file, answers ``False``:
    a shim that cannot be read cannot name the package.
    """
    if (shims_dir / f"{package_name}.cmd").exists():
        return True
    if (shims_dir / f"{package_name}.exe").exists():
        return True

    # Scoop writes ``..\apps\<name>\<version>\...`` into every .shim file, so the
    # app directory is the package identity a shim belongs to. The name comes
    # from the registry, so escape it: a regex metacharacter in it would silently
    # widen the match onto other packages.
    app_dir_pattern = re.compile(r"apps\\" + re.escape(package_name) + r"\\")
    try:
        shim_files = sorted(shims_dir.glob("*.shim"))
    except OSError:
        return False
    for shim_file in shim_files:
        if not shim_file.is_file():
            continue
        try:
            content = shim_file.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if app_dir_pattern.search(content):
            return True
    return False
