"""Tests for rumdl's managed global config.

Covers the owner's exact TOML block, the method-1 symlink deployed by the
symlinks ``seed-writable`` verb, and the first-level per-user overlay selector.
The apply simulation uses a temp HOME and a temp fixture repo; no production
user directory is ever modified.
"""

import re
from pathlib import Path

from tests.scripts_support import REPO_ROOT, environment, project_python

"""Public API of this test module (empty)."""
__all__ = ()

"""The managed default rumdl configuration."""
_CONFIG_FILE = REPO_ROOT / "src/users/default/rumdl/rumdl.toml"

"""The schema comment the config must start with."""
_EXPECTED_SCHEMA_LINE = "#:schema https://raw.githubusercontent.com/SchemaStore/schemastore/master/src/schemas/json/rumdl.json"

"""The exact disable assignment the config must carry once."""
_EXPECTED_DISABLE_LINE = 'disable = ["MD013", "MD033"]'

"""The eight markdown extensions the include list must carry."""
_EXPECTED_EXTENSIONS = (
    '"**/*.md"',
    '"**/*.mdoc"',
    '"**/*.mdown"',
    '"**/*.mdx"',
    '"**/*.mkd"',
    '"**/*.mkdn"',
    '"**/*.markdown"',
    '"**/*.rmd"',
)

"""The subprocess script that resolves a config path through the selector."""
_USER_CONFIG_DRIVER = """import sys

from nucleus import Invocation
from nucleus_utils import cli

raise SystemExit(
    cli.main(Invocation("utils", ("user-config", "file", *sys.argv[1:]), frozenset(), {}))
)
"""

"""The subprocess script that runs the seed-writable verb."""
_SYMLINKS_DRIVER = """import sys

from nucleus import Invocation
from nucleus_utils import cli

raise SystemExit(
    cli.main(
        Invocation("utils", ("symlinks", "seed-writable", *sys.argv[1:]), frozenset(), {})
    )
)
"""


def _config_key_count(key: str) -> int:
    """Count lines in the default config that assign ``key``."""
    lines = _CONFIG_FILE.read_text(encoding="utf-8").splitlines()
    pattern = re.compile(rf"^{re.escape(key)}\s*=")
    return sum(1 for line in lines if pattern.match(line))


def _md007_indent() -> str:
    """Return the trimmed ``indent`` value in the config's ``[MD007]`` section."""
    in_section = False
    for line in _CONFIG_FILE.read_text(encoding="utf-8").splitlines():
        if line == "[MD007]":
            in_section = True
            continue
        if line.startswith("["):
            in_section = False
        if in_section and re.match(r"^indent\s*=", line):
            return re.sub(r"^[^=]*=\s*", "", line)
    return ""


def _resolve_for_user(fixture_repo: Path, username: str) -> Path:
    """Resolve one user's rumdl config through the selector and return its path."""
    completed = project_python(
        ("-c", _USER_CONFIG_DRIVER, str(fixture_repo), username, "rumdl", "rumdl.toml")
    )
    assert completed.returncode == 0, completed.stderr
    return Path(completed.stdout.strip())


def _link_target(link: Path) -> str:
    """Return the stored target of a symlink without a Windows verbatim prefix."""
    target = str(link.readlink())
    return target.removeprefix("\\\\?\\").removeprefix("//?/")


def _normalize_config_bytes(raw: bytes) -> bytes:
    """Normalize CRLF checkout bytes to LF so a Windows checkout passes."""
    return raw.replace(b"\r\n", b"\n")


def test_rumdl_config_block_matches_the_owner_config() -> None:
    """The default rumdl config exists, starts correctly, and carries the pins."""
    assert _CONFIG_FILE.is_file(), f"missing: {_CONFIG_FILE}"
    normalized = _normalize_config_bytes(_CONFIG_FILE.read_bytes())
    first_line = normalized.split(b"\n", maxsplit=1)[0].decode("utf-8")
    assert first_line == _EXPECTED_SCHEMA_LINE, f"got [{first_line}]"
    last_two = normalized[-2:]
    assert (
        len(normalized) >= 2 and last_two != b"\n\n" and normalized.endswith(b"\n")
    ), f"last two bytes [{last_two.hex()}]"
    text = normalized.decode("utf-8")
    assert (
        _config_key_count("disable") == 1
        and _EXPECTED_DISABLE_LINE in text.splitlines()
    ), (
        f"disable entries={_config_key_count('disable')}; "
        f"expected [{_EXPECTED_DISABLE_LINE}]"
    )
    indent = _md007_indent()
    assert indent == "4", f"got [{indent}]"
    assert _config_key_count("include") == 1 and all(
        extension in text for extension in _EXPECTED_EXTENSIONS
    ), (
        f"include entries={_config_key_count('include')}; "
        "missing extension or unexpected format"
    )
    assert (
        _config_key_count("respect-gitignore") == 1
        and "respect-gitignore = true" in text.splitlines()
    ), f"respect-gitignore entries={_config_key_count('respect-gitignore')}"


def test_rumdl_config_normalizes_crlf_checkouts() -> None:
    """CRLF checkout bytes normalize without hiding a blank trailing line."""
    raw = _normalize_config_bytes(_CONFIG_FILE.read_bytes()).replace(b"\n", b"\r\n")
    normalized = _normalize_config_bytes(raw)
    assert normalized == _CONFIG_FILE.read_bytes().replace(b"\r\n", b"\n")
    assert normalized.endswith(b"\n") and not normalized.endswith(b"\n\n")


def test_seed_writable_deploys_rumdl_config_into_a_temp_home(tmp_path: Path) -> None:
    """The seed-writable verb deploys the config and the selector resolves overlays."""
    temp_home = tmp_path / "home"
    deployed = temp_home / ".config/rumdl/rumdl.toml"
    seed_env = environment(
        HOME=str(temp_home),
        NUCLEUS_REPO_ROOT=str(REPO_ROOT),
        NUCLEUS_HOST="nucleus",
        PYTHONPATH=str(REPO_ROOT / "src"),
    )
    seeded = project_python(
        (
            "-c",
            _SYMLINKS_DRIVER,
            str(deployed),
            "src/users/default/rumdl/rumdl.toml",
        ),
        env=seed_env,
    )
    assert seeded.returncode == 0, (
        f"rc={seeded.returncode}: {seeded.stdout + seeded.stderr}"
    )
    assert deployed.parent.is_dir(), f"missing: {deployed.parent}"
    assert deployed.is_symlink(), f"not a symlink: {deployed}"
    target = _link_target(deployed)
    assert Path(target) == _CONFIG_FILE, f"got [{target}]; expected [{_CONFIG_FILE}]"
    assert deployed.read_bytes() == _CONFIG_FILE.read_bytes(), (
        f"content differs at {deployed}"
    )

    fixture_repo = temp_home / "fixture-repo"
    (fixture_repo / "src/users/default/rumdl").mkdir(parents=True)
    (fixture_repo / "src/users/test-user/rumdl").mkdir(parents=True)
    (fixture_repo / "src/flake.nix").write_text("marker\n", encoding="utf-8")
    (fixture_repo / "src/users/default/rumdl/rumdl.toml").write_bytes(
        _CONFIG_FILE.read_bytes()
    )
    override = fixture_repo / "src/users/test-user/rumdl/rumdl.toml"
    override.write_text("# fixture override marker\n", encoding="utf-8")
    resolved_override = _resolve_for_user(fixture_repo, "test-user")
    assert resolved_override == override, f"got [{resolved_override}]"
    assert (
        "# fixture override marker"
        in resolved_override.read_text(encoding="utf-8").splitlines()
    ), f"marker absent from {resolved_override}"
    resolved_default = _resolve_for_user(fixture_repo, "fixture-without-override")
    assert resolved_default == fixture_repo / "src/users/default/rumdl/rumdl.toml", (
        f"got [{resolved_default}]"
    )
