"""Pin the routing, modes, and companion calls of secret materialization."""

import json
import stat
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import pytest

from nucleus.core import process, sops, stream
from nucleus_utils import secrets
from tests.src.nucleus_utils.support import invoke_utils

"""Public API of this test module (empty)."""
__all__ = ()

"""The materialization verb is the POSIX activation path.

WHY: it writes owner-only POSIX modes, and ``os.chmod`` on Windows only toggles
the read-only attribute and ignores every other bit, so the mode assertions
cannot hold there. Windows materializes secrets through
``nucleus_windows.secrets`` instead.
"""
pytestmark = pytest.mark.skipif(
    sys.platform == "win32",
    reason="the secrets verb runs from POSIX activation",
)

"""The GPG material the fixture routes into the keyring."""
_GPG_KEY = "-----BEGIN PGP " + "PRIVATE KEY BLOCK-----\nfixture"

"""The Git identity payload the fixture routes through its include file."""
_GIT_IDENTITY = "name=Test User\nemail=test@example.com\nsigningKey=ABCDEF0123456789"

"""The GPG fingerprint the runner double reports for the fixture blob."""
_GPG_FINGERPRINT = "ABCDEF0123456789ABCDEF0123456789ABCDEF01"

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

    def __init__(self, error: Exception | None = None, payload: str = _PAYLOAD) -> None:
        """Hold the failure, when the test wants one, and the payload to return."""
        self.error = error
        self.payload = payload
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
        return self.payload


class _Runner:
    """A child double answering the GPG and git calls the companions make."""

    def __init__(self, failing: tuple[str, ...] | None = None) -> None:
        """Hold the argv prefix whose invocation fails."""
        self.failing = failing
        self.calls: list[tuple[tuple[str, ...], str | None]] = []
        self.records: list[tuple[tuple[str, ...], str | None, dict[str, object]]] = []

    def __call__(
        self,
        argv: Sequence[str],
        *,
        input: str | None = None,
        **options: object,
    ) -> process.Completed:
        """Record one invocation and answer it as the real tool would."""
        command = tuple(argv)
        self.calls.append((command, input))
        self.records.append((command, input, dict(options)))
        failed = (
            self.failing is not None and command[: len(self.failing)] == self.failing
        )
        stdout = ""
        if "--dry-run" in command:
            stdout = f"fpr{':' * 9}{_GPG_FINGERPRINT}:"
        elif command[:2] == ("ssh-keygen", "-lf"):
            stdout = "256 SHA256:fixture-key comment\n"
        return process.Completed(
            argv=command,
            returncode=1 if failed else 0,
            stdout=stdout,
            stderr="boom\n" if failed else "",
        )

    def called(self, *prefix: str) -> list[tuple[str, ...]]:
        """Return every recorded argv that starts with ``prefix``."""
        return [
            command
            for command, _input in self.calls
            if command[: len(prefix)] == prefix
        ]


def _setup(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    decrypter: _Decrypter | None = None,
    runner: _Runner | None = None,
) -> tuple[Path, Path, _Decrypter, _Runner]:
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
    child = _Runner() if runner is None else runner
    monkeypatch.setattr(secrets.sops, "decrypt", decryptor)
    monkeypatch.setattr(secrets.stream, "run", child)
    return root, home, decryptor, child


def _run(root: Path) -> int:
    """Invoke the one verb with the fixture's binaries and paths."""
    return invoke_utils(secrets, tuple(part.format(root=root) for part in _ARGUMENTS))


def test_materialize_routes_every_payload_and_restricts_every_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each prefix lands at its managed path with its required permissions."""
    root, home, decryptor, _companions = _setup(tmp_path, monkeypatch)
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


def test_the_gpg_import_reads_the_payload_and_the_temp_does_not_survive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The keyring import receives the routed blob, and its temp is removed."""
    root, home, _decryptor, runner = _setup(tmp_path, monkeypatch)
    assert _run(root) == 0
    imports = runner.called("gpg", "--import")
    assert len(imports) == 1
    blob = Path(imports[0][2])
    assert not blob.exists()
    probe = runner.called("gpg", "--batch", "--import-options")
    assert len(probe) == 1
    assert probe[0][-1] == imports[0][2]
    config = home / ".local" / "share" / "nucleus"
    manifest = config / "managed-gpg-keys"
    assert manifest.read_text(encoding="utf-8") == f"{_GPG_FINGERPRINT}\n"
    assert stat.S_IMODE(manifest.stat().st_mode) == 0o600
    assert stat.S_IMODE((home / ".gnupg").stat().st_mode) == 0o700


def test_the_git_identity_lands_in_its_include_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each decrypted field reaches git by name at owner-read-only."""
    root, home, _decryptor, runner = _setup(tmp_path, monkeypatch)
    assert _run(root) == 0
    identity = home / ".config" / "git" / "identity"
    assert stat.S_IMODE(identity.stat().st_mode) == 0o600
    calls = runner.called("git", "config")
    assert [call[4] for call in calls] == ["user.name", "user.email", "user.signingkey"]
    assert [call[5] for call in calls] == [
        "Test User",
        "test@example.com",
        "ABCDEF0123456789",
    ]


def test_git_identity_announcement_redacts_decrypted_values(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The live announcement redacts values while raw git argv still carries them."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    git = tmp_path / "git"
    git.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    git.chmod(0o755)
    real_run = secrets.stream.run
    calls: list[tuple[tuple[str, ...], tuple[str, ...] | None, stream.Display]] = []

    def run(
        argv: Sequence[str],
        *,
        display: stream.Display,
        label: str,
        shown_argv: Sequence[str] | None = None,
        check: bool = False,
    ) -> process.Completed:
        """Record the raw and shown argv, then run the real live child."""
        calls.append(
            (
                tuple(argv),
                None if shown_argv is None else tuple(shown_argv),
                display,
            )
        )
        return real_run(
            argv,
            display=display,
            label=label,
            shown_argv=shown_argv,
            check=check,
        )

    monkeypatch.setattr(secrets.stream, "run", run)
    secrets._configure_git_identity(_GIT_IDENTITY, str(git))

    identity = home / ".config" / "git" / "identity"
    expected_pairs = (
        ("user.name", "Test User"),
        ("user.email", "test@example.com"),
        ("user.signingkey", "ABCDEF0123456789"),
    )
    assert [raw for raw, _shown, _display in calls] == [
        (str(git), "config", "--file", str(identity), option, value)
        for option, value in expected_pairs
    ]
    assert [shown for _raw, shown, _display in calls] == [
        (str(git), "config", "--file", str(identity), option, "<redacted>")
        for option, _value in expected_pairs
    ]
    assert all(display is stream.Display.LIVE for _raw, _shown, display in calls)
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "secrets: running " in captured.err
    assert "<redacted>" in captured.err
    for _option, value in expected_pairs:
        assert value not in captured.err
        assert value not in captured.out


def test_the_ssh_fingerprint_is_adopted_and_flushes_the_agent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first provision records the fingerprint and evicts a pre-placed key."""
    root, home, _decryptor, runner = _setup(tmp_path, monkeypatch)
    assert _run(root) == 0
    manifest = home / ".local" / "share" / "nucleus" / "managed-ssh-keys"
    assert manifest.read_text(encoding="utf-8") == "SHA256:fixture-key\n"
    assert stat.S_IMODE(manifest.stat().st_mode) == 0o600
    assert runner.called("ssh-add", "-D") == [("ssh-add", "-D")]


def test_the_jit_only_prefixes_never_reach_a_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The sops, Jellyfin, and VM prefixes are read at runtime, not materialized."""
    root, home, _decryptor, _runner = _setup(tmp_path, monkeypatch)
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
    root, home, decryptor, _runner = _setup(tmp_path, monkeypatch)
    (root / "src" / "secrets" / "users" / "poly.yml").unlink()
    assert _run(root) == 0
    assert decryptor.calls == []
    assert not (home / ".ssh").exists()


def test_a_read_only_rclone_file_is_replaced(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A prior run's 0400 passphrase does not turn the rewrite into a failure."""
    root, home, _decryptor, _runner = _setup(tmp_path, monkeypatch)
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
    root, home, _decryptor, _runner = _setup(tmp_path, monkeypatch)
    ssh = home / ".ssh"
    ssh.mkdir()
    target = home / "store-copy"
    target.write_text("store", encoding="utf-8")
    (ssh / "ssh_personal_poly").symlink_to(target)
    assert _run(root) == 0
    assert not (ssh / "ssh_personal_poly").is_symlink()
    assert (ssh / "ssh_personal_poly").read_text(encoding="utf-8") == "PRIVATE\n"
    assert target.read_text(encoding="utf-8") == "store"


def test_a_failed_git_write_ends_the_run(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A refused git config stops the run and names the include file."""
    root, home, _decryptor, _runner = _setup(
        tmp_path, monkeypatch, runner=_Runner(failing=("git", "config"))
    )
    assert _run(root) == 1
    assert "git config failed" in capsys.readouterr().err
    identity = home / ".config" / "git" / "identity"
    assert stat.S_IMODE(identity.stat().st_mode) == 0o600


def test_a_failed_gpg_import_ends_the_run_and_leaves_no_temp(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A refused import stops the run and the private blob temp is removed."""
    root, _home, _decryptor, runner = _setup(
        tmp_path, monkeypatch, runner=_Runner(failing=("gpg", "--import"))
    )
    assert _run(root) == 1
    assert "gpg import failed" in capsys.readouterr().err
    blobs = [command[2] for command in runner.called("gpg", "--import")]
    assert len(blobs) == 1
    assert not Path(blobs[0]).exists()


def test_a_payload_missing_a_identity_field_ends_the_run(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A truncated identity payload is a hard failure, not an empty setting."""
    partial = json.dumps({"git_identity": "name=Test User\nemail=test@example.com"})
    root, _home, _decryptor, _runner = _setup(
        tmp_path, monkeypatch, decrypter=_Decrypter(payload=partial)
    )
    assert _run(root) == 1
    assert "must include name/email/signingKey" in capsys.readouterr().err


def test_a_decryption_failure_reports_and_exits_one(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An exhausted identity chain is reported and materialization stops."""
    root, home, _decryptor, runner = _setup(
        tmp_path,
        monkeypatch,
        decrypter=_Decrypter(error=sops.SopsError("unable to decrypt")),
    )
    assert _run(root) == 1
    assert "unable to decrypt" in capsys.readouterr().err
    assert runner.calls == []
    assert not (home / ".ssh").exists()


def test_a_bad_verb_and_a_missing_option_are_reported(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A caller mistake prints the contract and exits one."""
    assert invoke_utils(secrets, ()) == 0
    assert "usage: nucleus utils secrets" in capsys.readouterr().out
    assert invoke_utils(secrets, ("bogus",)) == 2
    assert "unknown command 'bogus'" in capsys.readouterr().err
    assert invoke_utils(secrets, ("materialize", "--repo-root")) == 2
    assert "--repo-root needs a value" in capsys.readouterr().err


def _age_key_runner(seen: list[tuple[str, ...]]) -> object:
    """Return a runner double that derives a synthetic age key."""

    def run(argv: Sequence[str], **options: object) -> process.Completed:
        """Record the invocation and answer it."""
        del options
        command = tuple(argv)
        seen.append(command)
        stdout = "AGE-SECRET-KEY-1FIXTURE\n" if command[0] == "ssh-to-age" else ""
        return process.Completed(argv=command, returncode=0, stdout=stdout, stderr="")

    return run


def _derive(destination: Path, owner: str) -> int:
    """Run the derive verb for one destination and owner spec."""
    return invoke_utils(
        secrets,
        (
            "derive-host-age-key",
            "--ssh-to-age",
            "ssh-to-age",
            "--owner",
            owner,
            "--destination",
            str(destination),
        ),
    )


def test_derive_writes_the_identity_at_the_private_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A user-owned identity lands at 0600 and is never printed."""
    host_key = tmp_path / "ssh_host_ed25519_key"
    host_key.write_text("host", encoding="utf-8")
    monkeypatch.setattr(secrets, "_HOST_KEY", host_key)
    seen: list[tuple[str, ...]] = []
    monkeypatch.setattr(secrets.stream, "run", _age_key_runner(seen))
    destination = tmp_path / "sops" / "age" / "machine.txt"
    assert _derive(destination, "user:tester") == 0
    assert destination.read_text(encoding="utf-8") == "AGE-SECRET-KEY-1FIXTURE\n"
    assert stat.S_IMODE(destination.stat().st_mode) == 0o600
    assert seen[-1] == ("chown", "tester", str(destination))
    captured = capsys.readouterr()
    assert "AGE-SECRET-KEY-1FIXTURE" not in captured.out + captured.err


def test_derive_gives_a_group_shared_identity_the_group_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A group-owned identity lands at 0640 owned by root and that group."""
    host_key = tmp_path / "ssh_host_ed25519_key"
    host_key.write_text("host", encoding="utf-8")
    monkeypatch.setattr(secrets, "_HOST_KEY", host_key)
    seen: list[tuple[str, ...]] = []
    monkeypatch.setattr(secrets.stream, "run", _age_key_runner(seen))
    destination = tmp_path / "machine.txt"
    assert _derive(destination, "group:nucleus-sops") == 0
    assert stat.S_IMODE(destination.stat().st_mode) == 0o640
    assert seen[-1] == ("chown", "root:nucleus-sops", str(destination))


def test_derive_without_a_host_key_warns_and_writes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A host with no SSH host key cannot be an age device recipient yet."""
    monkeypatch.setattr(secrets, "_HOST_KEY", tmp_path / "absent")
    seen: list[tuple[str, ...]] = []
    monkeypatch.setattr(secrets.stream, "run", _age_key_runner(seen))
    destination = tmp_path / "machine.txt"
    assert _derive(destination, "user:tester") == 0
    assert not destination.exists()
    assert seen == []
    assert "skipping age key derivation" in capsys.readouterr().err


def test_derive_rejects_a_bad_owner_spec_before_writing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An unusable owner spec is a hard failure, not a file at the umask."""
    host_key = tmp_path / "ssh_host_ed25519_key"
    host_key.write_text("host", encoding="utf-8")
    monkeypatch.setattr(secrets, "_HOST_KEY", host_key)
    seen: list[tuple[str, ...]] = []
    monkeypatch.setattr(secrets.stream, "run", _age_key_runner(seen))
    destination = tmp_path / "machine.txt"
    assert _derive(destination, "world:everyone") == 1
    assert not destination.exists()
    assert seen == []
    assert "invalid owner spec" in capsys.readouterr().err


def test_wait_for_sops_reports_the_files_it_found(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A materialized set is a success with the count and the wait."""
    first = tmp_path / "one.env"
    second = tmp_path / "two.env"
    first.write_text("", encoding="utf-8")
    second.write_text("", encoding="utf-8")
    assert invoke_utils(secrets, ("wait-for-sops", str(first), str(second))) == 0
    assert "materialized 2 secret file(s) after 0 s" in capsys.readouterr().out


def test_wait_for_sops_times_out_on_a_missing_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A path that never appears is an error naming every missing path."""
    monkeypatch.setenv("NUCLEUS_SOPS_WAIT_SECONDS", "0")
    missing = tmp_path / "absent.env"
    assert invoke_utils(secrets, ("wait-for-sops", str(missing))) == 1
    captured = capsys.readouterr()
    assert "timed out after 0 s waiting for sops-nix to materialize:" in captured.err
    assert str(missing) in captured.err


def test_wait_for_sops_needs_at_least_one_path(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An empty request is a caller mistake, not an immediate success."""
    assert invoke_utils(secrets, ("wait-for-sops",)) == 2
    assert "missing required argument 'path'" in capsys.readouterr().err


def test_configure_gpg_agent_writes_the_console_users_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The agent config lands below the console user's home at 0700."""
    monkeypatch.setattr(secrets, "_console_user", lambda: "tester")
    monkeypatch.setattr(secrets, "_CONSOLE_HOME_PARENT", tmp_path)
    assert (
        invoke_utils(
            secrets, ("configure-gpg-agent", "--pinentry", "/nix/pinentry-mac")
        )
        == 0
    )
    directory = tmp_path / "tester" / ".gnupg"
    assert stat.S_IMODE(directory.stat().st_mode) == 0o700
    assert (directory / "gpg-agent.conf").read_text(encoding="utf-8") == (
        "pinentry-program /nix/pinentry-mac\nallow-loopback-pinentry\n"
    )


def test_configure_gpg_agent_skips_a_headless_console(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No console user means no home to write below."""
    monkeypatch.setattr(secrets, "_console_user", lambda: None)
    monkeypatch.setattr(secrets, "_CONSOLE_HOME_PARENT", tmp_path)
    assert (
        invoke_utils(
            secrets, ("configure-gpg-agent", "--pinentry", "/nix/pinentry-mac")
        )
        == 0
    )
    assert sorted(tmp_path.iterdir()) == []


def test_secrets_apply_user_command_streams(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Import and config commands go live while secret probes stay hidden."""
    root, _home, _decryptor, runner = _setup(tmp_path, monkeypatch)

    assert _run(root) == 0

    live_prefixes = ("gpg", "git", "ssh-add")
    hidden_prefixes = (("gpg", "--batch"), ("ssh-keygen", "-lf"))
    live = [
        record
        for record in runner.records
        if record[0][0] in live_prefixes and record[0][:2] != ("gpg", "--batch")
    ]
    hidden = [record for record in runner.records if record[0][:2] in hidden_prefixes]
    assert {record[0][0] for record in live} == {"gpg", "git", "ssh-add"}
    assert {record[0][0] for record in hidden} == {"gpg", "ssh-keygen"}
    for _command, _input, options in live:
        assert options["display"] is stream.Display.LIVE
        assert options["label"] == "secrets"
        assert "reason" not in options
        assert options["check"] is False
    for _command, _input, options in hidden:
        assert options["display"] is stream.Display.HIDDEN
        assert options["label"] == "secrets"
        assert options["reason"] is stream.HiddenReason.SECRET
        assert options["check"] is False
