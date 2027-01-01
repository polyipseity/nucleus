"""Tests for step 04: the secret check, the target table, and the dry run."""

from collections.abc import Sequence
from pathlib import Path

import pytest

from nucleus.core.process import Completed
from nucleus_test.checks import system_config_eval
from nucleus_test.registration import RunContext
from nucleus_test.runner import RunnerError

"""Public API of this test module (empty)."""
__all__ = ()

"""A host ``sops.nix`` whose secret is declared for the test's encrypted file."""
_SOPS_NIX = """\
{
  sops.secrets."alpha" = {
    sopsFile = ./alpha.sops.yaml;
  };
}
"""


def _context(root: Path) -> RunContext:
    """Return the run's context for ``root``."""
    return RunContext(
        number=4,
        label="test[04 System config eval and dry-run]",
        repo_root=root,
        wave=root,
        nix_config="",
        quiet=False,
        deadline=None,
        nix_files=(),
    )


def _completed(returncode: int = 0, stdout: str = "", stderr: str = "") -> Completed:
    """Return a finished child the way ``stream.run`` reports one."""
    return Completed(argv=(), returncode=returncode, stdout=stdout, stderr=stderr)


@pytest.fixture(autouse=True)
def _no_override(monkeypatch: pytest.MonkeyPatch) -> None:
    """Point the check at each test's own tree, not at the caller's host file."""
    monkeypatch.delenv("NUCLEUS_SOPS_NIX_FILE", raising=False)


def _host_tree(root: Path, declared: str) -> Path:
    """Write a host ``sops.nix`` naming ``declared`` and return the host directory."""
    host = root / "src" / "nucleus_macos" / "host"
    host.mkdir(parents=True, exist_ok=True)
    (host / "sops.nix").write_text(
        _SOPS_NIX.replace("alpha.sops.yaml", declared), "utf-8"
    )
    return host


def test_a_missing_encrypted_file_is_reported(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A declared secret whose file is absent fails the step before the eval."""
    _host_tree(tmp_path, "absent.sops.yaml")

    assert not system_config_eval._sops_secrets_available(_context(tmp_path), "MacBook")
    assert "alpha (sopsFile ./absent.sops.yaml missing)" in capsys.readouterr().out


def test_a_present_secret_passes_the_check(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The encrypted file is decrypted and must hold the declared name."""
    _host_tree(tmp_path, "alpha.sops.yaml")
    (tmp_path / "src/nucleus_macos/host/alpha.sops.yaml").write_text("ENC\n", "utf-8")
    seen: list[tuple[str, ...]] = []

    def fake_call(argv: Sequence[str], **_options: object) -> Completed:
        """Answer the decrypt with a file holding the declared secret."""
        seen.append(tuple(argv))
        return _completed(stdout="alpha: value\nalpha-other: value\n")

    monkeypatch.setattr(system_config_eval.stream, "run", fake_call)

    assert system_config_eval._sops_secrets_available(_context(tmp_path), "MacBook")
    assert seen == [
        ("sops", "--decrypt", str(tmp_path / "src/nucleus_macos/host/alpha.sops.yaml"))
    ]


def test_a_secret_absent_from_the_file_is_reported(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A name the encrypted file does not hold is a repository inconsistency."""
    _host_tree(tmp_path, "alpha.sops.yaml")
    (tmp_path / "src/nucleus_macos/host/alpha.sops.yaml").write_text("ENC\n", "utf-8")
    monkeypatch.setattr(
        system_config_eval.stream,
        "run",
        lambda *_args, **_options: _completed(stdout="beta: value\n"),
    )

    assert not system_config_eval._sops_secrets_available(_context(tmp_path), "MacBook")
    assert "alpha (not present in ./alpha.sops.yaml)" in capsys.readouterr().out


def test_a_host_without_sops_files_needs_no_material(tmp_path: Path) -> None:
    """Nothing declared means nothing to verify, so the check passes."""
    assert system_config_eval._sops_secrets_available(_context(tmp_path), "MacBook")


def test_macos_evaluates_the_darwin_system(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The MacBook target is its darwin system derivation."""
    monkeypatch.setattr(
        system_config_eval.stream,
        "run",
        lambda *_args, **_options: pytest.fail("no registry read on macOS"),
    )

    assert system_config_eval._targets(_context(tmp_path), "MacBook") == (
        ("darwinConfigurations.MacBook.system", "MacBook darwin system"),
    )


def _users_tree(root: Path, primaries: tuple[str, ...]) -> None:
    """Write a users tree whose named users are the primary ones."""
    users_root = root / "src" / "users"
    (users_root / "default").mkdir(parents=True, exist_ok=True)
    for name in ("admin", "backup"):
        directory = users_root / name
        directory.mkdir(exist_ok=True)
        (directory / "profile.json").write_text(
            f'{{"isPrimary": {str(name in primaries).lower()}}}', "utf-8"
        )


def test_nixos_evaluates_the_toplevel_and_the_home_activation_package(
    tmp_path: Path,
) -> None:
    """Both NixOS graphs are checked, named by the registry's primary user."""
    _users_tree(tmp_path, ("admin",))

    assert system_config_eval._targets(_context(tmp_path), "NixOS") == (
        (
            "nixosConfigurations.NixOS.config.system.build.toplevel",
            "NixOS toplevel (includes embedded HM)",
        ),
        (
            "homeConfigurations.admin.activationPackage",
            "NixOS home admin activationPackage",
        ),
    )


def test_an_unresolvable_primary_user_is_an_error(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A registry without a primary user cannot name the Home Manager target."""
    _users_tree(tmp_path, ())

    assert system_config_eval._targets(_context(tmp_path), "NixOS") is None
    assert (
        "could not resolve primary NixOS Home Manager user" in capsys.readouterr().err
    )


def test_an_unsupported_host_is_an_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A third host name has no target table, and says so."""
    assert system_config_eval._targets(_context(tmp_path), "Windows") is None
    assert "unsupported host 'Windows'" in capsys.readouterr().err


def test_the_eval_and_dry_run_ask_for_the_derivation_then_the_graph(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Each target is evaluated, then dry-run, and both are named in the output."""
    seen: list[tuple[str, ...]] = []

    def fake_call(argv: Sequence[str], **_options: object) -> Completed:
        """Answer the eval with a derivation and the dry run with a plan."""
        seen.append(tuple(argv))
        if argv[:2] == ("nix", "eval"):
            return _completed(stdout="/nix/store/x.drv")
        return _completed(stdout="these 3 paths would be built")

    monkeypatch.setattr(system_config_eval.stream, "run", fake_call)

    assert system_config_eval._eval_and_dry_run(
        _context(tmp_path),
        "darwinConfigurations.MacBook.system",
        "MacBook darwin system",
    )
    assert seen == [
        (
            "nix",
            "eval",
            "--raw",
            "./src#darwinConfigurations.MacBook.system.drvPath",
        ),
        ("nix", "build", "--dry-run", "./src#darwinConfigurations.MacBook.system"),
    ]


def test_an_empty_derivation_fails_the_target(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An eval that succeeds with no drvPath is a failure, not an empty success."""
    monkeypatch.setattr(
        system_config_eval.stream,
        "run",
        lambda *_args, **_options: _completed(stdout=""),
    )

    assert not system_config_eval._eval_and_dry_run(_context(tmp_path), "attr", "label")
    assert "returned an empty drvPath" in capsys.readouterr().err


def test_run_reaches_the_evaluation_through_the_secret_check(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A host whose secrets verify evaluates its single target and passes."""
    monkeypatch.setattr(system_config_eval, "_host_name", lambda: "MacBook")
    monkeypatch.setattr(
        system_config_eval, "_sops_secrets_available", lambda _context, _host: True
    )
    monkeypatch.setattr(
        system_config_eval,
        "_eval_and_dry_run",
        lambda _context, _attribute, _label: True,
    )

    assert system_config_eval.run(_context(tmp_path), ()) == 0


def test_run_fails_when_the_secret_material_is_unavailable(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Unavailable material stops the step before any evaluation starts."""
    monkeypatch.setattr(system_config_eval, "_host_name", lambda: "MacBook")
    monkeypatch.setattr(
        system_config_eval, "_sops_secrets_available", lambda _context, _host: False
    )
    monkeypatch.setattr(
        system_config_eval,
        "_eval_and_dry_run",
        lambda *_args: pytest.fail("evaluated without secrets"),
    )

    assert system_config_eval.run(_context(tmp_path), ()) == 1
    assert "sops secret material unavailable for host MacBook" in (
        capsys.readouterr().err
    )


def test_the_ci_provisioning_does_nothing_without_ci(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A normal run never generates a throwaway key."""
    monkeypatch.delenv("CI", raising=False)

    assert system_config_eval.provision_ci_sops(tmp_path) == 0


def test_the_ci_provisioning_keeps_an_existing_key(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """CI with a key already in place writes nothing."""
    key = tmp_path / "machine.txt"
    key.write_text("AGE-SECRET-KEY-1\n", encoding="utf-8")
    monkeypatch.setenv("CI", "true")
    monkeypatch.setenv("NUCLEUS_MACHINE_AGE_KEY_FILE", str(key))
    if system_config_eval.machine_key_path() != key:
        pytest.skip("the machine key override is ignored on this host")

    assert system_config_eval.provision_ci_sops(tmp_path) == 0
    assert key.read_text(encoding="utf-8") == "AGE-SECRET-KEY-1\n"


def test_a_missing_key_generator_is_a_named_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A host without ``age-keygen`` reads a sentence, not a spawn traceback."""
    monkeypatch.setenv("CI", "true")
    monkeypatch.setattr(
        system_config_eval, "machine_key_path", lambda: tmp_path / "machine.txt"
    )
    monkeypatch.setattr(system_config_eval.shutil, "which", lambda _name: None)

    def spawn_fails(*_args: object, **_options: object) -> Completed:
        """Fail the way spawning a program the host does not have fails."""
        raise FileNotFoundError(2, "The system cannot find the file specified")

    monkeypatch.setattr(system_config_eval.stream, "run", spawn_fails)

    with pytest.raises(
        RunnerError, match="age-keygen is required but was not found in PATH"
    ):
        system_config_eval.provision_ci_sops(tmp_path)


def test_the_primary_user_comes_from_the_assembled_registry(tmp_path: Path) -> None:
    """The single ``isPrimary`` user is the one the NixOS target names."""
    users_root = tmp_path / "src" / "users"
    (users_root / "default").mkdir(parents=True)
    for name, primary in (("alice", True), ("bob", False)):
        directory = users_root / name
        directory.mkdir()
        (directory / "profile.json").write_text(
            f'{{"isPrimary": {str(primary).lower()}}}', "utf-8"
        )

    assert system_config_eval._primary_user(_context(tmp_path)) == "alice"


def test_an_assembly_that_cannot_be_read_reports_and_names_no_user(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A checkout with no users tree is a reported step error, not a crash."""
    assert system_config_eval._primary_user(_context(tmp_path)) is None
    assert "cannot read the NixOS user registry" in capsys.readouterr().err
