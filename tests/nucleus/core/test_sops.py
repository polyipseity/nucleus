"""Pin the POSIX SOPS identity chain and the user discovery behind it."""

from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

from nucleus.core import process, sops

"""Public API of this test module (empty)."""
__all__ = ()

"""The plaintext a successful fake decryption returns; no real secret is involved."""
_PLAINTEXT = '{"fixture": "value"}'

"""The GPG probe record that says a secret key exists."""
_GPG_SECRET_RECORD = "sec:u:4096:1:DEADBEEF:0:0:::::"

"""The GPG probe record that says the keyring holds no secret key."""
_GPG_EMPTY_RECORD = ""

"""The age variable that points sops at an SSH private key."""
_SSH_ENV = "SOPS_AGE_SSH_PRIVATE_KEY_FILE"

"""The age variable that points sops at an age key file."""
_AGE_ENV = "SOPS_AGE_KEY_FILE"

"""The GnuPG variable that selects the keyring."""
_GNUPG_ENV = "GNUPGHOME"


def _completed(returncode: int, stdout: str = "") -> process.Completed:
    """Return one canned child result."""
    return process.Completed(argv=(), returncode=returncode, stdout=stdout, stderr="")


def _identity(env: Mapping[str, str]) -> str:
    """Return the identity an attempt's environment names."""
    return env.get(_SSH_ENV) or env.get(_AGE_ENV) or "gpg"


def _labels(run: _Chain) -> list[str]:
    """Return each attempt's identity, naming the GPG probe as the probe it is."""
    return [
        "gpg-probe" if argv[0] == "gpg" else _identity(env)
        for argv, env in run.attempts
    ]


class _Chain:
    """A runner double that records attempts and succeeds for one identity."""

    def __init__(self, succeeds: str, gpg_record: str = _GPG_SECRET_RECORD) -> None:
        """Hold the identity that decrypts and the GPG probe's answer."""
        self.succeeds = succeeds
        self.gpg_record = gpg_record
        self.attempts: list[tuple[tuple[str, ...], dict[str, str]]] = []

    def __call__(
        self, argv: Sequence[str], env: Mapping[str, str]
    ) -> process.Completed:
        """Record one attempt and answer it by identity."""
        self.attempts.append((tuple(argv), dict(env)))
        if argv[0] == "gpg":
            return _completed(0, self.gpg_record)
        ok = _identity(env) == self.succeeds
        return _completed(0 if ok else 1, _PLAINTEXT if ok else "")


def _repo(tmp_path: Path, users: Sequence[str] = ("alpha",)) -> Path:
    """Write one secret file per user and return the checkout root."""
    directory = tmp_path / "repo" / "src" / "secrets" / "users"
    directory.mkdir(parents=True)
    for user in users:
        (directory / f"{user}.yml").write_text("{}\n", encoding="utf-8")
    return tmp_path / "repo"


def _chain(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, users: Sequence[str] = ("alpha",)
) -> tuple[Path, Path, Path]:
    """Write a checkout, a host key, a machine age key, and one key per user."""
    repo = _repo(tmp_path, users)
    host_key = tmp_path / "host_key"
    host_key.write_text("host key", encoding="utf-8")
    age_key = tmp_path / "machine.txt"
    age_key.write_text("age key", encoding="utf-8")
    monkeypatch.setenv("NUCLEUS_USER_ROOT", str(tmp_path / "nucleus"))
    homes: dict[str, Path] = {}
    for user in users:
        home = tmp_path / "homes" / user
        home.mkdir(parents=True)
        homes[user] = home
        # WHY the literal join: the shell concatenated the absolute USER root
        # under the home, so the manifest path is that composition, not home/root.
        manifest = Path(f"{home}/{tmp_path / 'nucleus'}/managed-ssh-key-paths")
        manifest.parent.mkdir(parents=True)
        manifest.write_text(f"{tmp_path}/{user}.key\n", encoding="utf-8")
        (tmp_path / f"{user}.key").write_text("user key", encoding="utf-8")
    monkeypatch.setattr(sops, "_user_home", lambda user: homes.get(user))
    return repo, host_key, age_key


def _decrypt(
    repo: Path,
    host_key: Path,
    age_key: Path,
    run: sops.Runner,
    *,
    machine_age_key: Path | None = None,
) -> str:
    """Run the chain against the fixture with a fixed keyring path."""
    return sops.decrypt(
        secret_file=repo / "src" / "secrets" / "users" / "alpha.yml",
        repo_root=repo,
        sops="sops",
        gpg="gpg",
        host_key_path=host_key,
        machine_age_key_path=age_key if machine_age_key is None else machine_age_key,
        gnupg_home=Path("/keys"),
        run=run,
    )


def test_secret_users_are_sorted_and_ignore_directories(tmp_path: Path) -> None:
    """The shell sorted the ``*.yml`` stems and skipped a directory of that name."""
    repo = _repo(tmp_path, ("zeta", "alpha", "mu"))
    users = repo / "src" / "secrets" / "users"
    (users / "directory.yml").mkdir()
    (users / "notes.txt").write_text("x", encoding="utf-8")
    assert sops.secret_users(repo) == ("alpha", "mu", "zeta")


def test_the_host_key_decrypts_first(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The machine SSH host key is tried alone, and its stdout is returned."""
    repo, host_key, age_key = _chain(tmp_path, monkeypatch)
    age_key.unlink()
    run = _Chain(str(host_key))
    assert _decrypt(repo, host_key, age_key, run) == _PLAINTEXT
    assert len(run.attempts) == 1
    argv, env = run.attempts[0]
    assert argv == (
        "sops",
        "--decrypt",
        "--output-type",
        "json",
        str(repo / "src" / "secrets" / "users" / "alpha.yml"),
    )
    assert env[_SSH_ENV] == str(host_key)
    assert _AGE_ENV not in env


def test_a_failed_identity_falls_through_the_whole_chain(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The order is host key, machine age key, users in name order, then GPG."""
    repo, host_key, age_key = _chain(tmp_path, monkeypatch, ("zeta", "alpha"))
    run = _Chain("gpg")
    assert _decrypt(repo, host_key, age_key, run) == _PLAINTEXT
    assert _labels(run) == [
        str(host_key),
        str(age_key),
        str(tmp_path / "alpha.key"),
        str(tmp_path / "zeta.key"),
        "gpg-probe",
        "gpg",
    ]
    assert run.attempts[-1][1][_GNUPG_ENV] == "/keys"


@pytest.mark.parametrize("succeeds", ["host", "age", "alpha", "gpg"])
def test_each_identity_stops_the_chain(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, succeeds: str
) -> None:
    """Every identity stops at itself, and no later identity is attempted."""
    repo, host_key, age_key = _chain(tmp_path, monkeypatch)
    identity = {
        "host": str(host_key),
        "age": str(age_key),
        "alpha": str(tmp_path / "alpha.key"),
        "gpg": "gpg",
    }[succeeds]
    run = _Chain(identity)
    assert _decrypt(repo, host_key, age_key, run) == _PLAINTEXT
    assert _identity(run.attempts[-1][1]) == identity


def test_a_missing_user_key_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A manifest entry naming a vanished key is skipped without an attempt."""
    repo, host_key, age_key = _chain(tmp_path, monkeypatch)
    (tmp_path / "alpha.key").unlink()
    run = _Chain("gpg")
    _decrypt(repo, host_key, age_key, run)
    assert _labels(run) == [str(host_key), str(age_key), "gpg-probe", "gpg"]


def test_a_user_without_a_home_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A secret user whose home does not resolve contributes no key."""
    repo, host_key, age_key = _chain(tmp_path, monkeypatch, ("alpha", "beta"))
    monkeypatch.setattr(sops, "_user_home", lambda user: None)
    run = _Chain("gpg")
    _decrypt(repo, host_key, age_key, run)
    assert _labels(run) == [str(host_key), str(age_key), "gpg-probe", "gpg"]


def test_an_unreadable_host_key_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without a readable host key the chain starts at the machine age key."""
    repo, _host_key, age_key = _chain(tmp_path, monkeypatch)
    run = _Chain(str(age_key))
    assert _decrypt(repo, tmp_path / "absent", age_key, run) == _PLAINTEXT
    assert [_identity(env) for _argv, env in run.attempts] == [str(age_key)]


def test_the_machine_age_key_must_be_a_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A directory at the age key path is not a key."""
    repo, host_key, _age_key = _chain(tmp_path, monkeypatch)
    directory = tmp_path / "not-a-key"
    directory.mkdir()
    run = _Chain(str(host_key))
    assert _decrypt(repo, host_key, directory, run) == _PLAINTEXT
    assert [_identity(env) for _argv, env in run.attempts] == [str(host_key)]


def test_without_gpg_secret_keys_the_keyring_is_not_tried(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An empty keyring ends the chain without a sops GPG attempt."""
    repo, host_key, age_key = _chain(tmp_path, monkeypatch)
    run = _Chain("gpg", _GPG_EMPTY_RECORD)
    with pytest.raises(sops.SopsError):
        _decrypt(repo, host_key, age_key, run)
    assert _labels(run) == [
        str(host_key),
        str(age_key),
        str(tmp_path / "alpha.key"),
        "gpg-probe",
    ]
    assert all(argv[0] == "gpg" for argv, _env in run.attempts[-1:])


def test_an_exhausted_chain_raises_the_shell_message(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Exhaustion names every identity the shell named, in its wording."""
    repo, host_key, age_key = _chain(tmp_path, monkeypatch)
    run = _Chain("unreachable")
    secret_file = repo / "src" / "secrets" / "users" / "alpha.yml"
    with pytest.raises(sops.SopsError) as raised:
        _decrypt(repo, host_key, age_key, run)
    assert str(raised.value) == (
        f"unable to decrypt '{secret_file}' with machine key, user SSH keys, "
        "or GPG keyring"
    )


def test_a_runner_that_cannot_start_an_identity_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A missing or unexecutable tool fails its identity instead of escaping."""
    repo, host_key, age_key = _chain(tmp_path, monkeypatch)

    class _Missing:
        """A runner whose every child is absent from PATH."""

        def __call__(
            self, _argv: Sequence[str], _env: Mapping[str, str]
        ) -> process.Completed:
            """Fail the way a missing executable does."""
            raise FileNotFoundError("absent")

    with pytest.raises(sops.SopsError):
        _decrypt(repo, host_key, age_key, _Missing())
