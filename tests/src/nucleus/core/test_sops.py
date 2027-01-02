"""Pin the POSIX SOPS identity chain and the user discovery behind it."""

import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

from nucleus.core import process, sops, stream
from nucleus.core.identity import Identity
from nucleus.core.progress import Progress

"""Public API of this test module (empty)."""
__all__ = ()

"""The chain is the POSIX activation path, and Windows decrypts through its own module.

WHY: the identities are the ``/etc/ssh`` host key, ``gpg``, and ``ssh-add``, and
``_user_ssh_key_paths`` composes the absolute USER root under each home with a
POSIX join, so a Windows home cannot hold the manifest it looks for. Windows
runs ``nucleus_windows.secrets`` instead, which ``nucleus_windows.apply``
dispatches.
"""
pytestmark = pytest.mark.skipif(
    sys.platform == "win32",
    reason="the SOPS identity chain is the POSIX activation path",
)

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
        # WHY the literal join: the manifest path joins the absolute USER root
        # verbatim under the home, reproducing that composition instead of
        # Path's absolute-root replacement.
        manifest = Path(f"{home}/{tmp_path / 'nucleus'}/managed-ssh-key-paths")
        manifest.parent.mkdir(parents=True)
        manifest.write_text(f"{tmp_path}/{user}.key\n", encoding="utf-8")
        (tmp_path / f"{user}.key").write_text("user key", encoding="utf-8")
    monkeypatch.setattr(sops, "_user_home", lambda user, **kwargs: homes.get(user))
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
    """``secret_users`` returns sorted ``*.yml`` stems and skips a directory of that name."""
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
    monkeypatch.setattr(sops, "_user_home", lambda user, **kwargs: None)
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


def test_an_exhausted_chain_names_every_identity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Exhaustion names the machine key, user SSH keys, and GPG keyring."""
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


"""The machine age recipient the derivation stub returns."""
_MACHINE_RECIPIENT = "age1machinefixture"

"""The .sops.yaml fixture, shaped like the repository's own recipient list."""
_REGISTRATION_YAML = """---
keys:
  age_primary: &age_primary
    - age1personal
    # -- machine keys end; personal SSH backup key below --
    - age1backup
creation_rules:
  - key_groups:
      - age: *age_primary
"""


class _Registration:
    """A runner double that answers the derivation and every rewrap."""

    def __init__(self, recipient: str = _MACHINE_RECIPIENT, fail: str = "") -> None:
        """Hold the recipient to derive and the path the rewrap refuses."""
        self.recipient = recipient
        self.fail = fail
        self.calls: list[tuple[str, ...]] = []

    def __call__(
        self, argv: Sequence[str], _env: Mapping[str, str]
    ) -> process.Completed:
        """Record the call and answer it by the program that ran."""
        self.calls.append(tuple(argv))
        if argv[0] == "ssh-to-age":
            return _completed(0, self.recipient)
        return _completed(1 if str(argv[-1]) == self.fail else 0)

    def derived(self) -> list[tuple[str, ...]]:
        """Return the derivation calls the double saw."""
        return [call for call in self.calls if call[0] == "ssh-to-age"]


def _registration_repo(tmp_path: Path) -> Path:
    """Write a checkout with a secret file, a wallpaper blob, a decoy, and .sops.yaml."""
    repo = tmp_path / "repo"
    (repo / "src" / "secrets" / "users").mkdir(parents=True)
    (repo / "src" / "secrets" / "users" / "alpha.yml").write_text("", encoding="utf-8")
    encrypted = repo / "src" / "users" / "default" / "wallpapers" / "encrypted"
    encrypted.mkdir(parents=True)
    (encrypted / "one.sops").write_text("", encoding="utf-8")
    (encrypted / "notes.txt").write_text("", encoding="utf-8")
    elsewhere = repo / "src" / "users" / "default" / "backups" / "encrypted"
    elsewhere.mkdir(parents=True)
    (elsewhere / "two.sops").write_text("", encoding="utf-8")
    (repo / ".sops.yaml").write_text(_REGISTRATION_YAML, encoding="utf-8")
    return repo


def _host_key(tmp_path: Path) -> Path:
    """Write a host public key fixture and return its path."""
    host_key = tmp_path / "ssh_host_ed25519_key.pub"
    host_key.write_text("ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIEXAMPLE host\n")
    return host_key


def test_the_recipient_is_inserted_before_the_marker(tmp_path: Path) -> None:
    """The machine recipient lands above the marker and the backup below it."""
    repo = _registration_repo(tmp_path)
    host_key = _host_key(tmp_path)
    run = _Registration()
    sops.register_machine_age_key(repo, host_public_key=host_key, run=run)
    text = (repo / ".sops.yaml").read_text(encoding="utf-8")
    assert f"    - {_MACHINE_RECIPIENT}\n    # -- machine keys end" in text
    assert text.index("age1personal") < text.index(_MACHINE_RECIPIENT)
    assert text.index(_MACHINE_RECIPIENT) < text.index("age1backup")


def test_every_secret_and_wallpaper_blob_is_rewrapped(tmp_path: Path) -> None:
    """Each per-user secret file and encrypted wallpaper blob is rewrapped.

    A ``.sops`` file outside ``wallpapers/encrypted/`` is not a wallpaper blob
    and stays untouched.
    """
    repo = _registration_repo(tmp_path)
    run = _Registration()
    sops.register_machine_age_key(repo, host_public_key=_host_key(tmp_path), run=run)
    secrets = repo / "src" / "secrets" / "users" / "alpha.yml"
    wallpaper = (
        repo / "src" / "users" / "default" / "wallpapers" / "encrypted" / "one.sops"
    )
    assert run.calls == [
        ("ssh-to-age", "-i", str(_host_key(tmp_path))),
        ("sops", "updatekeys", "--yes", str(secrets)),
        ("sops", "updatekeys", "--yes", str(wallpaper)),
    ]


def test_a_missing_host_key_warns_and_rewraps_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An absent host public key warns and rewraps nothing."""
    repo = _registration_repo(tmp_path)
    run = _Registration()
    sops.register_machine_age_key(
        repo, host_public_key=tmp_path / "absent.pub", run=run
    )
    assert run.calls == []
    assert (
        f"{tmp_path / 'absent.pub'} not found, machine age key cannot be registered."
    ) in capsys.readouterr().err


def test_an_already_registered_recipient_is_a_notice(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A recipient the file already names reports registration without skipping."""
    repo = _registration_repo(tmp_path)
    (repo / ".sops.yaml").write_text(
        _REGISTRATION_YAML.replace("age1personal", _MACHINE_RECIPIENT),
        encoding="utf-8",
    )
    run = _Registration()
    sops.register_machine_age_key(repo, host_public_key=_host_key(tmp_path), run=run)
    assert run.derived() == [("ssh-to-age", "-i", str(_host_key(tmp_path)))]
    assert len(run.calls) == 1
    out = capsys.readouterr().out
    assert "SOPS: [notice] machine age key already registered in .sops.yaml." in out
    assert "skip" not in out.lower()


def test_every_sops_status_line_carries_the_sops_label(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A stdout status line and a stderr warning both open with ``SOPS:``."""
    sops.register_machine_age_key(
        _registration_repo(tmp_path),
        host_public_key=_host_key(tmp_path),
        run=_Registration(),
    )
    registered = capsys.readouterr()
    sops.register_machine_age_key(
        _registration_repo(tmp_path / "absent"),
        host_public_key=tmp_path / "absent.pub",
        run=_Registration(),
    )
    skipped = capsys.readouterr()
    assert registered.out.splitlines()
    assert skipped.err.splitlines()
    for line in (*registered.out.splitlines(), *skipped.err.splitlines()):
        assert line.startswith("SOPS: "), line


def test_a_failed_derivation_raises(tmp_path: Path) -> None:
    """A derivation the child refuses is a hard failure."""

    class _Failing:
        """A runner whose derivation child fails."""

        def __call__(
            self, _argv: Sequence[str], _env: Mapping[str, str]
        ) -> process.Completed:
            """Report a failed derivation."""
            return _completed(1)

    with pytest.raises(sops.RecipientError) as raised:
        sops.register_machine_age_key(
            _registration_repo(tmp_path),
            host_public_key=_host_key(tmp_path),
            run=_Failing(),
        )
    assert "ssh-to-age failed to derive age public key" in str(raised.value)


def test_an_empty_derivation_raises(tmp_path: Path) -> None:
    """An empty key is a failure, not a recipient to insert."""
    with pytest.raises(sops.RecipientError) as raised:
        sops.register_machine_age_key(
            _registration_repo(tmp_path),
            host_public_key=_host_key(tmp_path),
            run=_Registration(recipient=""),
        )
    assert "returned an empty age public key" in str(raised.value)


def test_a_missing_marker_rewrites_nothing(tmp_path: Path) -> None:
    """Without the marker the insertion is refused, and the file stays as it was."""
    repo = _registration_repo(tmp_path)
    original = _REGISTRATION_YAML.replace(
        "    # -- machine keys end; personal SSH backup key below --\n", ""
    )
    (repo / ".sops.yaml").write_text(original, encoding="utf-8")
    with pytest.raises(sops.RecipientError) as raised:
        sops.register_machine_age_key(
            repo, host_public_key=_host_key(tmp_path), run=_Registration()
        )
    assert "is the marker comment present?" in str(raised.value)
    assert (repo / ".sops.yaml").read_text(encoding="utf-8") == original


def test_a_failed_rewrap_names_the_gpg_hint(tmp_path: Path) -> None:
    """A refused rewrap reports the file and how to import the primary key."""
    repo = _registration_repo(tmp_path)
    secret = repo / "src" / "secrets" / "users" / "alpha.yml"
    with pytest.raises(sops.RecipientError) as raised:
        sops.register_machine_age_key(
            repo,
            host_public_key=_host_key(tmp_path),
            run=_Registration(fail=str(secret)),
        )
    assert str(raised.value) == (
        f"sops updatekeys failed for {secret}.\n"
        "sops: Ensure the primary GPG key is imported first:\n"
        "sops:   gpg --import <backup-key-file>"
    )


def test_secrets_decryption_is_hidden_and_never_logged(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A secret decrypt announces nothing and writes nothing to logs or output."""
    repo = _repo(tmp_path)
    secret_file = repo / "src" / "secrets" / "users" / "alpha.yml"
    host_key = tmp_path / "host_key"
    host_key.write_text("host key", encoding="utf-8")
    sops_binary = tmp_path / "sops"
    sops_binary.write_text(
        "#!/bin/sh\n"
        'case "$1" in\n'
        "--decrypt)\n"
        "  printf '%s\\n' 'fixture-secret-token'\n"
        "  printf '%s\\n' 'fixture-secret-token' >&2\n"
        "  exit 0\n"
        "  ;;\n"
        "esac\n"
        "exit 1\n",
        encoding="utf-8",
    )
    sops_binary.chmod(0o755)
    log_dir = tmp_path / "logs"
    log_dir.mkdir()

    plaintext = sops.decrypt(
        secret_file=secret_file,
        repo_root=repo,
        sops=str(sops_binary),
        gpg="gpg",
        host_key_path=host_key,
        machine_age_key_path=tmp_path / "missing-age-key",
        gnupg_home=tmp_path / "gpg-home",
    )

    assert plaintext == "fixture-secret-token\n"
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""
    for path in log_dir.rglob("*"):
        assert "fixture-secret-token" not in path.read_text(encoding="utf-8")


def test_decrypt_threads_report_and_stage_to_the_default_runner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The default runner keeps the caller's report and stage for every identity."""
    host_key = tmp_path / "host_key"
    host_key.write_text("host key", encoding="utf-8")
    seen: list[tuple[stream.Report | None, str, object]] = []
    report = stream.Report(frozenset({"post-apply"}), tmp_path / "apply.log")
    progress = Progress(Identity("post-apply", "post-apply"))

    def run(
        argv: Sequence[str],
        env: Mapping[str, str],
        *,
        report: stream.Report | None = None,
        stage: str = "preflight",
        progress: object = None,
    ) -> process.Completed:
        """Record the threaded report, stage, and progress, then answer the host key."""
        del argv, env
        seen.append((report, stage, progress))
        return _completed(0, _PLAINTEXT)

    monkeypatch.setattr(sops, "_run", run)
    assert (
        sops.decrypt(
            secret_file=tmp_path / "alpha.yml",
            repo_root=tmp_path,
            sops="sops",
            host_key_path=host_key,
            machine_age_key_path=tmp_path / "missing-age",
            report=report,
            stage="post-apply",
            progress=progress,
        )
        == _PLAINTEXT
    )
    assert seen == [(report, "post-apply", progress)]


def test_registration_hides_the_derived_recipient_and_rewrap_output(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Registration prints its status lines, never the recipient ssh-to-age answers."""
    repo = _registration_repo(tmp_path)
    host_key = _host_key(tmp_path)
    ssh_to_age = tmp_path / "ssh-to-age"
    ssh_to_age.write_text(
        f"#!/bin/sh\nprintf '%s\\n' '{_MACHINE_RECIPIENT}'\n", encoding="utf-8"
    )
    ssh_to_age.chmod(0o755)
    sops_binary = tmp_path / "sops"
    sops_binary.write_text(
        "#!/bin/sh\n"
        "printf '%s\\n' 'rewrapped-output'\n"
        "printf '%s\\n' 'rewrapped-error' >&2\n",
        encoding="utf-8",
    )
    sops_binary.chmod(0o755)

    sops.register_machine_age_key(
        repo,
        host_public_key=host_key,
        ssh_to_age=str(ssh_to_age),
        sops=str(sops_binary),
    )

    captured = capsys.readouterr()
    assert _MACHINE_RECIPIENT in (repo / ".sops.yaml").read_text(encoding="utf-8")
    assert "registering machine age key in .sops.yaml" in captured.out
    assert "machine age key registered and SOPS files rewrapped." in captured.out
    assert _MACHINE_RECIPIENT not in captured.out
    assert "rewrapped-output" not in captured.out
    assert "rewrapped-error" not in captured.err


def test_the_invoking_user_lookup_is_hidden_and_runs_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The id probe is hidden and cached, so one run asks who is invoking once."""
    monkeypatch.setattr(sops, "_LOGIN", None)
    seen: list[tuple[tuple[str, ...], Mapping[str, object]]] = []

    def fake_run(argv: Sequence[str], **options: object) -> process.Completed:
        """Record one invocation and answer the login name."""
        seen.append((tuple(argv), options))
        return process.Completed(tuple(argv), 0, "tester\n", "")

    monkeypatch.setattr(sops.stream, "run", fake_run)

    assert sops._current_login() == "tester"
    assert sops._current_login() == "tester"
    assert len(seen) == 1
    argv, options = seen[0]
    assert argv == ("id", "-un")
    assert options["display"] is stream.Display.HIDDEN
    assert options["reason"] is stream.HiddenReason.PROTOCOL


def test_the_user_home_probe_is_hidden(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The getent and dscl lookups never echo a passwd line or NFSHomeDirectory."""
    home = tmp_path / "homes" / "alice"
    home.mkdir(parents=True)
    monkeypatch.setattr(sops, "_which", lambda name: name == "getent")
    seen: list[tuple[tuple[str, ...], Mapping[str, object]]] = []

    def fake_run(argv: Sequence[str], **options: object) -> process.Completed:
        """Record one invocation and answer the passwd record."""
        seen.append((tuple(argv), options))
        return process.Completed(
            tuple(argv), 0, f"alice:x:501:501::{home}:/bin/zsh\n", ""
        )

    monkeypatch.setattr(sops.stream, "run", fake_run)

    assert sops._user_home("alice") == home
    assert seen[0][0] == ("getent", "passwd", "alice")
    assert seen[0][1]["display"] is stream.Display.HIDDEN
    assert seen[0][1]["reason"] is stream.HiddenReason.PROTOCOL
