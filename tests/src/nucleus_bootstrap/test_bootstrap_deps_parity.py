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
from collections.abc import Mapping
from pathlib import Path
from typing import cast

import pytest
import yaml

from nucleus.core.nixconf import nix_config
from nucleus_bootstrap import versions
from tests.scripts_support import (
    REPO_ROOT,
    capture,
    project_python,
    require_tool,
)

"""Public API of this test module (empty)."""
__all__ = ()

"""The environment every Nix evaluation in this module runs with."""
_NIX_ENV = {**os.environ, "NIX_CONFIG": nix_config(os.environ.get("NIX_CONFIG"))}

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

"""The macOS Packer template that bootstraps a nucleus guest."""
_MACOS_PACKER = REPO_ROOT / "src/nucleus_vm/macOS/packer.pkr.hcl"

"""The macOS host document that records the synthetic mount bootstrap owner."""
_MACOS_FILESYSTEM_SCOPE = REPO_ROOT / "src/nucleus_macos/host/filesystem-scope.nix"

"""The nix module declaring every managed package entry."""
_CORE = REPO_ROOT / "src/nucleus/core/default.nix"

"""The flake that derives bootstrap tools and the devShells."""
_FLAKE = REPO_ROOT / "src/flake.nix"

"""The CLI spec that declares the opt-in check-deps flag."""
_SPEC = REPO_ROOT / "src/nucleus_check/completions/nucleus-cli-spec.json"

"""The CI workflow that opts in to check-only dependencies."""
_CI = REPO_ROOT / ".github/workflows/ci.yml"

"""The lockfile that owns PowerShell and module pins."""
_LOCKFILE = REPO_ROOT / "src/lockfiles/lockfile.json"

"""The tool names the POSIX provision file must declare."""
_POSIX_PROVISION_TOOLS: tuple[str, ...] = (
    "7zip",
    "gnupg",
    "sops",
    "ssh-to-age",
    "uv",
)

"""The tool names the Windows provision file must declare."""
_WINDOWS_PROVISION_TOOLS: tuple[str, ...] = (
    "7zip",
    "dsc",
    "gnupg",
    "sops",
    "uv",
)

"""The tool names the shared check-only file must declare."""
_CHECK_TOOLS: tuple[str, ...] = (
    "actionlint",
    "bun",
    "check-jsonschema",
    "packer",
    "pinact",
    "pwsh",
    "shfmt",
    "taplo",
    "treefmt",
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
        env=_NIX_ENV,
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


def test_7zip_pin_is_latest_in_both_provision_files() -> None:
    """Both provision files pin 7-Zip to latest with the shared policy."""
    assert _values(_POSIX_ENV)["NUCLEUS_7ZIP_VERSION"] == "latest"
    assert _values(_WINDOWS_ENV)["NUCLEUS_7ZIP_VERSION"] == "latest"


def test_uv_pin_stays_in_both_platform_files_with_same_value() -> None:
    """uv remains entry-owned in both platform provision files at one value."""
    posix = _values(_POSIX_ENV)
    windows = _values(_WINDOWS_ENV)
    assert posix["NUCLEUS_UV_VERSION"] == windows["NUCLEUS_UV_VERSION"]


def test_provision_files_carry_no_check_only_tools() -> None:
    """Check-only tools are absent from both provision files."""
    forbidden = {
        "NUCLEUS_BUN_VERSION",
        "NUCLEUS_PACKER_VERSION",
        "NUCLEUS_PWSH_VERSION",
        "NUCLEUS_TREEFMT_VERSION",
    }
    posix = sorted(forbidden & set(_keys(_POSIX_ENV)))
    windows = sorted(forbidden & set(_keys(_WINDOWS_ENV)))
    assert not posix and not windows, f"posix={posix} windows={windows}"


def test_posix_provision_has_no_libnotify_keys() -> None:
    """POSIX provisioning declares no libnotify keys."""
    keys = _keys(_POSIX_ENV)
    hits = [key for key in keys if key.startswith("NUCLEUS_LIBNOTIFY_")]
    assert not hits, " ".join(hits)


def test_pwsh_version_matches_lockfile_microsoft_powershell() -> None:
    """The check pwsh pin matches the lockfile Microsoft.PowerShell version."""
    check = _values(_CHECK_ENV)
    lockfile = json.loads(_LOCKFILE.read_text(encoding="utf-8"))
    assert check["NUCLEUS_PWSH_VERSION"] == "7.6.9.0"
    assert check["NUCLEUS_PWSH_VERSION"] == lockfile["winget"]["Microsoft.PowerShell"]


def test_module_versions_come_from_psgallery_not_env_files() -> None:
    """PowerShell module pins live in psgallery only, not bootstrap env files."""
    lockfile = json.loads(_LOCKFILE.read_text(encoding="utf-8"))
    modules = tuple(lockfile["psgallery"])
    assert modules, "psgallery has no module pins"
    env_keys = [key for path in _ENV_FILES for key in _keys(path)]
    hits = [
        key
        for key in env_keys
        for module in modules
        if module.replace("-", "_").upper() in key
    ]
    assert not hits, " ".join(hits)


def test_duplicated_keys_across_platforms_have_identical_values() -> None:
    """A key present in both provision files carries one value."""
    posix = _values(_POSIX_ENV)
    windows = _values(_WINDOWS_ENV)
    conflicts = [
        key for key in sorted(set(posix) & set(windows)) if posix[key] != windows[key]
    ]
    assert not conflicts, "conflicting:" + "".join(f" {key}" for key in conflicts)


def test_provision_and_check_files_are_disjoint() -> None:
    """No key is declared in both a provision file and the shared check file."""
    posix = set(_values(_POSIX_ENV))
    windows = set(_values(_WINDOWS_ENV))
    check = set(_values(_CHECK_ENV))
    conflicts = sorted((posix & check) | (windows & check))
    assert not conflicts, "shared namespace conflict: " + " ".join(conflicts)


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


def _package_tools(path: Path) -> tuple[str, ...]:
    """Return managed package tool slugs from an env file, excluding entry-owned tools."""
    return tuple(tool for tool in _tools(path) if tool not in {"uv"})


def _expected_bootstrap_package_tools(platform: str) -> tuple[str, ...]:
    """Return the bootstrap per-tool package names expected for ``platform``."""
    provision_path = _WINDOWS_ENV if platform == "windows" else _POSIX_ENV
    provision = _package_tools(provision_path)
    check = tuple(
        tool
        for tool in _package_tools(_CHECK_ENV)
        if platform != "windows" or tool != "treefmt"
    )
    return tuple(sorted(set(provision) | set(check)))


@functools.cache
def _nix_eval_json(expr: str, *, apply: str | None = None) -> tuple[bool, object]:
    """Evaluate a flake Nix expression and return ``(ok, parsed value or error)``."""
    try:
        nix = require_tool("nix")
    except AssertionError as error:
        return False, f"EVALFAILED: {error}"
    command = [
        nix,
        "--option",
        "warn-dirty",
        "false",
        "eval",
        "--json",
        f"./src#{expr}",
    ]
    if apply is not None:
        command.extend(["--apply", apply])
    completed = capture(tuple(command), cwd=REPO_ROOT, env=_NIX_ENV)
    if completed.returncode != 0:
        return False, f"EVALFAILED: {completed.stderr[:300]}"
    try:
        return True, json.loads(completed.stdout)
    except json.JSONDecodeError as error:
        return False, f"EVALFAILED: {error}"


@functools.cache
def _bootstrap_package_attrs(system: str) -> tuple[bool, tuple[str, ...] | str]:
    """Return the bootstrap package attr names for ``system``."""
    ok, value = _nix_eval_json(f"packages.{system}", apply="builtins.attrNames")
    if not ok:
        return False, str(value)
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        return False, f"EVALFAILED: expected string list, got {type(value)!r}"
    names = tuple(
        sorted(
            name
            for name in value
            if isinstance(name, str) and name.startswith("bootstrap-")
        )
    )
    return True, names


@pytest.mark.skipif(sys.platform == "win32", reason="Nix is unavailable on Windows")
@pytest.mark.parametrize("system", ("x86_64-linux", "aarch64-darwin"))
def test_flake_has_expected_bootstrap_per_tool_packages(system: str) -> None:
    """Each expected tool has a bootstrap-<tool> package attr for the system."""
    platform = "darwin" if system == "aarch64-darwin" else "linux"
    expected = tuple(
        f"bootstrap-{tool}" for tool in _expected_bootstrap_package_tools(platform)
    )
    ok, value = _bootstrap_package_attrs(system)
    if not ok:
        pytest.fail(f"nix evaluates bootstrap attrs for {system}: {value}")
    actual = value
    missing = sorted(set(expected) - set(actual))
    extra = sorted(set(actual) - set(expected))
    assert not missing and not extra, (
        f"{system}: missing={' '.join(missing)} extra={' '.join(extra)}"
    )


@pytest.mark.skipif(sys.platform == "win32", reason="Nix is unavailable on Windows")
@pytest.mark.parametrize("system", ("x86_64-linux", "aarch64-darwin"))
def test_flake_has_no_aggregate_bootstrap_packages(system: str) -> None:
    """The old aggregate bootstrap package attrs are absent."""
    ok, value = _bootstrap_package_attrs(system)
    if not ok:
        pytest.fail(f"nix evaluates bootstrap attrs for {system}: {value}")
    forbidden = {"bootstrap-deps", "bootstrap-check-deps"}
    present = sorted(forbidden & set(value))
    assert not present, f"{system}: {present}"


@pytest.mark.skipif(sys.platform == "win32", reason="Nix is unavailable on Windows")
@pytest.mark.parametrize("system", ("x86_64-linux", "aarch64-darwin"))
def test_flake_bootstrap_packages_exclude_uv_and_libnotify(system: str) -> None:
    """Entry-owned uv and dropped libnotify are absent from bootstrap packages."""
    ok, value = _bootstrap_package_attrs(system)
    if not ok:
        pytest.fail(f"nix evaluates bootstrap attrs for {system}: {value}")
    forbidden = {"bootstrap-uv", "bootstrap-libnotify"}
    present = sorted(forbidden & set(value))
    assert not present, f"{system}: {present}"


@pytest.mark.skipif(sys.platform == "win32", reason="Nix is unavailable on Windows")
@pytest.mark.parametrize("system", ("x86_64-linux", "aarch64-darwin"))
def test_flake_treefmt_is_posix_scoped_and_kept_separately(system: str) -> None:
    """treefmt stays as a separate output and bootstrap-treefmt exists on POSIX."""
    ok, names = _nix_eval_json(f"packages.{system}", apply="builtins.attrNames")
    if not ok:
        pytest.fail(f"nix evaluates package attrs for {system}: {names}")
    assert isinstance(names, list)
    assert "treefmt" in names, f"{system}: missing treefmt output"
    assert "bootstrap-treefmt" in names, f"{system}: missing bootstrap-treefmt"


def test_windows_bootstrap_packages_exclude_treefmt_by_mapping() -> None:
    """Treefmt is POSIX-scoped and absent from Windows bootstrap packages."""
    assert "treefmt" not in _expected_bootstrap_package_tools("windows")
    assert "treefmt" in _expected_bootstrap_package_tools("linux")
    assert "treefmt" in _expected_bootstrap_package_tools("darwin")


def _version_tuple(text: str) -> tuple[int, ...]:
    """Return a comparable version tuple from ``text``."""
    return tuple(int(part) for part in re.findall(r"\d+", text))


def _version_at_least(actual: str, minimum: str) -> bool:
    """Return whether ``actual`` satisfies the ``minimum`` version."""
    actual_parts = _version_tuple(actual)
    minimum_parts = _version_tuple(minimum)
    length = max(len(actual_parts), len(minimum_parts))
    return actual_parts + (0,) * (length - len(actual_parts)) >= minimum_parts + (
        0,
    ) * (length - len(minimum_parts))


@pytest.mark.skipif(sys.platform == "win32", reason="Nix is unavailable on Windows")
@pytest.mark.parametrize("system", ("x86_64-linux", "aarch64-darwin"))
def test_flake_7zip_package_maps_to_nixpkgs_7zip(system: str) -> None:
    """The shared 7zip bootstrap package resolves to the Nixpkgs 7-Zip package."""
    ok, value = _nix_eval_json(f"packages.{system}.bootstrap-7zip.pname")
    if not ok:
        pytest.fail(f"nix evaluates bootstrap-7zip pname for {system}: {value}")
    assert value == "7zz"


@pytest.mark.skipif(sys.platform == "win32", reason="Nix is unavailable on Windows")
@pytest.mark.parametrize("system", ("x86_64-linux", "aarch64-darwin"))
def test_flake_bootstrap_powershell_satisfies_minimum(system: str) -> None:
    """The POSIX PowerShell package satisfies the 7.6.9.0 check minimum."""
    ok, value = _nix_eval_json(f"packages.{system}.bootstrap-pwsh.version")
    if not ok:
        pytest.fail(f"nix evaluates bootstrap-pwsh version for {system}: {value}")
    assert isinstance(value, str)
    assert _version_at_least(value, "7.6.9.0"), value


@pytest.mark.skipif(sys.platform == "win32", reason="Nix is unavailable on Windows")
@pytest.mark.parametrize("system", ("x86_64-linux", "aarch64-darwin"))
def test_flake_bootstrap_gnupg_fetches_the_pinned_source(system: str) -> None:
    """The POSIX GnuPG source URL names the env pin and carries a hash."""
    minimum = _values(_POSIX_ENV)["NUCLEUS_GNUPG_VERSION"]
    ok, urls = _nix_eval_json(f"packages.{system}.bootstrap-gnupg.src.urls")
    if not ok:
        pytest.fail(f"nix evaluates bootstrap-gnupg src.urls for {system}: {urls}")
    assert isinstance(urls, list)
    expected = f"gnupg-{minimum}.tar.bz2"
    assert any(isinstance(url, str) and expected in url for url in urls), (
        f"no source URL names {expected}: {urls}"
    )
    ok, digest = _nix_eval_json(f"packages.{system}.bootstrap-gnupg.src.outputHash")
    if not ok:
        pytest.fail(
            f"nix evaluates bootstrap-gnupg src.outputHash for {system}: {digest}"
        )
    assert isinstance(digest, str) and digest


def _bootstrap_version_pins() -> dict[str, str]:
    """Return tool -> minimum version from the POSIX and check env files."""
    pins: dict[str, str] = {}
    for path in (_POSIX_ENV, _CHECK_ENV):
        for key, value in _values(path).items():
            if key.endswith("_VERSION") and value != "latest":
                pins[_key_tool(key)] = value
    return pins


@pytest.mark.skipif(sys.platform == "win32", reason="Nix is unavailable on Windows")
@pytest.mark.parametrize("system", ("x86_64-linux", "aarch64-darwin"))
def test_flake_bootstrap_packages_satisfy_env_minimums(system: str) -> None:
    """Every version-pinned bootstrap package meets its env-file minimum."""
    pins = _bootstrap_version_pins()
    tools = sorted(tool for tool in pins if tool not in {"treefmt", "uv"})
    nix_tools = " ".join(json.dumps(tool) for tool in tools)
    apply = (
        "p: builtins.listToAttrs (map (t: { name = t; value = "
        '(builtins.getAttr ("bootstrap-" + t) p).version; }) [' + nix_tools + "])"
    )
    ok, value = _nix_eval_json(f"packages.{system}", apply=apply)
    if not ok:
        pytest.fail(f"nix evaluates bootstrap versions for {system}: {value}")
    assert isinstance(value, dict)
    failures = [
        f"{tool}: {value[tool]} < {pins[tool]}"
        for tool in tools
        if not _version_at_least(str(value[tool]), pins[tool])
    ]
    assert not failures, f"{system}: " + ", ".join(failures)


@pytest.mark.skipif(sys.platform == "win32", reason="Nix is unavailable on Windows")
@pytest.mark.parametrize("system", ("x86_64-linux", "aarch64-darwin"))
def test_flake_treefmt_wrapper_uses_env_pinned_version(system: str) -> None:
    """The treefmt wrapper has no version attribute, so check its wrapped binary."""
    minimum = _bootstrap_version_pins()["treefmt"]
    ok, value = _nix_eval_json(f"packages.{system}.bootstrap-treefmt.text")
    if not ok:
        pytest.fail(f"nix evaluates bootstrap-treefmt text for {system}: {value}")
    assert isinstance(value, str)
    assert f"treefmt-{minimum}" in value, value[:300]


@pytest.mark.skipif(sys.platform == "win32", reason="Nix is unavailable on Windows")
@pytest.mark.parametrize("system", ("x86_64-linux", "aarch64-darwin"))
@pytest.mark.parametrize("tool", ("bun", "packer", "treefmt", "pwsh"))
def test_flake_check_only_bootstrap_tools_resolve(system: str, tool: str) -> None:
    """Check-only bootstrap tools resolve to derivations for POSIX systems."""
    ok, value = _nix_eval_json(f"packages.{system}.bootstrap-{tool}.name")
    if not ok:
        pytest.fail(f"nix evaluates bootstrap-{tool} name for {system}: {value}")
    assert isinstance(value, str) and value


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
    """The POSIX wrapper runs locked uv and forwards every argument."""
    text = _POSIX_INSTALLER.read_text(encoding="utf-8")
    assert 'run --locked --project "$SCRIPT_DIR/.."' in text
    assert 'nucleus bootstrap "$@"' in text
    assert "from nucleus_bootstrap import main" not in text


def test_bootstrap_ps1_hands_its_argument_vector_to_nucleus_bootstrap() -> None:
    """The Windows wrapper runs locked uv and forwards every argument."""
    text = _PS_INSTALLER.read_text(encoding="utf-8")
    assert "uv run --locked --project" in text
    assert "nucleus bootstrap" in text
    assert "@forwardedArgs" in text
    assert "\n$args =" not in text
    assert "from nucleus_bootstrap import main" not in text


def test_bootstrap_ps1_does_not_depend_on_python_handover() -> None:
    """The Windows wrapper owns uv and does not depend on python-handover.ps1."""
    text = _PS_INSTALLER.read_text(encoding="utf-8")
    assert "python-handover.ps1" not in text
    assert "Find-NucleusPythonInterpreter" not in text
    assert "python3.13" not in text
    assert "python3.12" not in text


def test_pwsh_nix_activation_uses_the_central_verb_and_strict_marker() -> None:
    """Home Manager runs the strict four-argument verb with the Linux wrapper path."""
    text = (REPO_ROOT / "src/nucleus_utils/pwsh.nix").read_text(encoding="utf-8")
    assert "sudoCommand" not in text
    assert "privilege-command" not in text
    assert "pkgs.sudo" not in text
    assert (
        r'sudoPathPrefix = lib.optionalString pkgs.stdenv.hostPlatform.isLinux "PATH=\"/run/wrappers/bin:$PATH\" ";'
        in text
    )
    assert text.count("install-pwsh-module") == 2
    assert (
        text.count(
            '${sudoPathPrefix}NUCLEUS_NONINTERACTIVE=1 "${nucleusApps.nucleus}/bin/nucleus" '
            "packages install-pwsh-module \\\n"
        )
        == 2
    )


def test_macos_packer_bootstraps_with_the_apply_subcommand() -> None:
    """The macOS Packer provisioner uses the bootstrap apply subcommand."""
    text = _MACOS_PACKER.read_text(encoding="utf-8")
    assert "./scripts/bootstrap.sh apply" in text
    assert "./scripts/bootstrap.sh --apply" not in text


def test_filesystem_scope_points_at_the_bootstrap_module() -> None:
    """The macOS synthetic mount comment names the Python bootstrap module."""
    text = _MACOS_FILESYSTEM_SCOPE.read_text(encoding="utf-8")
    assert "ensure_macos_nix_mount" in text
    assert "src/nucleus_bootstrap/posix.py" in text
    assert "scripts/bootstrap.sh" not in text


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
    core_name = {
        "pwsh": "powershell",
        "yq": "yq-go",
    }.get(tool, tool)
    text = _CORE.read_text(encoding="utf-8")
    pattern = rf'^    ("{re.escape(core_name)}"|{re.escape(core_name)}) = \{{'
    assert re.search(pattern, text, re.MULTILINE), (
        f"no managedPackages entry for {core_name}"
    )


def test_devshell_packages_come_from_pinned_nixpkgs_through_shared_overrides() -> None:
    """The devShell packages import pinned nixpkgs plus the shared override overlay.

    nixpkgs-next is named only in src/nucleus_packages/nixpkgs-overrides.nix, which
    mkDevPkgs applies through its overlay, so the devShell block names no
    nixpkgs-next input of its own.
    """
    text = _FLAKE.read_text(encoding="utf-8")
    start = text.index("mkDevPkgs =")
    block = text[start : text.index("pkgsDevMac", start)]
    assert "import nixpkgs {" in block, "mkDevPkgs does not import the pinned nixpkgs"
    assert "nixpkgsOverrides.overlay" in block, (
        "mkDevPkgs does not apply the shared nixpkgsOverrides.overlay"
    )
    assert "nixpkgs-next" not in block, (
        "mkDevPkgs reads nixpkgs-next directly instead of the shared overlay"
    )
    assert "pkgsDevMac = mkDevPkgs systems.mac;" in text
    assert "pkgsDevLinux = mkDevPkgs systems.linux;" in text
    assert "pkgsDevMac.mkShell" in text and "pkgsDevLinux.mkShell" in text


def test_devshell_comment_names_the_authoritative_env_files() -> None:
    """The devShell comment names the flat env files as the authoritative pins."""
    text = _FLAKE.read_text(encoding="utf-8")
    index = text.index("devShells = {")
    comment = text[max(0, index - 600) : index]
    missing = [
        name
        for name in (
            "scripts/bootstrap.posix.env",
            "scripts/bootstrap.windows.env",
            "scripts/bootstrap.check.env",
        )
        if name not in comment
    ]
    assert not missing, "devShell comment omits: " + " ".join(missing)


@pytest.mark.parametrize("version", ("1.4.2", "1.15.4"))
def test_flake_carries_no_retired_bootstrap_version_literal(version: str) -> None:
    """Bootstrap versions live in the env files, never as flake literals."""
    assert version not in _FLAKE.read_text(encoding="utf-8")


def test_flake_bootstrap_parser_rejects_malformed_and_duplicate_lines() -> None:
    """The flake parser enforces the same line shape and duplicate rule as Python."""
    text = _FLAKE.read_text(encoding="utf-8")
    start = text.index("readBootstrapEnv =")
    block = text[start : text.index("bootstrapPosixValues", start)]
    assert 'builtins.match "NUCLEUS_[A-Z0-9_]+=.*"' in block
    assert "invalid bootstrap pin line" in block
    assert "duplicate bootstrap pin key" in block


def test_flake_bootstrap_rejects_cross_file_overlap() -> None:
    """The flake rejects a key declared in a platform file and the check file."""
    text = _FLAKE.read_text(encoding="utf-8")
    start = text.index("bootstrapRejectOverlap =")
    block = text[start : text.index("bootstrapToolFromKey", start)]
    assert "builtins.hasAttr key bootstrapCheckValues" in block
    assert "bootstrap pin key ${builtins.head overlap} is also declared in" in block
    assert "bootstrapPosixValues = bootstrapRejectOverlap" in block
    assert "bootstrapWindowsValues = bootstrapRejectOverlap" in block
    assert "bootstrapToolScope platform tool" in text


def test_flake_carries_no_env_version_literal() -> None:
    """No version pinned by scripts/bootstrap.*.env is repeated in the flake."""
    text = _FLAKE.read_text(encoding="utf-8")
    literals = sorted(
        {
            value
            for path in _ENV_FILES
            for key, value in _values(path).items()
            if key.endswith("_VERSION") and value != "latest"
        }
    )
    present = [value for value in literals if value in text]
    assert not present, "version literals in src/flake.nix: " + " ".join(present)


def test_cli_spec_declares_with_check_deps() -> None:
    """The CLI spec declares the opt-in check-only dependency flag."""
    text = _SPEC.read_text(encoding="utf-8")
    assert '"--with-check-deps"' in text, f"missing from {_SPEC}"


def test_ci_opts_in_to_check_deps_on_both_hosts() -> None:
    """Both CI bootstrap steps pass the shared check-deps flag."""
    text = _CI.read_text(encoding="utf-8")
    assert text.count("--with-check-deps") >= 2, "missing flag in bootstrap steps"


def _ci_steps() -> tuple[Mapping[str, object], ...]:
    """Return every step mapping from the CI workflow's build job."""
    loaded: object = yaml.safe_load(_CI.read_text(encoding="utf-8"))
    assert isinstance(loaded, Mapping), f"{_CI} is not a YAML mapping"
    jobs = cast("Mapping[str, object]", loaded).get("jobs")
    assert isinstance(jobs, Mapping), f"{_CI} has no jobs mapping"
    build = cast("Mapping[str, object]", jobs).get("build")
    assert isinstance(build, Mapping), f"{_CI} has no build job"
    steps = cast("Mapping[str, object]", build).get("steps")
    assert isinstance(steps, list), f"{_CI} build job has no steps list"
    return tuple(
        cast("Mapping[str, object]", step)
        for step in cast("list[object]", steps)
        if isinstance(step, Mapping)
    )


def test_ci_setup_uv_version_matches_env_pins() -> None:
    """The CI setup-uv version matches the uv pin in both provision env files."""
    setup = [
        step
        for step in _ci_steps()
        if str(step.get("uses", "")).startswith("astral-sh/setup-uv@")
    ]
    assert len(setup) == 1, f"expected one setup-uv step, found {len(setup)}"
    with_block = setup[0].get("with")
    assert isinstance(with_block, Mapping), "setup-uv step has no with mapping"
    version = cast("Mapping[str, object]", with_block).get("version")
    for path in (_POSIX_ENV, _WINDOWS_ENV):
        pinned = _values(path)["NUCLEUS_UV_VERSION"]
        assert version == pinned, (
            f"setup-uv version {version!r} != {path.name} NUCLEUS_UV_VERSION {pinned!r}"
        )


def test_ci_bootstrap_steps_pass_check_deps_and_verbose() -> None:
    """Each CI bootstrap step (shell and PS1) passes the shared flags."""
    runs = [
        str(step.get("run", ""))
        for step in _ci_steps()
        if "scripts/bootstrap.sh" in str(step.get("run", ""))
        or "scripts/bootstrap.ps1" in str(step.get("run", ""))
    ]
    assert len(runs) == 2, f"expected two bootstrap steps, found {len(runs)}"
    shells = [run for run in runs if "scripts/bootstrap.sh" in run]
    powershells = [run for run in runs if "scripts/bootstrap.ps1" in run]
    assert len(shells) == 1, f"expected one bootstrap.sh step, found {len(shells)}"
    assert len(powershells) == 1, (
        f"expected one bootstrap.ps1 step, found {len(powershells)}"
    )
    for run in runs:
        assert "--force-admin" in run, f"missing --force-admin in: {run}"
        assert "--with-check-deps" in run, f"missing --with-check-deps in: {run}"
        assert "--verbose" in run, f"missing --verbose in: {run}"


def test_ci_nix_installer_comment_names_build_provenance_once() -> None:
    """The CI comment explains the nix-installer warning by name only once."""
    text = _CI.read_text(encoding="utf-8")
    assert text.count("build-provenance") == 1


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


def _pinned_uv_version() -> str:
    """Return the pinned uv version from the POSIX env file."""
    for line in _POSIX_ENV.read_text(encoding="utf-8").splitlines():
        if line.startswith("NUCLEUS_UV_VERSION="):
            return line.partition("=")[2]
    raise AssertionError("NUCLEUS_UV_VERSION missing")


@pytest.mark.skipif(
    sys.platform == "win32", reason="bootstrap.sh is the POSIX installer"
)
@pytest.mark.parametrize(
    ("name", "arguments", "trailer"),
    (
        ("default", ("apply", "--no-ai-sync"), "apply --no-ai-sync"),
        (
            "flagged",
            ("--with-check-deps", "apply", "--message", "two words"),
            "--with-check-deps apply --message two words",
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
    uv_version = _pinned_uv_version()
    uv_stub = bin_dir / "uv"
    uv_stub.write_text(
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        'if [ "${1:-}" = "--version" ]; then\n'
        f"  printf '%s\\n' 'uv {uv_version} (fake)'\n"
        "  exit 0\n"
        "fi\n"
        'printf \'%s\\n\' "$*" >>"$NUCLEUS_TEST_BOOTSTRAP_TRACE"\n',
        encoding="utf-8",
    )
    uv_stub.chmod(0o755)
    curl_stub = bin_dir / "curl"
    curl_stub.write_text(
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        'if [ "${1:-}" = "--version" ]; then\n'
        "  printf '%s\\n' 'curl 8.0.0 (fake)'\n"
        "  exit 0\n"
        "fi\n"
        "exit 1\n",
        encoding="utf-8",
    )
    curl_stub.chmod(0o755)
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
            "PATH": str(bin_dir) + os.pathsep + "/usr/bin:/bin",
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
