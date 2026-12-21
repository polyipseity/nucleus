"""WallpaperKit store convergence for the macOS desktop and lock-screen surfaces.

The convergence points every Desktop and Idle surface at the chosen wallpaper
folder, keeps AllSpacesAndDisplays Idle-only, preserves unmanaged state and
history, stays byte-identical once converged, keeps one backup, and reports
missing templates, missing stores, usage errors, and refused writes.
"""

import datetime
import hashlib
import plistlib
import subprocess
import sys
from pathlib import Path

import pytest

from nucleus_macos import wallpaper_store
from tests.scripts_support import REPO_ROOT, project_python

"""Public API of this test module (empty)."""
__all__ = ()

"""The wallpaper-store convergence module under test, as ``python -m`` spells it."""
_MODULE = "nucleus_macos.wallpaper_store"

"""The expected module file for the importability guard."""
_MODULE_FILE = REPO_ROOT / "src" / "nucleus_macos" / "wallpaper_store.py"

"""The timestamp baked into every fixture surface."""
_NOW = datetime.datetime(2026, 5, 4, 8, 14, 23)


def _choice(kind: str, url: str) -> dict[str, object]:
    """Build one image choice with a binary configuration blob."""
    return {
        "Configuration": plistlib.dumps(
            {"type": kind, "url": {"relative": url}}, fmt=plistlib.FMT_BINARY
        ),
        "Files": [],
        "Provider": "com.apple.wallpaper.choice.image",
    }


def _surface(choices: list[object]) -> dict[str, object]:
    """Build a surface carrying options and the fixture timestamps."""
    return {
        "Content": {
            "Choices": choices,
            "EncodedOptionValues": plistlib.dumps(
                {
                    "values": {
                        "color": {"_0": {}},
                        "placement": {"_0": {}},
                        "shuffleFrequency": {"_0": {}},
                    }
                },
                fmt=plistlib.FMT_BINARY,
            ),
            "Shuffle": "$null",
        },
        "LastSet": _NOW,
        "LastUse": _NOW,
    }


def _idle_surface() -> dict[str, object]:
    """Build the default Idle surface."""
    return {
        "Content": {
            "Choices": [
                {
                    "Configuration": b"",
                    "Files": [],
                    "Provider": "default",
                }
            ],
            "EncodedOptionValues": "",
            "Shuffle": "$null",
        },
        "LastSet": _NOW,
        "LastUse": _NOW,
    }


def _desktop_surface(kind: str, url: str) -> dict[str, object]:
    """Build a Desktop surface with one choice."""
    return _surface([_choice(kind, url)])


def _write_fixture(path: Path, mode: str, folder_uri: str, stale_uri: str) -> None:
    """Write the normal or no-folder binary plist fixture."""
    folder_url = f"{folder_uri}/." if mode == "normal" else stale_uri
    folder_kind = "imageFolder" if mode == "normal" else "imageFile"
    store: dict[str, object] = {
        "AllSpacesAndDisplays": {"Idle": _idle_surface(), "Type": "individual"},
        "Displays": {
            "11111111-1111-1111-1111-111111111111": {
                "Desktop": _desktop_surface(folder_kind, folder_url),
                "Idle": _idle_surface(),
                "Type": "individual",
            }
        },
        "Spaces": {
            "22222222-2222-2222-2222-222222222222": {
                "Default": {
                    "Desktop": _desktop_surface("imageFile", stale_uri),
                    "Idle": _idle_surface(),
                    "LastUse": _NOW,
                    "X-Custom-Surface": "keep-me",
                },
                "Displays": {
                    "33333333-3333-3333-3333-333333333333": {
                        "Desktop": _desktop_surface("imageFile", stale_uri),
                        "Idle": _idle_surface(),
                    }
                },
                "Type": "individual",
            }
        },
        "SystemDefault": {
            "Desktop": _desktop_surface(folder_kind, folder_url),
            "Idle": _idle_surface(),
            "Type": "individual",
        },
        "X-Custom-Root": "keep-me",
    }
    with path.open("wb") as handle:
        plistlib.dump(store, handle, fmt=plistlib.FMT_BINARY)


def _store_urls(path: Path) -> list[str]:
    """Return one ``<surface-key> <url-or-shape>`` row per Desktop/Idle slot."""
    with path.open("rb") as handle:
        store = plistlib.load(handle)
    rows: list[str] = []

    def walk(node: object) -> None:
        """Collect rows for every Desktop or Idle slot below ``node``."""
        if not isinstance(node, dict):
            return
        if "Desktop" in node or "Idle" in node:
            for key in ("Desktop", "Idle"):
                surface = node.get(key)
                if surface is None:
                    rows.append(f"{key}:absent")
                    continue
                choices = (surface.get("Content") or {}).get("Choices") or []
                if not choices:
                    rows.append(f"{key}:nochoice")
                    continue
                first = choices[0]
                config = plistlib.loads(first["Configuration"])
                rows.append(
                    f"{key}:{first.get('Provider')}:{config.get('type')}:"
                    f"{config.get('url', {}).get('relative')}"
                )
            return
        for key in sorted(node):
            walk(node[key])

    walk(store)
    return rows


def _converge(store: Path, folder: Path) -> subprocess.CompletedProcess[str]:
    """Run the convergence script with a store path and folder."""
    return project_python(("-m", _MODULE, str(store), str(folder)))


def _sha256(path: Path) -> str:
    """Return the SHA-256 hex digest of a file."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _folder_fixture(tmp_path: Path) -> tuple[Path, str, str]:
    """Create the wallpaper folder and its URI pair."""
    folder = tmp_path / "Pictures" / "wallpapers"
    folder.mkdir(parents=True)
    folder_uri = folder.as_uri()
    stale_uri = f"{folder_uri}/(2026-04-07)%20sweet%20mushroom.png"
    return folder, folder_uri, stale_uri


def test_the_wallpaper_module_is_importable_and_exposes_main() -> None:
    """The module lives in nucleus_macos and exports the callable API."""
    assert Path(wallpaper_store.__file__).resolve() == _MODULE_FILE
    assert isinstance(wallpaper_store.__all__, tuple)
    assert issubclass(wallpaper_store.StoreNotWritable, Exception)
    assert callable(wallpaper_store.converge)
    assert callable(wallpaper_store.main)


def test_converges_every_surface(tmp_path: Path) -> None:
    """Every Desktop and Idle surface converges; AllSpaces stays Idle-only."""
    folder, folder_uri, stale_uri = _folder_fixture(tmp_path)
    store = tmp_path / "converge.plist"
    _write_fixture(store, "normal", folder_uri, stale_uri)
    result = _converge(store, folder)
    assert result.returncode == 0, result.stdout + result.stderr
    rows = _store_urls(store)
    offenders = [
        row
        for row in rows
        if not (
            ":com.apple.wallpaper.choice.image:imageFolder:" in row
            or row == "Desktop:absent"
        )
    ]
    assert offenders == [], f"offenders: {offenders}"
    expected_idle = f"Idle:com.apple.wallpaper.choice.image:imageFolder:{folder_uri}/."
    assert expected_idle in rows, rows
    idle_rows = [row for row in rows if row.startswith("Idle:")]
    assert len(idle_rows) == 5, f"{len(idle_rows)} Idle rows"
    with store.open("rb") as handle:
        loaded = plistlib.load(handle)
    assert isinstance(loaded, dict) and "Desktop" not in loaded["AllSpacesAndDisplays"]


def test_preserves_unmanaged_state(tmp_path: Path) -> None:
    """Unmanaged keys, custom shapes, and LastUse history survive."""
    folder, folder_uri, stale_uri = _folder_fixture(tmp_path)
    store = tmp_path / "preserve.plist"
    _write_fixture(store, "normal", folder_uri, stale_uri)
    result = _converge(store, folder)
    assert result.returncode == 0, result.stdout + result.stderr
    with store.open("rb") as handle:
        loaded = plistlib.load(handle)
    assert isinstance(loaded, dict)
    assert loaded["X-Custom-Root"] == "keep-me"
    space = loaded["Spaces"]["22222222-2222-2222-2222-222222222222"]
    assert space["Default"]["X-Custom-Surface"] == "keep-me"
    assert space["Type"] == "individual"
    assert "Shuffle" in loaded["SystemDefault"]["Desktop"]["Content"]
    assert space["Default"]["LastUse"] == _NOW


def test_idempotent(tmp_path: Path) -> None:
    """A converged store is left byte-identical and reports already synced."""
    folder, folder_uri, stale_uri = _folder_fixture(tmp_path)
    store = tmp_path / "idempotent.plist"
    _write_fixture(store, "normal", folder_uri, stale_uri)
    first_run = _converge(store, folder)
    assert first_run.returncode == 0, first_run.stdout + first_run.stderr
    first = _sha256(store)
    second_run = _converge(store, folder)
    second = _sha256(store)
    output = second_run.stdout + second_run.stderr
    assert first == second and "already synced" in output, (
        f"first={first} second={second} out={output}"
    )


def test_backup_once_and_converges_drifted_surface(tmp_path: Path) -> None:
    """The backup is written once and never overwritten; drift reconverges."""
    folder, folder_uri, stale_uri = _folder_fixture(tmp_path)
    store = tmp_path / "backup.plist"
    backup = tmp_path / "backup.plist.nucleus.bak"
    _write_fixture(store, "normal", folder_uri, stale_uri)
    first_run = _converge(store, folder)
    assert first_run.returncode == 0, first_run.stdout + first_run.stderr
    assert backup.is_file(), f"no backup at {backup}"
    original_hash = _sha256(backup)
    with store.open("rb") as handle:
        loaded = plistlib.load(handle)
    surface = loaded["SystemDefault"]["Desktop"]
    surface["Content"]["Choices"][0]["Configuration"] = plistlib.dumps(
        {"type": "imageFile", "url": {"relative": stale_uri}},
        fmt=plistlib.FMT_BINARY,
    )
    with store.open("wb") as handle:
        plistlib.dump(loaded, handle, fmt=plistlib.FMT_BINARY)
    again = _converge(store, folder)
    assert again.returncode == 0, again.stdout + again.stderr
    assert _sha256(backup) == original_hash, "backup content changed"
    assert stale_uri not in "\n".join(_store_urls(store)), (
        "stale picture still referenced"
    )


def test_fails_without_folder_choice(tmp_path: Path) -> None:
    """A store with only image-file choices fails loudly."""
    folder, folder_uri, stale_uri = _folder_fixture(tmp_path)
    store = tmp_path / "no-folder.plist"
    _write_fixture(store, "no-folder", folder_uri, stale_uri)
    result = _converge(store, folder)
    output = result.stdout + result.stderr
    assert result.returncode != 0 and "no image folder choice" in output, (
        f"rc={result.returncode} out={output}"
    )


def test_fails_on_malformed_folder_choice_template(tmp_path: Path) -> None:
    """A folder choice template without url.relative fails loudly instead of guessing."""
    folder, _, _ = _folder_fixture(tmp_path)
    store = tmp_path / "malformed.plist"
    surface = _surface(
        [
            {
                "Configuration": plistlib.dumps(
                    {"type": "imageFolder", "url": {}}, fmt=plistlib.FMT_BINARY
                ),
                "Files": [],
                "Provider": "com.apple.wallpaper.choice.image",
            }
        ]
    )
    with store.open("wb") as handle:
        plistlib.dump(
            {"SystemDefault": {"Desktop": surface}},
            handle,
            fmt=plistlib.FMT_BINARY,
        )
    result = _converge(store, folder)
    output = result.stdout + result.stderr
    assert result.returncode != 0 and "missing url.relative" in output, (
        f"rc={result.returncode} out={output}"
    )


def test_fails_when_store_missing(tmp_path: Path) -> None:
    """A missing store fails loudly and names the missing store."""
    folder, _, _ = _folder_fixture(tmp_path)
    result = _converge(tmp_path / "absent.plist", folder)
    output = result.stdout + result.stderr
    assert result.returncode != 0 and "wallpaper store not found" in output, (
        f"rc={result.returncode} out={output}"
    )


def test_usage_requires_two_arguments(tmp_path: Path) -> None:
    """A bad argument list fails loudly with a usage line."""
    result = project_python(("-m", _MODULE, str(tmp_path / "whatever.plist")))
    output = result.stdout + result.stderr
    assert result.returncode != 0 and "usage:" in output, (
        f"rc={result.returncode} out={output}"
    )


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="directory chmod does not deny writes on Windows",
)
def test_refuses_when_store_is_read_only(tmp_path: Path) -> None:
    """A refused write reports exit status 3 and names refused write access."""
    folder, folder_uri, stale_uri = _folder_fixture(tmp_path)
    directory = tmp_path / "read-only"
    directory.mkdir()
    store = directory / "Index.plist"
    _write_fixture(store, "normal", folder_uri, stale_uri)
    directory.chmod(0o555)
    try:
        result = _converge(store, folder)
    finally:
        directory.chmod(0o755)
    output = result.stdout + result.stderr
    assert result.returncode == 3 and "refused write access" in output, (
        f"rc={result.returncode} out={output}"
    )
