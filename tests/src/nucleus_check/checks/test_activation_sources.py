"""Tests for step 17: every repository path the activation names exists."""

import json
from pathlib import Path

import pytest

from nucleus_check.checks import activation_sources
from nucleus_check.registration import StepContext
from tests.src.nucleus_check.checks._steps import make_context

"""Public API of this test module (empty)."""
__all__ = ()

"""The payload pins the fixture registry declares, relative to the checkout."""
_PAYLOADS = (
    "src/users/default/codex/litellm-config.toml",
    "src/users/default/pi/litellm-models.json",
)

"""The rv packages the fixture manifest declares, each covered by its lockfile."""
_RV_PACKAGES = ("DBI", "jsonlite")

"""The repository root this test file lives under, so the step can read its module."""
_REPO_ROOT = Path(__file__).resolve().parents[4]

"""A POSIX home-manager module whose rv entry sits behind the Windows host test."""
_POSIX_MODULE = """\
{
  config = {
    provisionRvPackages = lib.mkIf pkgs.stdenv.hostPlatform.isWindows (
      lib.hm.dag.entryAfter [ "provisionHarnessModels" ] ''
        nucleus packages sync-rv "${repoRoot}"
      ''
    );
  };
}
"""

"""A POSIX home-manager module that merges the gated rv entry with an ungated one."""
_MERGED_MODULE = """\
{
  config = lib.mkMerge [
    {
      provisionRvPackages = lib.mkIf pkgs.stdenv.hostPlatform.isWindows ''
        nucleus packages sync-rv "${repoRoot}"
      '';
    }
    {
      provisionRvPackages = ''
        nucleus packages sync-rv "${repoRoot}"
      '';
    }
  ];
}
"""

"""A POSIX home-manager module whose rv entry runs on every host."""
_UNGUARDED_MODULE = """\
{
  config = {
    provisionRvPackages = ''
      nucleus packages sync-rv "${repoRoot}"
    '';
  };
}
"""

"""A POSIX home-manager module whose rv entry is gated on the negated host test."""
_NEGATED_MODULE = """\
{
  config = {
    provisionRvPackages = lib.mkIf (!pkgs.stdenv.hostPlatform.isWindows) ''
      nucleus packages sync-rv "${repoRoot}"
    '';
  };
}
"""

"""A POSIX home-manager module whose only host test sits inside a comment."""
_COMMENTED_MODULE = """\
{
  config = {
    provisionRvPackages =
      # lib.mkIf pkgs.stdenv.hostPlatform.isWindows (
      ''
        nucleus packages sync-rv "${repoRoot}"
      '';
  };
}
"""

"""A POSIX home-manager module whose rv declaration is commented out entirely."""
_COMMENTED_OUT_DECLARATION_MODULE = """\
{
  config = {
    # provisionRvPackages = lib.mkIf pkgs.stdenv.hostPlatform.isWindows ''
    #   nucleus packages sync-rv "${repoRoot}"
    # '';
  };
}
"""


@pytest.fixture(autouse=True)
def _plain_output(monkeypatch: pytest.MonkeyPatch) -> None:
    """Turn colour off so each assertion reads the line itself."""
    monkeypatch.setenv("NO_COLOR", "1")


def _repo(root: Path, *, module: str = _POSIX_MODULE) -> Path:
    """Write the small activation-source tree a test points the step at."""
    pi = root / "src" / "users" / "default" / "pi"
    for directory in ("extensions", "npm"):
        (pi / directory).mkdir(parents=True)
    (pi / "settings.json").write_text("{}", encoding="utf-8")
    (pi / "npm" / "bunfig.toml").write_text("", encoding="utf-8")
    (pi / "web-search.json").write_text("{}", encoding="utf-8")
    linearmouse = pi.parent / "linearmouse"
    linearmouse.mkdir(parents=True)
    (linearmouse / "linearmouse.json").write_text("{}", encoding="utf-8")
    for payload in _PAYLOADS:
        path = root / payload
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{}", encoding="utf-8")
    _registry(root)
    (root / "src" / "nucleus_utils" / "agents.nix").write_text(module, encoding="utf-8")
    _rv_project(root)
    return root


def _rv_project(root: Path) -> None:
    """Write the rv manifest and a lockfile covering every package it declares."""
    project = root / "src" / "lockfiles"
    project.mkdir(parents=True, exist_ok=True)
    declared = ", ".join(f'"{package}"' for package in _RV_PACKAGES)
    (project / "rproject.toml").write_text(
        f'[project]\nname = "test"\ndependencies = [{declared}]\n', encoding="utf-8"
    )
    _write_lockfile(root, _RV_PACKAGES)


def _write_lockfile(root: Path, packages: tuple[str, ...]) -> None:
    """Write an rv lockfile with one package row per name in ``packages``."""
    rows = "".join(
        f'[[packages]]\nname = "{package}"\nversion = "1.0"\n' for package in packages
    )
    (root / "src" / "lockfiles" / "rv.lock").write_text(
        f"version = 2\n{rows}", encoding="utf-8"
    )


def _registry(root: Path) -> None:
    """Write the harness-model registry whose payload pins the step reads."""
    directory = root / "src" / "nucleus_utils" / "configs"
    directory.mkdir(parents=True, exist_ok=True)
    rows = [
        {"harness": Path(payload).parent.name, "payload": payload}
        for payload in _PAYLOADS
    ]
    document = {
        "$schema": "./harness-models.schema.json",
        "version": 1,
        "harnesses": rows,
    }
    (directory / "harness-models.json").write_text(
        json.dumps(document), encoding="utf-8"
    )


def _step(root: Path) -> StepContext:
    """Return the step's context against ``root``."""
    return make_context(root, repo_root=root, number=17)


def test_a_clean_tree_passes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A tree that holds every source the activation names passes."""
    root = _repo(tmp_path)
    assert activation_sources.run(_step(root), ()) == 0
    assert "every activation source resolves" in capsys.readouterr().out


def test_a_missing_pi_seed_source_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A seed source the checkout lacks fails the step and names the path."""
    root = _repo(tmp_path)
    (root / "src" / "users" / "default" / "pi" / "npm" / "bunfig.toml").unlink()
    assert activation_sources.run(_step(root), ()) == 1
    assert "src/users/default/pi/npm/bunfig.toml" in capsys.readouterr().err


def test_a_missing_harness_payload_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A payload the registry pins but the checkout lacks fails, naming the path."""
    root = _repo(tmp_path)
    (root / "src" / "users" / "default" / "codex" / "litellm-config.toml").unlink()
    assert activation_sources.run(_step(root), ()) == 1
    assert "src/users/default/codex/litellm-config.toml" in capsys.readouterr().err


def test_a_missing_linearmouse_config_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The overlay file the macOS step links must exist, so its absence fails."""
    root = _repo(tmp_path)
    (root / "src" / "users" / "default" / "linearmouse" / "linearmouse.json").unlink()
    assert activation_sources.run(_step(root), ()) == 1
    assert "src/users/default/linearmouse/linearmouse.json" in capsys.readouterr().err


def test_every_missing_source_is_reported_in_one_run(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """One run names each absent source, so one commit can fix the whole set."""
    root = _repo(tmp_path)
    (root / "src" / "users" / "default" / "pi" / "settings.json").unlink()
    (root / "src" / "users" / "default" / "pi" / "web-search.json").unlink()
    (root / "src" / "users" / "default" / "linearmouse" / "linearmouse.json").unlink()
    assert activation_sources.run(_step(root), ()) == 1
    reported = capsys.readouterr().err
    assert "src/users/default/pi/settings.json" in reported
    assert "src/users/default/pi/web-search.json" in reported
    assert "src/users/default/linearmouse/linearmouse.json" in reported
    assert "error count 3" in reported


def test_an_unguarded_rv_entry_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The rv sync running on POSIX is a failure the step names by entry."""
    root = _repo(tmp_path, module=_UNGUARDED_MODULE)
    assert activation_sources.run(_step(root), ()) == 1
    reported = capsys.readouterr().err
    assert "provisionRvPackages" in reported
    assert "provisionRvPackages = ''" in reported
    assert "pkgs.stdenv.hostPlatform.isWindows" in reported


def test_an_ungated_rv_declaration_after_a_gated_one_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A second, ungated declaration still runs the sync on POSIX, so it fails."""
    root = _repo(tmp_path, module=_MERGED_MODULE)
    assert activation_sources.run(_step(root), ()) == 1
    reported = capsys.readouterr().err
    assert "provisionRvPackages = ''" in reported
    assert "neither it nor the following" in reported


def test_a_negated_rv_guard_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A guard on the negated host test runs the sync on POSIX, so it fails."""
    root = _repo(tmp_path, module=_NEGATED_MODULE)
    assert activation_sources.run(_step(root), ()) == 1
    reported = capsys.readouterr().err
    assert "provisionRvPackages" in reported
    assert "provisionRvPackages = lib.mkIf (!pkgs.stdenv.hostPlatform.isWindows)" in (
        reported
    )
    assert "negates" in reported


def test_a_commented_out_rv_guard_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A host test only a comment mentions guards nothing, so it fails."""
    root = _repo(tmp_path, module=_COMMENTED_MODULE)
    assert activation_sources.run(_step(root), ()) == 1
    reported = capsys.readouterr().err
    assert "provisionRvPackages" in reported
    assert "provisionRvPackages =" in reported
    assert "lib.mkIf" in reported


def test_a_fully_commented_out_rv_declaration_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A declaration only a comment holds leaves the entry undeclared, so it fails."""
    root = _repo(tmp_path, module=_COMMENTED_OUT_DECLARATION_MODULE)
    assert activation_sources.run(_step(root), ()) == 1
    reported = capsys.readouterr().err
    assert "no provisionRvPackages declaration" in reported


def test_an_absent_rv_entry_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A module that drops the entry stops gating the sync, so it fails."""
    root = _repo(tmp_path, module="{ config = { }; }\n")
    assert activation_sources.run(_step(root), ()) == 1
    reported = capsys.readouterr().err
    assert "no provisionRvPackages declaration" in reported
    assert "pkgs.stdenv.hostPlatform.isWindows" in reported


def test_a_missing_rv_lockfile_is_reported(tmp_path: Path) -> None:
    """A checkout with no rv lockfile has nothing for a Windows host to sync."""
    problems = activation_sources._rv_lockfile_problems(tmp_path)
    assert problems == ("src/lockfiles/rv.lock: rv lockfile not found",)


def test_a_declared_rv_package_the_lockfile_drops_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A declared package the lockfile rows lack fails the step, naming it."""
    root = _repo(tmp_path)
    _write_lockfile(root, ("DBI",))
    assert activation_sources.run(_step(root), ()) == 1
    reported = capsys.readouterr().err
    assert "src/lockfiles/rv.lock" in reported
    assert "declared rv package 'jsonlite' is not covered" in reported


def test_a_checkout_without_the_rv_manifest_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A lockfile whose declaration is missing fails the step, naming the manifest."""
    root = _repo(tmp_path)
    (root / "src" / "lockfiles" / "rproject.toml").unlink()
    assert activation_sources.run(_step(root), ()) == 1
    reported = capsys.readouterr().err
    assert "src/lockfiles/rproject.toml: rv manifest not found" in reported


def test_a_malformed_rv_manifest_is_reported(tmp_path: Path) -> None:
    """A manifest that is not TOML fails, naming the manifest once."""
    root = _repo(tmp_path)
    (root / "src" / "lockfiles" / "rproject.toml").write_text(
        "[project", encoding="utf-8"
    )
    assert activation_sources._rv_lockfile_problems(root) == (
        "src/lockfiles/rproject.toml: rv manifest is not valid TOML",
    )


def test_a_malformed_rv_lockfile_is_reported(tmp_path: Path) -> None:
    """A lockfile that is not TOML fails, naming the lockfile once."""
    root = _repo(tmp_path)
    (root / "src" / "lockfiles" / "rv.lock").write_text("[[packages]", encoding="utf-8")
    assert activation_sources._rv_lockfile_problems(root) == (
        "src/lockfiles/rv.lock: rv lockfile is not valid TOML",
    )


def test_a_package_declared_twice_is_reported_once(tmp_path: Path) -> None:
    """A manifest repeating a package prints one uncovered line, not two."""
    root = _repo(tmp_path)
    (root / "src" / "lockfiles" / "rproject.toml").write_text(
        '[project]\nname = "test"\ndependencies = ["DBI", "jsonlite", "DBI"]\n',
        encoding="utf-8",
    )
    _write_lockfile(root, ("DBI",))
    assert activation_sources._rv_lockfile_problems(root) == (
        "src/lockfiles/rv.lock: declared rv package 'jsonlite' is not covered",
    )


def test_the_real_checkout_declares_the_expected_rv_entry(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The checkout's own module passes the step, so the entry is declared and gated."""
    context = make_context(tmp_path, repo_root=_REPO_ROOT, number=17)
    assert activation_sources.run(context, ()) == 0
    assert "every activation source resolves" in capsys.readouterr().out
