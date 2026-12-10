"""Pin the routing, modes, and companion calls of secret materialization."""

import json
import stat
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

import pytest

from nucleus.core import process, sops
from nucleus_utils import secrets

"""Public API of this test module (empty)."""
__all__ = ()

"""The GPG material the fixture routes into the keyring."""
_GPG_KEY = "-----BEGIN PGP PRIVATE KEY BLOCK-----\nfixture"

"""The Git identity the fixture routes through its include file."""
_GIT_IDENTITY = "Test User <test@example.com>"

"""The payload every routing test uses; no real secret is involved."""
_PAYLOAD = json.dumps(
    {
        "git_identity": _GIT_IDENTITY,
        "gpg_ABCDEF0123456789": _GPG_KEY,
        "jellyfin_password": "ignored",
        "rclone_config_pass": "passphrase",
        "sops": {"age": ["ignored"]},
        "ssh_ssh_personal_poly": "PRIVATE",
        "ssh_ssh_personal_poly.pub": "PUBLIC",
        "vm_guest_poly": "ignored",
    }
)

"""The options every materialize test passes to :func:`secrets.run`."""
_ARGUMENTS = (
    "materialize",
    "--repo-root",
    "{root}",
    "--username",
    "poly",
    "--gpg",
    "gpg",
    "--git",
    "git",
    "--ssh-keygen",
    "ssh-keygen",
    "--ssh-add",
    "ssh-add",
    "--sops",
    "sops",
    "--host-key-path",
    "/etc/ssh/ssh_host_ed25519_key",
    "--machine-age-key-path",
    "/var/lib/nucleus/sops/age/machine.txt",
)


@dataclass(frozen=True, slots=True)
class _Call:
    """One decryption call, narrowed to the options the chain received."""

    secret_file: Path
    repo_root: Path
    sops: str
    gpg: str
    host_key_path: Path
    machine_age_key_path: Path
    gnupg_home: Path


class _Decrypter:
    """A decryptor double that records the call and returns the fixture payload."""

    def __init__(self, error: Exception | None = None) -> None:
        """Hold the failure, when the test wants one."""
        self.error = error
        self.calls: list[_Call] = []

    def __call__(
        self,
        *,
        secret_file: Path,
        repo_root: Path,
        sops: str,
        gpg: str,
        host_key_path: Path,
        machine_age_key_path: Path,
        gnupg_home: Path,
    ) -> str:
        """Record the call, then return the payload or raise the held failure."""
        self.calls.append(
            _Call(
                secret_file=secret_file,
                repo_root=repo_root,
                sops=sops,
                gpg=gpg,
                host_key_path=host_key_path,
                machine_age_key_path=machine_age_key_path,
                gnupg_home=gnupg_home,
            )
        )
        if self.error is not None:
            raise self.error
        return _PAYLOAD


class _Companions:
    """A child runner double that records argv and reads the temp each names."""

    def __init__(self, failure: str | None = None) -> None:
        """Hold the script name whose invocation fails."""
        self.failure = failure
        self.records: list[tuple[tuple[str, ...], str | None]] = []

    def __call__(
        self,
        argv: Sequence[str],
        *,
        env: Mapping[str, str] | None = None,
        cwd: Path | None = None,
        check: bool = True,
    ) -> process.Completed:
        """Record one invocation, its temp content, and its canned result."""
        _ = env, cwd, check
        name = Path(argv[0]).name
        temp: Path | None = None
        if name == "configure-git-identity.sh":
            temp = Path(argv[1])
        elif name == "import-gpg-key.sh":
            temp = Path(argv[3])
        content = temp.read_text(encoding="utf-8") if temp is not None else None
        self.records.append((tuple(argv), content))
        failed = name == self.failure
        return process.Completed(
            argv=tuple(argv),
            returncode=1 if failed else 0,
            stdout="",
            stderr="boom\n" if failed else "",
        )


def _setup(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    decrypter: _Decrypter | None = None,
    companions: _Companions | None = None,
) -> tuple[Path, Path, _Decrypter, _Companions]:
    """Write a checkout and a home, then point the verb at the doubles."""
    root = tmp_path / "repo"
    users = root / "src" / "secrets" / "users"
    users.mkdir(parents=True)
    (users / "poly.yml").write_text("{}\n", encoding="utf-8")
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("NUCLEUS_USER_ROOT", str(home / ".local" / "share" / "nucleus"))
    monkeypatch.setenv("GNUPGHOME", str(home / ".gnupg"))
    decryptor = _Decrypter() if decrypter is None else decrypter
    runner = _Companions() if companions is None else companions
    monkeypatch.setattr(secrets.sops, "decrypt", decryptor)
    monkeypatch.setattr(secrets.process, "run", runner)
    return root, home, decryptor, runner


def _run(root: Path) -> int:
    """Invoke the one verb with the fixture's binaries and paths."""
    return secrets.run(tuple(part.format(root=root) for part in _ARGUMENTS))


def test_materialize_routes_every_payload_and_restricts_every_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each prefix lands at its managed path with the shell's final mode."""
    root, home, decryptor, companions = _setup(tmp_path, monkeypatch)
    assert _run(root) == 0
    ssh = home / ".ssh"
    private = ssh / "ssh_personal_poly"
    public = ssh / "ssh_personal_poly.pub"
    assert private.read_text(encoding="utf-8") == "PRIVATE\n"
    assert public.read_text(encoding="utf-8") == "PUBLIC\n"
    assert stat.S_IMODE(private.stat().st_mode) == 0o600
    assert stat.S_IMODE(public.stat().st_mode) == 0o644
    config = home / ".local" / "share" / "nucleus"
    secrets_dir = config / "secrets"
    assert stat.S_IMODE(ssh.stat().st_mode) == 0o700
    assert stat.S_IMODE(config.stat().st_mode) == 0o700
    assert stat.S_IMODE(secrets_dir.stat().st_mode) == 0o700
    rclone = secrets_dir / "rclone-config-pass"
    assert rclone.read_text(encoding="utf-8") == "passphrase"
    assert stat.S_IMODE(rclone.stat().st_mode) == 0o400
    manifest = config / "managed-ssh-key-paths"
    assert manifest.read_text(encoding="utf-8") == f"{private}\n"
    assert stat.S_IMODE(manifest.stat().st_mode) == 0o600
    assert (
        decryptor.calls[0].secret_file
        == root / "src" / "secrets" / "users" / "poly.yml"
    )
    assert decryptor.calls[0].gnupg_home == home / ".gnupg"


def test_the_gpg_and_git_temps_hold_the_payload_and_are_removed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The companions read the payload, and the plaintext temp does not survive."""
    root, _home, _decryptor, companions = _setup(tmp_path, monkeypatch)
    assert _run(root) == 0
    import_argv, import_content = companions.records[0]
    assert import_content == _GPG_KEY
    assert "import-gpg-key.sh" in import_argv[0]
    assert import_argv[1].endswith(".gnupg")
    assert import_argv[2] == "gpg"
    git_argv, git_content = companions.records[1]
    assert git_content == _GIT_IDENTITY
    assert "configure-git-identity.sh" in git_argv[0]
    assert git_argv[2] == "git"
    adopt_argv, _content = companions.records[2]
    assert "adopt-ssh-key.sh" in adopt_argv[0]
    assert adopt_argv[1] == str(_home / ".ssh" / "ssh_personal_poly.pub")
    assert adopt_argv[2:] == ("ssh-keygen", "ssh-add")
    assert not Path(import_argv[3]).exists()
    assert not Path(git_argv[1]).exists()


def test_the_jit_only_prefixes_never_reach_a_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The sops, Jellyfin, and VM prefixes are read at runtime, not materialized."""
    root, home, _decryptor, _companions = _setup(tmp_path, monkeypatch)
    assert _run(root) == 0
    ssh = home / ".ssh"
    assert sorted(path.name for path in ssh.iterdir()) == [
        "ssh_personal_poly",
        "ssh_personal_poly.pub",
    ]


def test_a_missing_user_secret_file_exits_zero_without_a_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A user with no secret file is a successful no-op."""
    root, home, decryptor, _companions = _setup(tmp_path, monkeypatch)
    (root / "src" / "secrets" / "users" / "poly.yml").unlink()
    assert _run(root) == 0
    assert decryptor.calls == []
    assert not (home / ".ssh").exists()


def test_a_read_only_rclone_file_is_replaced(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A prior run's 0400 passphrase does not turn the rewrite into a failure."""
    root, home, _decryptor, _companions = _setup(tmp_path, monkeypatch)
    secrets_dir = home / ".local" / "share" / "nucleus" / "secrets"
    secrets_dir.mkdir(parents=True)
    stale = secrets_dir / "rclone-config-pass"
    stale.write_text("stale", encoding="utf-8")
    stale.chmod(0o400)
    assert _run(root) == 0
    assert stale.read_text(encoding="utf-8") == "passphrase"
    assert stat.S_IMODE(stale.stat().st_mode) == 0o400


def test_a_stale_symlink_at_an_ssh_target_is_replaced(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An older sops-nix symlink is replaced rather than written through."""
    root, home, _decryptor, _companions = _setup(tmp_path, monkeypatch)
    ssh = home / ".ssh"
    ssh.mkdir()
    target = home / "store-copy"
    target.write_text("store", encoding="utf-8")
    (ssh / "ssh_personal_poly").symlink_to(target)
    assert _run(root) == 0
    assert not (ssh / "ssh_personal_poly").is_symlink()
    assert (ssh / "ssh_personal_poly").read_text(encoding="utf-8") == "PRIVATE\n"
    assert target.read_text(encoding="utf-8") == "store"


def test_a_failed_companion_reports_forwards_and_leaves_no_temp(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A companion's failure stops the run, forwards its output, and cleans up."""
    root, _home, _decryptor, companions = _setup(
        tmp_path,
        monkeypatch,
        companions=_Companions(failure="configure-git-identity.sh"),
    )
    assert _run(root) == 1
    captured = capsys.readouterr()
    assert "configure-git-identity.sh exited with status 1" in captured.err
    assert "boom" in captured.err
    git_argv = next(
        argv for argv, _content in companions.records if "configure-git" in argv[0]
    )
    assert not Path(git_argv[1]).exists()


def test_a_decryption_failure_reports_and_exits_one(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An exhausted identity chain is reported and materialization stops."""
    root, home, _decryptor, companions = _setup(
        tmp_path,
        monkeypatch,
        decrypter=_Decrypter(error=sops.SopsError("unable to decrypt")),
    )
    assert _run(root) == 1
    assert "unable to decrypt" in capsys.readouterr().err
    assert companions.records == []
    assert not (home / ".ssh").exists()


def test_a_bad_verb_and_a_missing_option_are_reported(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A caller mistake prints the contract and exits one."""
    assert secrets.run(()) == 0
    assert "usage: nucleus utils secrets" in capsys.readouterr().out
    assert secrets.run(("bogus",)) == 1
    assert "unknown verb: bogus" in capsys.readouterr().err
    assert secrets.run(("materialize", "--repo-root")) == 1
    assert "unknown option: --repo-root" in capsys.readouterr().err
