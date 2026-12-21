"""Bootstrap dependency parity between the flat env files and the flake.

The three flat env files are the single bootstrap set: the platform provision
files and the shared check-only file. The flake derives its package lists from
them, and the two installers hand over to ``nucleus_bootstrap`` without
declaring a list of their own.
"""

import functools
import json
import os
import re
import sys
from pathlib import Path

import pytest

from nucleus_bootstrap import versions
from tests.scripts_support import (
    REPO_ROOT,
    capture,
    project_python,
    require_tool,
)

"""Public API of this test module (empty)."""
__all__ = ()

"""The flat POSIX provision pin file."""
_POSIX_ENV = REPO_ROOT / "scripts/bootstrap.posix.env"

"""The flat Windows provision pin file."""
_WINDOWS_ENV = REPO_ROOT / "scripts/bootstrap.windows.env"

"""The flat shared check-only pin file."""
_CHECK_ENV = REPO_ROOT / "scripts/bootstrap.check.env"

"""Every flat bootstrap pin file."""
_ENV_FILES = (_POSIX_ENV, _WINDOWS_ENV, _CHECK_ENV)

"""The POSIX bootstrap installer."""
_POSIX_INSTALLER = REPO_ROOT / "scripts/bootstrap.sh"

"""The Windows bootstrap installer."""
_PS_INSTALLER = REPO_ROOT / "scripts/bootstrap.ps1"

"""The nix module declaring every managed package entry."""
_CORE = REPO_ROOT / "src/nucleus/core/default.nix"

"""The CLI spec that declares the opt-in check-deps flag."""
_SPEC = REPO_ROOT / "src/nucleus_check/completions/nucleus-cli-spec.json"

"""The CI workflow that opts in to check-only dependencies."""
_CI = REPO_ROOT / ".github/workflows/ci.yml"

"""The tool names the POSIX provision file must declare."""
_POSIX_PROVISION_TOOLS: tuple[str, ...] = (
    "bun",
    "gnupg",
    "libnotify",
    "packer",
    "sops",
    "ssh-to-age",
    "treefmt",
    "uv",
)

"""The tool names the Windows provision file must declare."""
_WINDOWS_PROVISION_TOOLS: tuple[str, ...] = (
    "7zip",
    "bun",
    "dsc",
    "gnupg",
    "packer",
    "sops",
    "ssh-to-age",
    "treefmt",
    "uv",
)

"""The tool names the shared check-only file must declare."""
_CHECK_TOOLS: tuple[str, ...] = (
    "actionlint",
    "check-jsonschema",
    "pinact",
    "shfmt",
    "taplo",
    "yamllint",
    "yq",
    "zizmor",
)


def _values(path: Path) -> dict[str, str]:
    """Return a flat env file's pins in order, refusing a malformed or duplicate line."""
    values: dict[str, str] = {}
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        assert re.fullmatch(r"NUCLEUS_[A-Z0-9_]+=.*", line), (
            f"{path}:{number}: invalid bootstrap pin line: {line}"
        )
        key, _, value = line.partition("=")
        assert key not in values, f"{path}:{number}: duplicate bootstrap pin key {key}"
        values[key] = value
    return values


def _keys(path: Path) -> tuple[str, ...]:
    """Return the pin keys of a flat env file in file order."""
    return tuple(_values(path))


def _key_tool(key: str) -> str:
    """Return the tool slug a ``NUCLEUS_*`` key names."""
    key = key.removeprefix("NUCLEUS_")
    for suffix in (
        "_INSTALLER_DATE",
        "_INSTALLER_SHA256",
        "_INSTALLER_URL",
        "_VERSION",
        "_SCOPE",
        "_SHA256",
        "_URL",
    ):
        if key.endswith(suffix):
            key = key.removesuffix(suffix)
            break
    return key.lower().replace("_", "-")


def _keys_to_tools(keys: tuple[str, ...]) -> tuple[str, ...]:
    """Return the sorted unique tool slugs for a file's keys, skipping Nix."""
    tools = {
        _key_tool(key) for key in keys if not key.startswith("NUCLEUS_NIX_INSTALLER_")
    }
    return tuple(sorted(tools))


def _tools(path: Path) -> tuple[str, ...]:
    """Return the sorted unique tool slugs one flat env file declares."""
    return _keys_to_tools(_keys(path))


def _derived_tools() -> tuple[str, ...]:
    """Return every tool slug declared across the three flat env files."""
    tools: set[str] = set()
    for path in _ENV_FILES:
        tools.update(_tools(path))
    return tuple(sorted(tools))


@functools.cache
def _nix_tools(attr: str, system: str) -> tuple[bool, str]:
    """Evaluate one flake attribute's tool list and return ``(ok, value)``."""
    try:
        nix = require_tool("nix")
    except AssertionError as error:
        return (
            False,
            f"EVALFAILED: nix eval failed for {attr} {system}; stderr: {error}",
        )
    completed = capture(
        (
            nix,
            "--option",
            "warn-dirty",
            "false",
            "eval",
            "--json",
            f"./src#packages.{system}.{attr}.passthru.toolNames",
        ),
        cwd=REPO_ROOT,
    )
    if completed.returncode != 0:
        return (
            False,
            (
                f"EVALFAILED: nix eval failed for {attr} {system}; "
                f"stderr: {completed.stderr}"
            ),
        )
    try:
        document = json.loads(completed.stdout)
    except json.JSONDecodeError as error:
        return (
            False,
            (
                "EVALFAILED: jq could not parse nix eval output for "
                f"{attr} {system}; stderr: {error}; nix stderr: {completed.stderr}"
            ),
        )
    if not isinstance(document, list) or not all(
        isinstance(item, str) for item in document
    ):
        return (
            False,
            (
                "EVALFAILED: jq could not parse nix eval output for "
                f"{attr} {system}; stderr: expected a list of strings; "
                f"nix stderr: {completed.stderr}"
            ),
        )
    return True, "\n".join(str(item) for item in document)


def _compare_tool_sets(label: str, expected: tuple[str, ...], actual: str) -> None:
    """Assert expected and actual tool sets are equal, naming either direction."""
    expected_set = set(expected)
    actual_set = set(actual.splitlines()) if actual else set()
    missing = sorted(expected_set - actual_set)
    extra = sorted(actual_set - expected_set)
    assert not missing and not extra, (
        f"{label}: undeclared installs: {' '.join(extra)} | "
        f"keys with no install: {' '.join(missing)}"
    )


@pytest.mark.parametrize("path", _ENV_FILES, ids=lambda path: path.name)
def test_flat_env_file_declares_pin_keys(path: Path) -> None:
    """Each flat env file declares well-formed, unique pin keys."""
    assert _values(path), f"no pin keys found in {path}"


@pytest.mark.parametrize(
    ("platform", "section", "path"),
    (
        ("posix", "provision", _POSIX_ENV),
        ("windows", "provision", _WINDOWS_ENV),
        ("posix", "check", _CHECK_ENV),
        ("windows", "check", _CHECK_ENV),
    ),
    ids=("posix-provision", "windows-provision", "posix-check", "windows-check"),
)
def test_versions_load_matches_flat_file_keys(
    platform: str, section: str, path: Path
) -> None:
    """The Python parser reads exactly the keys the flat file declares."""
    parsed = versions.load(path.parent, platform).keys(section)
    expected = _keys(path)
    assert parsed == expected, (
        f"python=[{' '.join(parsed)}] file=[{' '.join(expected)}]"
    )


@pytest.mark.parametrize("path", _ENV_FILES, ids=lambda path: path.name)
def test_flat_env_file_carries_no_section_marker(path: Path) -> None:
    """No flat env file carries a ``# ---`` section marker comment."""
    hits = [
        f"{number}:{line}"
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if line.startswith("# ---")
    ]
    assert not hits, " ".join(hits)


def test_posix_provision_declares_tools() -> None:
    """The POSIX provision file declares exactly the expected tool set."""
    assert _tools(_POSIX_ENV) == _POSIX_PROVISION_TOOLS


def test_windows_provision_declares_tools() -> None:
    """The Windows provision file declares exactly the expected tool set."""
    assert _tools(_WINDOWS_ENV) == _WINDOWS_PROVISION_TOOLS


def test_check_file_declares_shared_tools() -> None:
    """The shared check file declares exactly the expected check tool set."""
    assert _tools(_CHECK_ENV) == _CHECK_TOOLS


def test_duplicated_keys_across_platforms_have_identical_values() -> None:
    """A key present in both provision files carries one value."""
    posix = _values(_POSIX_ENV)
    windows = _values(_WINDOWS_ENV)
    conflicts = [
        key for key in sorted(set(posix) & set(windows)) if posix[key] != windows[key]
    ]
    assert not conflicts, "conflicting:" + "".join(f" {key}" for key in conflicts)


def test_posix_provision_declares_nix_installer_keys() -> None:
    """POSIX provisioning pins the Nix installer digest and URL."""
    keys = _keys(_POSIX_ENV)
    assert "NUCLEUS_NIX_INSTALLER_SHA256" in keys and (
        "NUCLEUS_NIX_INSTALLER_URL" in keys
    ), "missing NUCLEUS_NIX_INSTALLER_SHA256 or NUCLEUS_NIX_INSTALLER_URL"


def test_windows_provision_has_no_nix_installer_keys() -> None:
    """Windows provisioning declares no Nix installer keys."""
    keys = _keys(_WINDOWS_ENV)
    hits = [key for key in keys if key.startswith("NUCLEUS_NIX_INSTALLER_")]
    assert not hits, " ".join(hits)


def test_windows_tool_list_shows_no_nix() -> None:
    """Deriving Windows provision tools never yields nix."""
    assert "nix" not in _tools(_WINDOWS_ENV), (
        "derived Windows provision tools contain nix"
    )


def test_windows_provision_has_no_libnotify_keys() -> None:
    """Windows provisioning declares no libnotify keys."""
    keys = _keys(_WINDOWS_ENV)
    hits = [key for key in keys if key.startswith("NUCLEUS_LIBNOTIFY_")]
    assert not hits, " ".join(hits)


@pytest.mark.skipif(sys.platform == "win32", reason="Nix is unavailable on Windows")
@pytest.mark.parametrize("system", ("x86_64-linux", "aarch64-darwin"))
@pytest.mark.parametrize(
    ("attr", "env_file"),
    (("bootstrap-deps", _POSIX_ENV), ("bootstrap-check-deps", _CHECK_ENV)),
)
def test_flake_tool_list_matches_env_file(
    system: str, attr: str, env_file: Path
) -> None:
    """The flake's toolNames list equals the flat env file's tool set both ways."""
    expected = _tools(env_file)
    if system == "aarch64-darwin" and attr == "bootstrap-deps":
        expected = tuple(tool for tool in expected if tool != "libnotify")
    ok, value = _nix_tools(attr, system)
    label = f"{attr} {system} matches {env_file.name} keys"
    if not ok:
        pytest.fail(f"nix evaluates {attr} {system} tool list: {value[:200]}")
    _compare_tool_sets(label, expected, value)


def test_libnotify_scope_key_declares_linux() -> None:
    """The libnotify scope pin is exactly linux."""
    lines = _POSIX_ENV.read_text(encoding="utf-8").splitlines()
    assert "NUCLEUS_LIBNOTIFY_SCOPE=linux" in lines, (
        "missing NUCLEUS_LIBNOTIFY_SCOPE=linux in POSIX provision file"
    )


@pytest.mark.skipif(sys.platform == "win32", reason="Nix is unavailable on Windows")
def test_bootstrap_deps_mounts_libnotify_only_on_linux() -> None:
    """Linux bootstrap-deps includes libnotify while macOS omits it."""
    linux_ok, linux_tools = _nix_tools("bootstrap-deps", "x86_64-linux")
    mac_ok, mac_tools = _nix_tools("bootstrap-deps", "aarch64-darwin")
    linux_lines = linux_tools.splitlines() if linux_ok else []
    mac_lines = mac_tools.splitlines() if mac_ok else []
    assert (
        linux_ok
        and mac_ok
        and "libnotify" in linux_lines
        and "libnotify" not in mac_lines
    ), (
        "bootstrap-deps mounts libnotify only on Linux: "
        f"linux=[{' '.join(linux_lines)}] mac=[{' '.join(mac_lines)}]"
    )


@pytest.mark.parametrize(
    "installer",
    (_POSIX_INSTALLER, _PS_INSTALLER),
    ids=("bootstrap.sh", "bootstrap.ps1"),
)
def test_installers_carry_no_section_marker(installer: Path) -> None:
    """Neither installer parses the env sections itself."""
    hits: list[str] = []
    for number, line in enumerate(
        installer.read_text(encoding="utf-8").splitlines(), 1
    ):
        if re.match(r"^# --- (PROVISION|CHECK-ONLY): (POSIX|WINDOWS)", line):
            hits.append(f"{number}:{line}")
    assert not hits, " ".join(hits)


def test_bootstrap_sh_hands_its_argument_vector_to_nucleus_bootstrap() -> None:
    """The POSIX wrapper imports the Python entry and forwards every argument."""
    text = _POSIX_INSTALLER.read_text(encoding="utf-8")
    assert (
        "from nucleus_bootstrap import main" in text
        and 'nucleus bootstrap "$@"' in text
    ), "missing the nucleus_bootstrap entry import or the forwarded vector"


def test_bootstrap_ps1_hands_its_argument_vector_to_nucleus_bootstrap() -> None:
    """The Windows wrapper imports the Python entry and forwards every argument."""
    text = _PS_INSTALLER.read_text(encoding="utf-8")
    assert "from nucleus_bootstrap import main" in text and "@args" in text, (
        "missing the nucleus_bootstrap entry import or @args"
    )


def test_no_key_carries_a_host_token() -> None:
    """Env-file key names carry no host-specific token."""
    keys = [key for path in _ENV_FILES for key in _keys(path)]
    hits = [
        key
        for key in keys
        if re.search(r"MACOS|LINUX|WINDOWS|DARWIN", key, re.IGNORECASE)
    ]
    assert not hits, " ".join(hits)


@pytest.mark.parametrize("tool", _derived_tools())
def test_core_nix_declares_derived_tool(tool: str) -> None:
    """Each derived tool has a managedPackages entry in core/default.nix."""
    core_tool = "yq-go" if tool == "yq" else tool
    text = _CORE.read_text(encoding="utf-8")
    pattern = rf'^    ("{re.escape(core_tool)}"|{re.escape(core_tool)}) = \{{'
    assert re.search(pattern, text, re.MULTILINE), (
        f"no managedPackages entry for {core_tool}"
    )


def test_cli_spec_declares_with_check_deps() -> None:
    """The CLI spec declares the opt-in check-only dependency flag."""
    text = _SPEC.read_text(encoding="utf-8")
    assert '"--with-check-deps"' in text, f"missing from {_SPEC}"


def test_ci_opts_in_to_check_deps_on_both_hosts() -> None:
    """Both CI bootstrap steps pass their host's check-deps flag."""
    text = _CI.read_text(encoding="utf-8")
    assert "--with-check-deps" in text and "-WithCheckDeps" in text, (
        "missing flag in bootstrap steps"
    )


def test_generated_completions_and_profile_match_the_cli_spec() -> None:
    """The generator's check mode passes against the tracked tree."""
    driver = (
        "import sys; sys.path.insert(0, sys.argv[1]); "
        "from nucleus_check.completions.generate import main; "
        "raise SystemExit(main(tuple(sys.argv[2:])))"
    )
    completed = project_python(("-c", driver, str(REPO_ROOT / "src"), "--check"))
    output = completed.stdout + completed.stderr
    assert completed.returncode == 0, output[:200]


@pytest.mark.skipif(
    sys.platform == "win32", reason="bootstrap.sh is the POSIX installer"
)
@pytest.mark.parametrize(
    ("name", "arguments", "trailer"),
    (
        ("default", ("--no-apply", "--no-ai-sync"), "--no-apply --no-ai-sync"),
        (
            "flagged",
            ("--no-apply", "--with-check-deps"),
            "--no-apply --with-check-deps",
        ),
    ),
)
def test_bootstrap_sh_forwards_argument_vector_through_uv(
    tmp_path: Path, name: str, arguments: tuple[str, ...], trailer: str
) -> None:
    """The POSIX wrapper reaches its uv handover and passes the full arguments."""
    bash = require_tool("bash")
    dirname = require_tool("dirname")
    bin_dir = tmp_path / f"bin-{name}"
    bin_dir.mkdir()
    os.symlink(bash, bin_dir / "bash")
    os.symlink(dirname, bin_dir / "dirname")
    uv_stub = bin_dir / "uv"
    uv_stub.write_text(
        "#!/usr/bin/env bash\n"
        'printf \'%s\\n\' "$*" >>"$NUCLEUS_TEST_BOOTSTRAP_TRACE"\n',
        encoding="utf-8",
    )
    uv_stub.chmod(0o755)
    trace = tmp_path / f"trace-{name}"
    empty_home = tmp_path / "empty-home"
    empty_home.mkdir()
    env = dict(os.environ)
    env.pop("NUCLEUS_BOOTSTRAP_CHECK_DEPS", None)
    env.update(
        {
            "HOME": str(empty_home),
            "NUCLEUS_REPO_ROOT": str(REPO_ROOT),
            "NUCLEUS_TEST_BOOTSTRAP_TRACE": str(trace),
            "PATH": str(bin_dir),
        }
    )
    completed = capture(
        (bash, str(_POSIX_INSTALLER), *arguments),
        cwd=REPO_ROOT,
        env=env,
    )
    output = completed.stdout + completed.stderr
    assert completed.returncode == 0, f"rc={completed.returncode}: {output[-200:]}"
    trace_text = trace.read_text(encoding="utf-8") if trace.is_file() else ""
    pattern = rf"^.*nucleus bootstrap {re.escape(trailer)}$"
    assert re.search(pattern, trace_text, re.MULTILINE), (
        f"trace=[{' '.join(trace_text.splitlines())}]"
    )
