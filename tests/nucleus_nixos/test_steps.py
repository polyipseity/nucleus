"""One behavioural test per ported NixOS activation step."""

import subprocess
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from nucleus_nixos import _support, app_autostart, charge_limit, menu_bar

"""Public API of this test module (empty)."""
__all__ = ()

"""A test that reads a NixOS activation artifact, which only a POSIX host has.

WHY: the SYSTEM repo-root file holds a POSIX absolute path and the charge limit
writes ``/sys/class/power_supply`` attributes. Neither exists on Windows, where
the NixOS step runner is never injected.
"""
_nixos_artifact = pytest.mark.skipif(
    sys.platform == "win32",
    reason="/sys/class/power_supply and /nix/var/nix profiles are NixOS paths",
)

"""The ported shell entry points and the module that replaced each."""
_PORTED = {
    "src/hosts/NixOS/scripts/nixos-configure-app-autostart.sh": "app_autostart",
    "src/hosts/NixOS/scripts/nixos-configure-menu-bar.sh": "menu_bar",
    "src/platforms/NixOS/scripts/nixos-configure-charge-limit.sh": "charge_limit",
}

"""The repository root, from this file's location."""
_REPO_ROOT = Path(__file__).resolve().parents[2]


def interpreter(tmp_path: Path) -> str:
    """Create the executable the two registry steps take as ``argv[0]``."""
    path = tmp_path / "bash"
    path.write_text("", encoding="utf-8")
    path.chmod(0o755)
    return str(path)


@dataclass
class Recorded:
    """The argv sequences and environments a step passed to the runner."""

    calls: list[tuple[tuple[str, ...], Mapping[str, str] | None]] = field(
        default_factory=list
    )
    status: int = 0


def record(monkeypatch: pytest.MonkeyPatch, status: int = 0) -> Recorded:
    """Replace ``_support.run`` with a recorder and return its call log."""
    recorded = Recorded(status=status)

    def fake(
        argv: Sequence[str], env: Mapping[str, str] | None = None
    ) -> subprocess.CompletedProcess[str]:
        """Record one call and return the configured status."""
        recorded.calls.append((tuple(argv), env))
        return subprocess.CompletedProcess(list(argv), recorded.status, "", "")

    monkeypatch.setattr(_support, "run", fake)
    return recorded


def isolate(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Keep repo-root resolution off the real checkout and the real SYSTEM file."""
    monkeypatch.setenv("NUCLEUS_REPO_ROOT_SYSTEM_FILE", str(tmp_path / "absent"))
    monkeypatch.delenv("NUCLEUS_REPO_ROOT", raising=False)
    monkeypatch.setattr(_support, "_walk_up", lambda: None)
    monkeypatch.setattr(_support, "_git_root", lambda: None)


def checkout(tmp_path: Path) -> Path:
    """Create the minimum checkout the two registry steps resolve."""
    root = tmp_path / "nucleus"
    (root / "src/scripts").mkdir(parents=True)
    (root / "src/flake.nix").write_text("", encoding="utf-8")
    return root


def test_app_autostart_converges_from_python(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The step calls the python owner, not a shell CLI through an interpreter."""
    isolate(monkeypatch, tmp_path)
    root = checkout(tmp_path)
    monkeypatch.setenv("NUCLEUS_REPO_ROOT", str(root))
    seen: list[tuple[str, ...]] = []

    def fake_run(argv: Sequence[str], *, root: Path) -> int:
        """Record one convergence run and report success."""
        del root
        seen.append(tuple(argv))
        return 0

    monkeypatch.setattr(app_autostart.autostart, "run", fake_run)

    assert app_autostart.run(()) == 0
    assert seen == [("apply",)]


def test_app_autostart_fails_when_a_convergence_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A non-zero convergence fails the activation step."""
    isolate(monkeypatch, tmp_path)
    monkeypatch.setenv("NUCLEUS_REPO_ROOT", str(checkout(tmp_path)))
    monkeypatch.setattr(app_autostart.autostart, "run", lambda _argv, *, root: 1)

    with pytest.raises(_support.ActivationError):
        app_autostart.run(())


def test_menu_bar_fails_when_the_convergence_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A non-zero convergence fails the activation step."""
    isolate(monkeypatch, tmp_path)
    monkeypatch.setenv("NUCLEUS_REPO_ROOT", str(checkout(tmp_path)))
    monkeypatch.setattr(menu_bar.menu_bar, "run", lambda _argv, *, root: 1)

    with pytest.raises(_support.ActivationError):
        menu_bar.run(())


def test_charge_limit_requires_the_power_supply_root(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An empty argv is a usage error, never a fallback to the real sysfs class."""
    with pytest.raises(_support.ActivationError):
        charge_limit.run(())

    assert (
        "error: usage: nixos-configure-charge-limit <power_supply_root>"
        in capsys.readouterr().err
    )


def test_charge_limit_converges_ceiling_and_resume(tmp_path: Path) -> None:
    """Both thresholds are written and changed from their seeded value."""
    battery = tmp_path / "BAT0"
    battery.mkdir()
    for attribute in (
        "charge_control_end_threshold",
        "charge_control_start_threshold",
    ):
        (battery / attribute).write_text("100\n", encoding="utf-8")

    assert charge_limit.run((str(tmp_path),)) == 0

    assert (battery / "charge_control_end_threshold").read_text() == "80\n"
    assert (battery / "charge_control_start_threshold").read_text() == "75\n"


def test_charge_limit_converges_every_battery(tmp_path: Path) -> None:
    """Each battery converges, an absent resume attribute stays absent, and a
    non-battery supply is untouched."""
    first = tmp_path / "BAT0"
    first.mkdir()
    (first / "charge_control_end_threshold").write_text("100\n", encoding="utf-8")
    second = tmp_path / "BAT1"
    second.mkdir()
    for attribute in (
        "charge_control_end_threshold",
        "charge_control_start_threshold",
    ):
        (second / attribute).write_text("100\n", encoding="utf-8")
    supply = tmp_path / "AC"
    supply.mkdir()
    (supply / "online").write_text("1\n", encoding="utf-8")

    assert charge_limit.run((str(tmp_path),)) == 0

    assert (first / "charge_control_end_threshold").read_text() == "80\n"
    assert not (first / "charge_control_start_threshold").exists()
    assert (second / "charge_control_end_threshold").read_text() == "80\n"
    assert (second / "charge_control_start_threshold").read_text() == "75\n"
    assert (supply / "online").read_text() == "1\n"


def test_charge_limit_reports_unsupported_hardware(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A battery without the attribute is a notice that names the attribute."""
    battery = tmp_path / "BAT0"
    battery.mkdir()
    (battery / "capacity").write_text("100\n", encoding="utf-8")

    assert charge_limit.run((str(tmp_path),)) == 0

    output = capsys.readouterr().out
    assert "charge_control_end_threshold is missing" in output
    assert "BAT0" in output
    assert "no battery (BAT*)" not in output


def test_charge_limit_reports_an_absent_battery(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A root with no BAT* supply says so instead of blaming the attribute."""
    assert charge_limit.run((str(tmp_path),)) == 0

    output = capsys.readouterr().out
    assert "no battery (BAT*)" in output
    assert "charge_control_end_threshold" not in output


def test_charge_limit_fails_when_the_write_is_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A directory in place of the attribute fails any uid, as firmware does."""
    battery = tmp_path / "BAT0"
    (battery / "charge_control_end_threshold").mkdir(parents=True)

    with pytest.raises(_support.ActivationError):
        charge_limit.run((str(tmp_path),))

    assert "failed to write" in capsys.readouterr().err


@_nixos_artifact
def test_charge_limit_fails_when_the_value_cannot_be_read_back(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A write that lands nowhere reaches the read-back arm."""
    battery = tmp_path / "BAT0"
    battery.mkdir()
    (battery / "charge_control_end_threshold").symlink_to("/dev/null")

    with pytest.raises(_support.ActivationError):
        charge_limit.run((str(tmp_path),))

    assert "failed to read back" in capsys.readouterr().err


def test_charge_limit_fails_when_the_power_supply_root_is_missing(
    tmp_path: Path,
) -> None:
    """An absent sysfs class root fails the step."""
    with pytest.raises(_support.ActivationError):
        charge_limit.run((str(tmp_path / "absent"),))


def test_repo_root_prefers_the_configured_checkout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``NUCLEUS_REPO_ROOT`` wins and is resolved to its physical path."""
    isolate(monkeypatch, tmp_path)
    root = checkout(tmp_path)
    monkeypatch.setenv("NUCLEUS_REPO_ROOT", str(root))

    assert _support.repo_root() == root.resolve()


@_nixos_artifact
def test_repo_root_reads_the_system_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The SYSTEM repo-root file names the checkout when the env is unset."""
    isolate(monkeypatch, tmp_path)
    root = checkout(tmp_path)
    source = tmp_path / "repo-root"
    source.write_text(f"{root}\n", encoding="utf-8")
    monkeypatch.setenv("NUCLEUS_REPO_ROOT_SYSTEM_FILE", str(source))

    assert _support.repo_root() == root.resolve()


def test_repo_root_rejects_a_store_snapshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A store snapshot in the SYSTEM file is warned about and never returned."""
    isolate(monkeypatch, tmp_path)
    source = tmp_path / "repo-root"
    source.write_text("/nix/store/snapshot\n", encoding="utf-8")
    monkeypatch.setenv("NUCLEUS_REPO_ROOT_SYSTEM_FILE", str(source))

    assert _support.repo_root() is None

    captured = capsys.readouterr()
    assert "Nix store path" in captured.err
    assert "cannot determine nucleus repository root" in captured.err


@_nixos_artifact
def test_repo_root_falls_back_to_git(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The git arm resolves the checkout last."""
    monkeypatch.setenv("NUCLEUS_REPO_ROOT_SYSTEM_FILE", str(tmp_path / "absent"))
    monkeypatch.delenv("NUCLEUS_REPO_ROOT", raising=False)
    root = checkout(tmp_path)
    monkeypatch.setattr(_support, "_walk_up", lambda: None)
    monkeypatch.setattr(_support.shutil, "which", lambda _name: "/usr/bin/git")
    monkeypatch.setattr(
        _support,
        "run",
        lambda _argv, _env=None: subprocess.CompletedProcess(
            ["git"], 0, f"{root}\n", ""
        ),
    )

    assert _support.repo_root() == root.resolve()


def test_repo_root_walks_up_from_the_package() -> None:
    """The walk-up arm finds this checkout from ``src/nucleus_nixos``."""
    assert _support._walk_up() == _REPO_ROOT


def test_ported_scripts_replaced_by_modules() -> None:
    """Every ported shell entry point is gone and its module remains."""
    modules = _REPO_ROOT / "src/nucleus_nixos"
    for name, module in _PORTED.items():
        assert not (_REPO_ROOT / name).exists(), name
        assert (modules / f"{module}.py").is_file(), module
