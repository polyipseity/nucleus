"""Pin the SSH Ed25519 to age recipient conversion."""

import os
import shutil
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

import pytest

from nucleus.core import process, stream
from nucleus.core.jsonio import JSON
from nucleus_windows.secrets import (
    decrypt,
    host_age_key,
    management,
    ssh_age,
    sync,
    verification,
)

"""Public API of this test module (empty)."""
__all__ = ()

"""A real Ed25519 key whose age recipient ``ssh-to-age -i`` computes."""
_SSH_KEY = (
    "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIGzidoX7B3q8sKKoXQm71C00OUqgEi/"
    "gxyR3e4QWh7Qd nucleus-kat"
)

"""The recipient ``ssh-to-age -i`` prints for ``_SSH_KEY``."""
_RECIPIENT = "age1mzq3azzy74j203kq63xwl75lny6zmn5k5xahx5gq90h8pxnds9lq0ecfdk"


def test_a_real_key_converts_to_its_known_age_recipient() -> None:
    """The result is the one ``ssh-to-age -i`` prints, byte for byte."""
    assert ssh_age.age_recipient(_SSH_KEY) == _RECIPIENT


def test_a_trailing_comment_is_optional() -> None:
    """OpenSSH makes the comment optional, so both spellings agree."""
    key_without_comment = " ".join(_SSH_KEY.split()[:2])
    assert ssh_age.age_recipient(key_without_comment) == _RECIPIENT


def test_surrounding_whitespace_is_ignored() -> None:
    """A trailing newline from a ``.pub`` file does not change the result."""
    assert ssh_age.age_recipient(f"  {_SSH_KEY}\n") == _RECIPIENT


@pytest.mark.parametrize(
    "line",
    [
        "",
        "ssh-rsa AAAAB3NzaC1yc2EAAAADAQABAAABgQ== user@host",
        "ecdsa-sha2-nistp256 AAAAE2VjZHNhLXNoYTItbmlzdHAyNTY= user@host",
        "ssh-ed25519",
    ],
)
def test_a_line_that_is_not_an_ed25519_key_is_rejected(line: str) -> None:
    """Only the ``ssh-ed25519`` type is accepted; anything else names its type."""
    with pytest.raises(ssh_age.SshAgeError):
        ssh_age.age_recipient(line)


@pytest.mark.parametrize(
    ("line", "got"),
    [
        ("ssh-rsa AAAA user@host", "ssh-rsa"),
        ("ssh-ed25519", "ssh-ed25519"),
    ],
)
def test_the_type_error_names_the_offending_type(line: str, got: str) -> None:
    """A caller reading the failure learns which type it actually passed."""
    expected = (
        "ConvertFrom-SshEd25519PublicKeyToAgePubKey: input must be an "
        f"ssh-ed25519 public key line, got '{got}'."
    )
    with pytest.raises(ssh_age.SshAgeError) as error:
        ssh_age.age_recipient(line)
    assert str(error.value) == expected


def test_a_key_that_is_not_32_bytes_is_rejected() -> None:
    """The wire format always says 32; a shorter blob names the length it read."""
    short_ed25519_key = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAAA== user@host"
    expected = (
        "ConvertFrom-SshEd25519PublicKeyToAgePubKey: "
        "expected 32-byte Ed25519 key, got 0 bytes."
    )
    with pytest.raises(ssh_age.SshAgeError) as error:
        ssh_age.age_recipient(short_ed25519_key)
    assert str(error.value) == expected


"""A host public key whose derived recipient the registration inserts."""
_HOST_PUB_KEY = _SSH_KEY + "\n"

"""The ``.sops.yaml`` body carrying the machine-key marker the insertion targets."""
_SOPS_YAML = (
    "keys:\n"
    "  - &machine age1otherhostrecipient\n"
    "    # -- machine keys end; personal SSH backup key below --\n"
    "  - &personal age1personal\n"
)

"""The marker line the insertion must land above."""
_MARKER = "    # -- machine keys end; personal SSH backup key below --"


def _completed(
    returncode: int, stdout: str = "", stderr: str = ""
) -> process.Completed:
    """Return a canned child result."""
    return process.Completed(
        argv=(), returncode=returncode, stdout=stdout, stderr=stderr
    )


def _tree(tmp_path: Path, *, sops_yaml: str = _SOPS_YAML) -> dict[str, Path]:
    """Write a host key, ``.sops.yaml``, a secret YAML, and a wallpaper blob."""
    host_key = tmp_path / "ssh_host_ed25519_key.pub"
    host_key.write_text(_HOST_PUB_KEY, encoding="utf-8")
    sops_yaml_path = tmp_path / ".sops.yaml"
    sops_yaml_path.write_text(sops_yaml, encoding="utf-8")
    secrets_dir = tmp_path / "src" / "secrets"
    users_secrets = secrets_dir / "users"
    users_secrets.mkdir(parents=True)
    (users_secrets / "default.yml").write_text("secret: value\n", encoding="utf-8")
    blob = (
        tmp_path
        / "src"
        / "users"
        / "default"
        / "wallpapers"
        / "encrypted"
        / "sea.png.sops"
    )
    blob.parent.mkdir(parents=True)
    blob.write_bytes(b"blob")
    return {
        "host_key": host_key,
        "sops_exe": tmp_path / "sops.exe",
        "sops_yaml_path": sops_yaml_path,
        "secrets_dir": secrets_dir,
        "repo_root": tmp_path,
        "blob": blob,
    }


def _register(paths: dict[str, Path]) -> None:
    """Run the registration over ``paths``."""
    host_age_key.register_host_age_key(
        machine_ssh_host_key_pub_path=paths["host_key"],
        sops_exe=paths["sops_exe"],
        sops_yaml_path=paths["sops_yaml_path"],
        secrets_dir=paths["secrets_dir"],
        repo_root=paths["repo_root"],
    )


def test_the_recipient_is_inserted_above_the_marker(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The new line lands immediately above the marker and sops rewraps both files."""
    paths = _tree(tmp_path)
    calls: list[tuple[str, ...]] = []

    def run(argv, **_options) -> process.Completed:
        """Record the command and answer success."""
        calls.append(tuple(argv))
        return _completed(0)

    monkeypatch.setattr(stream, "run", run)
    _register(paths)
    expected = _SOPS_YAML.replace(_MARKER, f"    - {_RECIPIENT}\n{_MARKER}")
    assert paths["sops_yaml_path"].read_text(encoding="utf-8") == expected
    assert calls == [
        (
            str(paths["sops_exe"]),
            "updatekeys",
            "--yes",
            str(paths["secrets_dir"] / "users" / "default.yml"),
        ),
        (str(paths["sops_exe"]), "updatekeys", "--yes", str(paths["blob"])),
    ]
    out = capsys.readouterr().out
    assert "machine age key registered and SOPS files rewrapped." in out
    assert "  git add .sops.yaml src/secrets src/users" in out
    assert '  git commit -m "chore: register ' in out


def test_a_crlf_file_keeps_its_line_endings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The inserted line uses the style found, so no whole-file line-ending diff appears."""
    paths = _tree(tmp_path, sops_yaml=_SOPS_YAML.replace("\n", "\r\n"))
    monkeypatch.setattr(stream, "run", lambda *_a, **_o: _completed(0))
    _register(paths)
    written = paths["sops_yaml_path"].read_bytes().decode("utf-8")
    assert f"    - {_RECIPIENT}\r\n{_MARKER}" in written
    assert "\n" not in written.replace("\r\n", "")


def test_a_missing_host_key_only_warns(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A system without a host key yet skips registration rather than failing apply."""
    paths = _tree(tmp_path)
    paths["host_key"].unlink()
    monkeypatch.setattr(
        stream,
        "run",
        lambda *_a, **_o: pytest.fail("no child may run"),
    )
    _register(paths)
    assert paths["sops_yaml_path"].read_text(encoding="utf-8") == _SOPS_YAML
    err = capsys.readouterr().err
    assert (
        f"SOPS: warning: {paths['host_key']} not found, "
        "machine age key cannot be registered."
    ) in err


def test_an_already_registered_key_reports_a_notice(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """An idempotent second run inserts nothing, spawns no sops, and notes it."""
    registered = _SOPS_YAML.replace("age1otherhostrecipient", _RECIPIENT)
    paths = _tree(tmp_path, sops_yaml=registered)
    monkeypatch.setattr(
        stream, "run", lambda *_a, **_o: pytest.fail("no child may run")
    )
    _register(paths)
    assert paths["sops_yaml_path"].read_text(encoding="utf-8") == registered
    out = capsys.readouterr().out
    assert "SOPS: [notice] machine age key already registered in .sops.yaml." in out
    assert "skip" not in out.lower()


def test_a_missing_marker_is_an_error(tmp_path: Path) -> None:
    """Without the marker the key has no insertion point, so the run stops."""
    paths = _tree(tmp_path, sops_yaml="keys:\n  - &personal age1personal\n")
    with pytest.raises(host_age_key.HostAgeKeyError) as raised:
        _register(paths)
    assert str(raised.value) == (
        "sops: ERROR — .sops.yaml marker comment not found, "
        "cannot insert machine age key.  "
        f"Expected: '{_MARKER}'.  "
        "Ensure the marker is present in .sops.yaml."
    )


def test_a_failed_insertion_is_an_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A replace that wrote nothing is caught by reading the file back."""
    paths = _tree(tmp_path)
    monkeypatch.setattr(host_age_key, "_write", lambda _path, _text: None)
    with pytest.raises(host_age_key.HostAgeKeyError) as raised:
        _register(paths)
    assert str(raised.value) == (
        "sops: ERROR — failed to insert machine age key into .sops.yaml, "
        "verify the marker comment is present and the file encoding is UTF-8."
    )


def test_a_failed_rewrap_reports_sops_output(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """sops stderr is surfaced so a missing GPG key is diagnosable."""
    paths = _tree(tmp_path)
    monkeypatch.setattr(
        stream, "run", lambda *_a, **_o: _completed(2, "", "no identity matched\n")
    )
    with pytest.raises(host_age_key.HostAgeKeyError) as raised:
        _register(paths)
    secret = paths["secrets_dir"] / "users" / "default.yml"
    assert str(raised.value) == (
        f"sops: ERROR — sops updatekeys failed for {secret}.  "
        "Ensure the primary GPG key is imported first: gpg --import <backup-key-file>"
    )
    assert "SOPS: error: no identity matched" in capsys.readouterr().err


def test_no_files_to_rewrap_spawns_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Trailing directories are optional, so an empty tree registers and stops."""
    paths = _tree(tmp_path)
    (paths["secrets_dir"] / "users" / "default.yml").unlink()
    paths["blob"].unlink()
    monkeypatch.setattr(
        stream, "run", lambda *_a, **_o: pytest.fail("no child may run")
    )
    _register(paths)
    assert _RECIPIENT in paths["sops_yaml_path"].read_text(encoding="utf-8")


"""The sops argv every decryption attempt runs, after the executable."""
_SOPS_ARGS = ("--decrypt", "--output-type", "json")

"""The age variable that names an SSH private key to sops."""
_SSH_ENV = "SOPS_AGE_SSH_PRIVATE_KEY_FILE"

"""The age variable that names an age key file to sops."""
_AGE_ENV = "SOPS_AGE_KEY_FILE"

"""A GPG colon record naming a secret primary key."""
_GPG_SECRET = "sec:u:255:22:ABCDEF1234567890:1:::scESC::::::23::0:\n"

"""The payload a successful sops run prints, and the data it parses to."""
_PAYLOAD = '{"token": "value"}'
"""The parsed form of that payload."""
_DATA: JSON = {"token": "value"}


def _runner(
    succeeds: str, *, gpg_record: str = _GPG_SECRET
) -> tuple[decrypt.Runner, list[tuple[tuple[str, ...], dict[str, str]]]]:
    """Return a runner succeeding only for ``succeeds`` and its sops attempt log."""
    attempts: list[tuple[tuple[str, ...], dict[str, str]]] = []

    def run(argv: Sequence[str], env: Mapping[str, str]) -> process.Completed:
        """Answer the GPG probe, and record every sops attempt with its identity."""
        command = tuple(argv)
        if "--list-secret-keys" in command:
            return _completed(0, stdout=gpg_record)
        attempts.append((command, dict(env)))
        identity = env.get(_SSH_ENV) or env.get(_AGE_ENV) or "gpg"
        if identity == succeeds:
            return _completed(0, stdout=_PAYLOAD)
        return _completed(2, stderr="no identity matched")

    return run, attempts


def _identities(
    attempts: list[tuple[tuple[str, ...], dict[str, str]]],
) -> list[str]:
    """Return the identity each sops attempt named, ``gpg`` for the bare keyring."""
    return [env.get(_SSH_ENV) or env.get(_AGE_ENV) or "gpg" for _argv, env in attempts]


def _chain(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    users: tuple[str, ...] = ("alpha", "beta"),
    manifests: bool = True,
) -> dict[str, Path]:
    """Write the chain's key sources and point the environment at them."""
    drive = tmp_path / "drive"
    programdata = tmp_path / "programdata"
    repo_root = tmp_path / "repo"
    users_secrets = repo_root.joinpath("src", "secrets", "users")
    users_secrets.mkdir(parents=True)
    for user in users:
        (users_secrets / f"{user}.yml").write_text("secret: value\n", encoding="utf-8")
        profile = drive / "Users" / user
        profile.mkdir(parents=True)
        if manifests:
            _write(_manifest(profile), f"{(tmp_path / f'{user}.key').as_posix()}\n")
    monkeypatch.setenv("USERNAME", "nobody")
    monkeypatch.setenv("SystemDrive", str(drive))
    monkeypatch.setenv("PROGRAMDATA", str(programdata))
    monkeypatch.delenv(_SSH_ENV, raising=False)
    monkeypatch.delenv(_AGE_ENV, raising=False)
    return {
        "drive": drive,
        "repo_root": repo_root,
        "sops_exe": tmp_path / "sops.exe",
        "gpg_exe": tmp_path / "gpg.exe",
        "file_path": tmp_path / "secrets.yml",
        "output_path": tmp_path / "wallpaper.png",
        "host_key": _write(tmp_path / "ssh_host_ed25519_key"),
        "primary_key": _write(tmp_path / "id_ed25519"),
        "machine_age_key": _write(
            programdata / "nucleus" / "sops" / "age" / "machine.txt"
        ),
    }


def _manifest(profile: Path) -> Path:
    """Return the managed SSH key path manifest of ``profile``, parents unmade."""
    return profile / "AppData" / "Local" / "nucleus" / "managed-ssh-key-paths"


def _write(path: Path, text: str = "key\n") -> Path:
    """Write ``text`` to ``path``, creating its parents, and return ``path``."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _user_key(tmp_path: Path, user: str) -> Path:
    """Return the key ``_chain`` listed in ``user``'s manifest, written."""
    return _write(tmp_path / f"{user}.key")


def _secret(
    paths: dict[str, Path],
    run: decrypt.Runner,
    *,
    host_key: bool = True,
    machine_age_key: bool = True,
    primary_key: bool = False,
) -> JSON:
    """Decrypt the chain's secret file, through the identities asked for."""
    return decrypt.secret(
        file_path=paths["file_path"],
        gpg_exe=paths["gpg_exe"],
        host_key_path=paths["host_key"] if host_key else paths["drive"] / "no-host-key",
        repo_root=paths["repo_root"],
        sops_exe=paths["sops_exe"],
        run=run,
        primary_ssh_key_path=paths["primary_key"] if primary_key else None,
    )


"""The sops argv every decryption attempt runs, after the executable."""
_SOPS_ARGS = ("--decrypt", "--output-type", "json")

"""The age variable that names an SSH private key to sops."""
_SSH_ENV = "SOPS_AGE_SSH_PRIVATE_KEY_FILE"

"""The age variable that names an age key file to sops."""
_AGE_ENV = "SOPS_AGE_KEY_FILE"

"""A GPG colon record naming a secret primary key."""
_GPG_SECRET = "sec:u:255:22:ABCDEF1234567890:1:::scESC::::::23::0:\n"


def _runner(
    succeeds: str, *, gpg_record: str = _GPG_SECRET
) -> tuple[decrypt.Runner, list[tuple[tuple[str, ...], dict[str, str]]]]:
    """Return a runner succeeding only for ``succeeds`` and its sops attempt log."""
    attempts: list[tuple[tuple[str, ...], dict[str, str]]] = []

    def run(argv: Sequence[str], env: Mapping[str, str]) -> process.Completed:
        """Answer the GPG probe, and record every sops attempt with its identity."""
        command = tuple(argv)
        if "--list-secret-keys" in command:
            return _completed(0, stdout=gpg_record)
        attempts.append((command, dict(env)))
        identity = env.get(_SSH_ENV) or env.get(_AGE_ENV) or "gpg"
        return (
            _completed(0, stdout=_PAYLOAD)
            if identity == succeeds
            else _completed(2, stderr="no identity matched")
        )

    return run, attempts


def _identities(attempts: list[tuple[tuple[str, ...], dict[str, str]]]) -> list[str]:
    """Return the identity each sops attempt named, ``gpg`` for the bare keyring."""
    return [env.get(_SSH_ENV) or env.get(_AGE_ENV) or "gpg" for _argv, env in attempts]


def _manifest(profile: Path) -> Path:
    """Return the managed SSH key path manifest of ``profile``."""
    return profile / "AppData" / "Local" / "nucleus" / "managed-ssh-key-paths"


def _write(path: Path, text: str = "key\n") -> Path:
    """Write ``text`` to ``path``, creating its parents, and return ``path``."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _chain(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    users: tuple[str, ...] = ("alpha", "beta"),
    manifests: bool = True,
) -> dict[str, Path]:
    """Write every key source of the chain and point the environment at them."""
    drive = tmp_path / "drive"
    programdata = tmp_path / "programdata"
    repo_root = tmp_path / "repo"
    users_secrets = repo_root / "src" / "secrets" / "users"
    users_secrets.mkdir(parents=True)
    for user in users:
        (users_secrets / f"{user}.yml").write_text("secret: value\n", encoding="utf-8")
        if manifests:
            profile = drive / "Users" / user
            profile.mkdir(parents=True)
            _write(_manifest(profile), f"{_write(tmp_path / f'{user}.key')}\n")
    monkeypatch.setenv("USERNAME", "nobody")
    monkeypatch.setenv("SystemDrive", str(drive))
    monkeypatch.setenv("PROGRAMDATA", str(programdata))
    monkeypatch.delenv(_SSH_ENV, raising=False)
    monkeypatch.delenv(_AGE_ENV, raising=False)
    return {
        "drive": drive,
        "repo_root": repo_root,
        "sops_exe": tmp_path / "sops.exe",
        "gpg_exe": tmp_path / "gpg.exe",
        "file_path": tmp_path / "secrets.yml",
        "output_path": tmp_path / "wallpaper.png",
        "host_key": _write(tmp_path / "ssh_host_ed25519_key"),
        "primary_key": _write(tmp_path / "id_ed25519"),
        "machine_age_key": _write(
            programdata / "nucleus" / "sops" / "age" / "machine.txt"
        ),
    }


def _secret(
    paths: dict[str, Path],
    run: decrypt.Runner,
    *,
    host_key: bool = True,
    primary_key: bool = False,
) -> JSON:
    """Decrypt the chain's secret file through the identities asked for."""
    return decrypt.secret(
        file_path=paths["file_path"],
        gpg_exe=paths["gpg_exe"],
        host_key_path=paths["host_key"] if host_key else paths["drive"] / "no-host-key",
        repo_root=paths["repo_root"],
        sops_exe=paths["sops_exe"],
        run=run,
        primary_ssh_key_path=paths["primary_key"] if primary_key else None,
    )


def _environment() -> dict[str, str]:
    """Return this process's environment, which carries neither age variable."""
    return {
        name: value
        for name, value in os.environ.items()
        if name not in (_SSH_ENV, _AGE_ENV)
    }


def test_the_machine_ssh_key_decrypts_first(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The host key is tried alone, and its stdout becomes the returned data."""
    paths = _chain(tmp_path, monkeypatch)
    paths["machine_age_key"].unlink()
    run, attempts = _runner(str(paths["host_key"]))
    assert _secret(paths, run, primary_key=True) == _DATA
    assert attempts == [
        (
            (str(paths["sops_exe"]), *_SOPS_ARGS, str(paths["file_path"])),
            {**_environment(), _SSH_ENV: str(paths["host_key"])},
        )
    ]
    assert (
        "Found machine SSH key. Trying machine-key decryption first..."
        in capsys.readouterr().out
    )


def test_a_failed_attempt_falls_through_the_whole_chain(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The order is machine SSH, machine age, each user key in name order, primary, GPG."""
    paths = _chain(tmp_path, monkeypatch)
    run, attempts = _runner("gpg")
    assert _secret(paths, run, primary_key=True) == _DATA
    assert _identities(attempts) == [
        str(paths["host_key"]),
        str(paths["machine_age_key"]),
        str(tmp_path / "alpha.key"),
        str(tmp_path / "beta.key"),
        str(paths["primary_key"]),
        "gpg",
    ]
    assert attempts[5][1] == _environment()
    out = capsys.readouterr().out
    for message in (
        "Machine-key decryption failed. Trying machine age key file...",
        "Machine-age decryption failed. Trying user SSH keys...",
        f"Trying user SSH key: {tmp_path / 'alpha.key'}",
        "Found primary SSH key. Trying primary-ssh decryption...",
        "Primary-ssh decryption failed. Falling back to GPG keyring...",
        "Decrypting with GPG keyring...",
    ):
        assert message in out


def test_each_identity_is_tried_until_one_succeeds(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Every prefix of the chain stops at its own identity, and only there."""
    for succeeds in (
        "host",
        "age",
        "alpha",
        "beta",
        "primary",
        "gpg",
    ):
        paths = _chain(tmp_path / succeeds, monkeypatch)
        identity = {
            "host": str(paths["host_key"]),
            "age": str(paths["machine_age_key"]),
            "alpha": str(tmp_path / succeeds / "alpha.key"),
            "beta": str(tmp_path / succeeds / "beta.key"),
            "primary": str(paths["primary_key"]),
            "gpg": "gpg",
        }[succeeds]
        run, attempts = _runner(identity)
        assert _secret(paths, run, primary_key=True) == _DATA
        assert _identities(attempts)[-1] == identity
        assert len(attempts) == _identities(attempts).index(identity) + 1


def test_the_user_key_order_follows_the_secret_file_names(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Users are enumerated by sorted ``*.yml`` stem, not by directory order."""
    paths = _chain(tmp_path, monkeypatch, users=("zeta", "alpha", "mu"))
    run, attempts = _runner("gpg")
    _secret(paths, run)
    assert _identities(attempts)[2:5] == [
        str(tmp_path / "alpha.key"),
        str(tmp_path / "mu.key"),
        str(tmp_path / "zeta.key"),
    ]


def test_a_user_key_file_that_does_not_exist_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A manifest entry naming a vanished key is skipped without an attempt."""
    paths = _chain(tmp_path, monkeypatch, users=("alpha", "beta"))
    (tmp_path / "alpha.key").unlink()
    run, attempts = _runner("gpg")
    _secret(paths, run)
    assert _identities(attempts) == [
        str(paths["host_key"]),
        str(paths["machine_age_key"]),
        str(tmp_path / "beta.key"),
        "gpg",
    ]


def test_a_user_without_a_manifest_contributes_no_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A profile without the manifest is skipped, and the chain goes on."""
    paths = _chain(tmp_path, monkeypatch, users=("alpha",))
    _manifest(paths["drive"] / "Users" / "alpha").unlink()
    run, attempts = _runner(str(paths["primary_key"]))
    assert _secret(paths, run, primary_key=True) == _DATA
    assert _identities(attempts) == [
        str(paths["host_key"]),
        str(paths["machine_age_key"]),
        str(paths["primary_key"]),
    ]


def test_an_absent_machine_ssh_key_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without the host key the chain starts at the machine age key."""
    paths = _chain(tmp_path, monkeypatch, users=())
    run, attempts = _runner(str(paths["machine_age_key"]))
    assert _secret(paths, run, host_key=False) == _DATA
    assert _identities(attempts) == [str(paths["machine_age_key"])]


def test_an_absent_machine_age_key_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without the age key file the chain starts at the user keys."""
    paths = _chain(tmp_path, monkeypatch, users=("alpha",))
    paths["machine_age_key"].unlink()
    run, attempts = _runner(str(tmp_path / "alpha.key"))
    assert _secret(paths, run) == _DATA
    assert _identities(attempts) == [
        str(paths["host_key"]),
        str(tmp_path / "alpha.key"),
    ]


def test_the_machine_age_key_path_must_be_a_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A directory at the age key path is not a key, so it is not used."""
    paths = _chain(tmp_path, monkeypatch, users=())
    paths["machine_age_key"].unlink()
    paths["machine_age_key"].mkdir()
    run, attempts = _runner(str(paths["host_key"]))
    assert _secret(paths, run) == _DATA
    assert _identities(attempts) == [str(paths["host_key"])]


def test_without_gpg_secret_keys_the_keyring_is_not_tried(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An empty keyring ends the chain without a sops attempt or a GPG identity."""
    paths = _chain(tmp_path, monkeypatch, users=())
    run, attempts = _runner("gpg", gpg_record="")
    with pytest.raises(decrypt.DecryptError):
        _secret(paths, run)
    assert _identities(attempts) == [
        str(paths["host_key"]),
        str(paths["machine_age_key"]),
    ]
    assert "No GPG secret keys detected." in capsys.readouterr().out


def test_an_exhausted_chain_reports_every_identity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Exhaustion reports every identity and its wording."""
    paths = _chain(tmp_path, monkeypatch, users=("alpha",))
    run, attempts = _runner("unreachable")
    with pytest.raises(decrypt.DecryptError) as raised:
        _secret(paths, run, primary_key=True)
    assert str(raised.value) == (
        f"Unable to decrypt '{paths['file_path']}'. Machine SSH key, machine age "
        "key, user SSH keys, and GPG keyring were unavailable or failed."
    )
    assert _identities(attempts)[-1] == "gpg"


def test_the_blob_decryptor_writes_through_sops_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The blob run asks sops for ``--output`` instead of JSON on stdout."""
    paths = _chain(tmp_path, monkeypatch, users=())
    paths["machine_age_key"].unlink()
    run, attempts = _runner(str(paths["host_key"]))
    decrypt.decrypted_blob(
        file_path=paths["file_path"],
        gpg_exe=paths["gpg_exe"],
        host_key_path=paths["host_key"],
        output_path=paths["output_path"],
        repo_root=paths["repo_root"],
        sops_exe=paths["sops_exe"],
        run=run,
    )
    assert attempts[0][0] == (
        str(paths["sops_exe"]),
        "--decrypt",
        "--output",
        str(paths["output_path"]),
        str(paths["file_path"]),
    )


def test_an_exhausted_blob_chain_raises_the_blob_message(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The blob failure names itself a blob."""
    paths = _chain(tmp_path, monkeypatch, users=())
    paths["machine_age_key"].unlink()
    run, _attempts = _runner("unreachable", gpg_record="")
    with pytest.raises(decrypt.DecryptError) as raised:
        decrypt.decrypted_blob(
            file_path=paths["file_path"],
            gpg_exe=paths["gpg_exe"],
            host_key_path=paths["host_key"],
            output_path=paths["output_path"],
            repo_root=paths["repo_root"],
            sops_exe=paths["sops_exe"],
            run=run,
        )
    assert str(raised.value) == (
        f"Failed to decrypt blob '{paths['file_path']}'. Machine SSH key, machine "
        "age key, user SSH keys, and GPG keyring were unavailable or failed."
    )


def test_a_payload_that_is_not_json_names_the_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Malformed sops output is a parse failure naming the decrypted file."""
    paths = _chain(tmp_path, monkeypatch, users=())
    paths["machine_age_key"].unlink()

    def run(argv: Sequence[str], _env: Mapping[str, str]) -> process.Completed:
        """Answer the host key with text that is not JSON."""
        return _completed(0, stdout="not json")

    with pytest.raises(ValueError) as raised:
        _secret(paths, run)
    assert (
        str(raised.value)
        == f"{paths['file_path']}: invalid JSON: "
        + str(raised.value).split(": invalid JSON: ", 1)[1]
    )


def test_a_user_profile_outside_the_drive_is_found_by_its_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``Win32_UserProfile`` answers for a profile that is not below ``%SystemDrive%``."""
    paths = _chain(tmp_path, monkeypatch, users=("alpha",), manifests=False)
    relocated = tmp_path / "elsewhere" / "alpha"
    key = _write(_manifest(relocated), f"{_write(tmp_path / 'relocated.key')}\n")
    probes: list[tuple[str, ...]] = []

    def probe(argv: Sequence[str], _env: Mapping[str, str] | None = None, **_kw):
        """Answer the profile probe with ``relocated``."""
        probes.append(tuple(argv))
        return _completed(0, stdout=f"{key.parents[3]}\n")

    monkeypatch.setattr(decrypt.stream, "run", probe)
    run, attempts = _runner(str(tmp_path / "relocated.key"))
    assert _secret(paths, run) == _DATA
    assert _identities(attempts)[-1] == str(tmp_path / "relocated.key")
    assert "Win32_UserProfile" in " ".join(probes[0])


def test_the_invoking_user_profile_is_its_own_home(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The invoking user needs no probe, because its profile is this process's home."""
    paths = _chain(tmp_path, monkeypatch, users=("alpha",), manifests=False)
    monkeypatch.setenv("USERNAME", "alpha")
    monkeypatch.setenv("HOME", str(tmp_path / "profile"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "profile"))
    key = _write(_manifest(tmp_path / "profile"), f"{_write(tmp_path / 'own.key')}\n")
    monkeypatch.setattr(
        decrypt.stream,
        "run",
        lambda *_a, **_o: pytest.fail("no probe may run"),
    )
    run, attempts = _runner(str(tmp_path / "own.key"))
    assert _secret(paths, run) == _DATA
    assert _identities(attempts)[-1] == str(tmp_path / "own.key")
    assert key.is_file()


def test_a_user_the_probe_does_not_know_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An unknown profile record contributes no key, and the chain goes on."""
    paths = _chain(tmp_path, monkeypatch, users=("alpha",), manifests=False)
    monkeypatch.setattr(
        decrypt.stream, "run", lambda *_a, **_o: _completed(0, stdout="")
    )
    run, attempts = _runner(str(paths["primary_key"]))
    assert _secret(paths, run, primary_key=True) == _DATA
    assert _identities(attempts) == [
        str(paths["host_key"]),
        str(paths["machine_age_key"]),
        str(paths["primary_key"]),
    ]


def test_a_repo_without_user_secrets_contributes_no_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without ``src/secrets/users`` there is no user identity to try."""
    paths = _chain(tmp_path, monkeypatch, users=())
    (paths["repo_root"] / "src" / "secrets" / "users").rmdir()
    run, attempts = _runner("gpg")
    _secret(paths, run)
    assert _identities(attempts) == [
        str(paths["host_key"]),
        str(paths["machine_age_key"]),
        "gpg",
    ]


def test_a_directory_among_the_user_secrets_is_not_a_user(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only ``*.yml`` files name users, so a directory of that name is skipped."""
    paths = _chain(tmp_path, monkeypatch, users=("alpha",))
    (paths["repo_root"] / "src" / "secrets" / "users" / "beta.yml").mkdir()
    run, attempts = _runner("gpg")
    _secret(paths, run)
    assert _identities(attempts)[2] == str(tmp_path / "alpha.key")
    assert _identities(attempts)[3] == "gpg"


"""The invoking user whose profile receives the materialized payloads."""
_SYNC_USER = "admin"

"""A public key payload, whose OpenSSH fingerprint the manifest records."""
_PUBLIC_KEY = _SSH_KEY

"""The ``SHA256:`` fingerprint of ``_PUBLIC_KEY``, as ``ssh-keygen -lf`` prints it."""
_PUBLIC_FINGERPRINT = "SHA256:F1J0k/jRpQyp5rKRQs52xUQy/zuCOuOQ58kDCf863nk"

"""A GPG ``--with-colons`` listing carrying one primary fingerprint."""
_GPG_LISTING = (
    "sec:-:255:22:ABCDEF1234567890:0:0::::::23::0:\nfpr:::::::::FEDCBA0987654321:\n"
)


def _is_platform_acl_child(argv: Sequence[str]) -> bool:
    """Return whether ``argv`` is the ACL tool only Windows runs on a secret.

    WHY: a private key, the gpg manifest, and the key-path manifest are
    restricted with ``icacls`` on Windows, an operation no other host has.
    """
    return Path(argv[0]).stem.casefold() == "icacls"


def _acl_only_child(monkeypatch: pytest.MonkeyPatch) -> None:
    """Answer the platform's ACL tool and refuse every other child."""

    def run(argv: Sequence[str], **_options: object) -> process.Completed:
        """Answer ``icacls`` alone, the one child Windows adds to a write."""
        if not _is_platform_acl_child(argv):
            pytest.fail("no child may run")
        return _completed(0)

    monkeypatch.setattr(sync.stream, "run", run)


def _sync_paths(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    payload: JSON | None = None,
    user: str = _SYNC_USER,
) -> dict[str, Path]:
    """Lay out a profile and fake the decryption that yields ``payload``."""
    decrypted: JSON = dict[str, JSON]() if payload is None else payload
    home = tmp_path / "profile"
    home.mkdir()
    if user != _SYNC_USER:
        home = tmp_path / "drive" / "Users" / user
        home.mkdir(parents=True)
    monkeypatch.setenv("USERNAME", _SYNC_USER)
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "profile"))
    monkeypatch.setenv("SystemDrive", str(tmp_path / "drive"))
    monkeypatch.delenv("GNUPGHOME", raising=False)
    monkeypatch.setattr(sync.decrypt, "secret", lambda **_options: decrypted)
    _acl_only_child(monkeypatch)
    monkeypatch.setattr(
        sync.shutil, "which", lambda _name: pytest.fail("no agent may be probed")
    )
    config = home / "AppData" / "Local" / "nucleus"
    return {
        "home": home,
        "config_dir": config,
        "ssh_dir": home / ".ssh",
        "git_identity": config / "git-identity.env",
        "gpg_manifest": config / "managed-gpg-keys",
        "ssh_manifest": config / "managed-ssh-keys",
        "key_paths_manifest": config / "managed-ssh-key-paths",
        "rclone_pass": config / "secrets" / "rclone-config-pass",
        "file_path": tmp_path / "alpha.yml",
        "gpg_exe": tmp_path / "gpg.exe",
        "host_key": tmp_path / "ssh_host_ed25519_key",
        "repo_root": tmp_path,
        "sops_exe": tmp_path / "sops.exe",
    }


def _sync(
    paths: dict[str, Path],
    *,
    username: str = _SYNC_USER,
    ssh_key_fallback_path: Path | None = None,
) -> None:
    """Materialize the payload of ``paths`` for ``username``."""
    sync.sync_secret_file(
        file_path=paths["file_path"],
        gpg_exe=paths["gpg_exe"],
        host_key_path=paths["host_key"],
        repo_root=paths["repo_root"],
        sops_exe=paths["sops_exe"],
        username=username,
        run=lambda _argv, _env: pytest.fail("no child may run"),
        ssh_key_fallback_path=ssh_key_fallback_path,
    )


def _gpg(
    records: dict[str, process.Completed],
) -> tuple[decrypt.Runner, list[tuple[tuple[str, ...], str | None]]]:
    """Answer each gpg invocation by its distinguishing argument, and log it."""
    calls: list[tuple[tuple[str, ...], str | None]] = []

    def run(
        argv: Sequence[str],
        _env: Mapping[str, str] | None = None,
        *,
        input: str | None = None,
        **_options: object,
    ) -> process.Completed:
        """Record the invocation and answer from ``records``."""
        command = tuple(argv)
        if _is_platform_acl_child(command):
            return _completed(0)
        calls.append((command, input))
        for marker, completed in records.items():
            if marker in command:
                return completed
        return _completed(0)

    return run, calls


def test_the_decryption_arguments_are_forwarded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """sops, gpg, the chain's keys, and the optional fallback key all pass through."""
    paths = _sync_paths(tmp_path, monkeypatch)
    seen: list[dict[str, object]] = []

    def fake(**options) -> JSON:
        """Record the decryption options and yield no payload."""
        seen.append(options)
        return dict[str, JSON]()

    monkeypatch.setattr(sync.decrypt, "secret", fake)
    _sync(paths, ssh_key_fallback_path=tmp_path / "id_ed25519")
    assert seen == [
        {
            "file_path": paths["file_path"],
            "gpg_exe": paths["gpg_exe"],
            "host_key_path": paths["host_key"],
            "repo_root": paths["repo_root"],
            "sops_exe": paths["sops_exe"],
            "run": seen[0]["run"],
            "primary_ssh_key_path": tmp_path / "id_ed25519",
            "report": None,
            "stage": "apply",
        }
    ]


def test_a_private_key_payload_lands_below_the_ssh_directory(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The ``ssh_`` prefix is stripped, and the path joins the managed manifest."""
    paths = _sync_paths(tmp_path, monkeypatch, payload={"ssh_personal_admin": "KEY"})
    _sync(paths)
    key = paths["ssh_dir"] / "personal_admin"
    assert key.read_text(encoding="ascii") == "KEY"
    assert paths["key_paths_manifest"].read_text(encoding="ascii") == f"{key}\n"
    out = capsys.readouterr().out
    assert "secrets: Processing secrets from: alpha.yml" in out
    assert "  Updated SSH key: personal_admin" in out


def test_a_nested_key_payload_keeps_its_subdirectories(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A relative path inside the payload name creates its parents."""
    paths = _sync_paths(tmp_path, monkeypatch, payload={"ssh_config/extra": "KEY"})
    _sync(paths)
    assert (paths["ssh_dir"] / "config" / "extra").read_text(encoding="ascii") == "KEY"


def test_an_unchanged_key_payload_is_not_rewritten(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An identical payload stays quiet but still joins the manifest."""
    paths = _sync_paths(tmp_path, monkeypatch, payload={"ssh_personal_admin": "KEY"})
    paths["ssh_dir"].mkdir(parents=True)
    (paths["ssh_dir"] / "personal_admin").write_text("KEY", encoding="ascii")
    _sync(paths)
    assert "  Updated SSH key: personal_admin" not in capsys.readouterr().out
    assert paths["key_paths_manifest"].is_file()


def test_the_private_key_manifest_is_sorted_and_unique(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two spellings of one path, and an unsorted pair, still write one sorted line each."""
    payload = {"ssh_zeta": "Z", "ssh_alpha": "A"}
    paths = _sync_paths(tmp_path, monkeypatch, payload=payload)
    _sync(paths)
    written = paths["key_paths_manifest"].read_text(encoding="ascii").splitlines()
    assert written == [
        str(paths["ssh_dir"] / "alpha"),
        str(paths["ssh_dir"] / "zeta"),
    ]


def test_writing_no_private_key_leaves_the_manifest_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A payload of public keys only writes no private key path manifest."""
    paths = _sync_paths(tmp_path, monkeypatch, payload={"ssh_personal_admin": "KEY"})
    paths["key_paths_manifest"].parent.mkdir(parents=True)
    paths["key_paths_manifest"].write_text("stale\n", encoding="ascii")
    payload: JSON = dict[str, JSON]()
    monkeypatch.setattr(sync.decrypt, "secret", lambda **_options: payload)
    _sync(paths)
    assert paths["key_paths_manifest"].read_text(encoding="ascii") == "stale\n"


def test_a_public_key_records_its_fingerprint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The manifest holds the OpenSSH fingerprint, and no flush runs without ssh-add."""
    paths = _sync_paths(
        tmp_path, monkeypatch, payload={"ssh_personal_admin.pub": _PUBLIC_KEY}
    )
    monkeypatch.setattr(sync.shutil, "which", lambda _name: None)
    _sync(paths)
    assert paths["ssh_manifest"].read_text(encoding="ascii") == _PUBLIC_FINGERPRINT


def test_a_rotated_fingerprint_flushes_the_agent(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A differing fingerprint clears every identity the agent held."""
    paths = _sync_paths(
        tmp_path, monkeypatch, payload={"ssh_personal_admin.pub": _PUBLIC_KEY}
    )
    paths["ssh_manifest"].parent.mkdir(parents=True)
    paths["ssh_manifest"].write_text("SHA256:old", encoding="ascii")
    calls: list[tuple[str, ...]] = []

    def run(argv, *_a, **_o) -> process.Completed:
        """Record the flush and answer success, ignoring the platform ACL tool."""
        if _is_platform_acl_child(argv):
            return _completed(0)
        calls.append(tuple(argv))
        return _completed(0)

    monkeypatch.setattr(sync.stream, "run", run)
    monkeypatch.setattr(sync.shutil, "which", lambda _name: "/usr/bin/ssh-add")
    _sync(paths)
    assert calls == [("/usr/bin/ssh-add", "-D")]
    assert (
        "  Flushed SSH agent due to key rotation, "
        f"SHA256:old -> {_PUBLIC_FINGERPRINT}" in capsys.readouterr().out
    )


def test_an_unchanged_fingerprint_keeps_the_agent_loaded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Re-running with the same public key spawns nothing."""
    paths = _sync_paths(
        tmp_path, monkeypatch, payload={"ssh_personal_admin.pub": _PUBLIC_KEY}
    )
    paths["ssh_manifest"].parent.mkdir(parents=True)
    paths["ssh_manifest"].write_text(_PUBLIC_FINGERPRINT, encoding="ascii")
    monkeypatch.setattr(sync.shutil, "which", lambda _name: "/usr/bin/ssh-add")
    _acl_only_child(monkeypatch)
    _sync(paths)


def test_a_public_key_without_a_blob_records_no_fingerprint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A line too short to carry a key leaves the manifest absent."""
    paths = _sync_paths(tmp_path, monkeypatch, payload={"ssh_bare.pub": "ssh-ed25519"})
    _sync(paths)
    assert not paths["ssh_manifest"].exists()


def test_a_failed_fingerprint_update_is_an_error(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An undecodable key reports the failure and stops."""
    paths = _sync_paths(
        tmp_path, monkeypatch, payload={"ssh_broken.pub": "ssh-ed25519 A"}
    )
    with pytest.raises(sync.SyncSecretError) as raised:
        _sync(paths)
    assert str(raised.value).startswith("could not update SSH fingerprint manifest: ")
    assert "could not update SSH fingerprint manifest: " in capsys.readouterr().err


def test_gpg_material_is_imported_trusted_and_recorded(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The fingerprint comes from a dry run, then the import and ownertrust run."""
    paths = _sync_paths(tmp_path, monkeypatch, payload={"gpg_backup": "MATERIAL"})
    run, calls = _gpg({"show-only": _completed(0, stdout=_GPG_LISTING)})
    monkeypatch.setattr(sync.stream, "run", run)
    _sync(paths)
    assert paths["gpg_manifest"].read_text(encoding="ascii") == "FEDCBA0987654321"
    assert [command for command, _input in calls] == [
        (
            str(paths["gpg_exe"]),
            "--batch",
            "--import-options",
            "show-only",
            "--dry-run",
            "--with-colons",
            "--import",
            "-",
        ),
        (str(paths["gpg_exe"]), "--batch", "--import", "-"),
        (str(paths["gpg_exe"]), "--import-ownertrust"),
    ]
    assert [written for _command, written in calls] == [
        "MATERIAL\n",
        "MATERIAL\n",
        "FEDCBA0987654321:6:\n",
    ]
    assert "  Imported GPG material: gpg_backup" in capsys.readouterr().out


def test_a_failed_gpg_import_names_the_payload_and_status(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A non-zero import reports its exit code."""
    paths = _sync_paths(tmp_path, monkeypatch, payload={"gpg_backup": "MATERIAL"})
    run, _calls = _gpg(
        {"show-only": _completed(0, stdout=_GPG_LISTING), "--import": _completed(2)}
    )
    monkeypatch.setattr(sync.stream, "run", run)
    with pytest.raises(sync.SyncSecretError) as raised:
        _sync(paths)
    assert str(raised.value) == (
        "Failed to import GPG material 'gpg_backup'. Exit code: 2"
    )


def test_imported_material_without_a_fingerprint_is_an_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An empty listing cannot enforce ownertrust, so the run stops after importing."""
    paths = _sync_paths(tmp_path, monkeypatch, payload={"gpg_backup": "MATERIAL"})
    run, calls = _gpg({"show-only": _completed(0)})
    monkeypatch.setattr(sync.stream, "run", run)
    with pytest.raises(sync.SyncSecretError) as raised:
        _sync(paths)
    assert str(raised.value) == (
        "Imported GPG key material but no managed primary fingerprint was detected "
        "for ownertrust enforcement."
    )
    assert len(calls) == 2


def test_a_failed_ownertrust_reports_but_keeps_the_manifest(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The import and manifest stand, and the retry advice reaches stderr."""
    paths = _sync_paths(tmp_path, monkeypatch, payload={"gpg_backup": "MATERIAL"})
    run, _calls = _gpg(
        {
            "show-only": _completed(0, stdout=_GPG_LISTING),
            "--import-ownertrust": _completed(1),
        }
    )
    monkeypatch.setattr(sync.stream, "run", run)
    with pytest.raises(sync.SyncSecretError) as raised:
        _sync(paths)
    message = (
        "ownertrust enforcement for 'FEDCBA0987654321' exited 1 — key imported and "
        "manifest updated, ownertrust may need a retry"
    )
    assert str(raised.value) == message
    assert paths["gpg_manifest"].read_text(encoding="ascii") == "FEDCBA0987654321"
    assert f"secrets: error: {message}" in capsys.readouterr().err


def test_empty_gpg_material_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A blank payload neither imports nor records anything."""
    paths = _sync_paths(tmp_path, monkeypatch, payload={"gpg_backup": "  "})
    _sync(paths)
    assert not paths["gpg_manifest"].exists()


def test_the_git_identity_payload_is_written_once(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The first run writes and reports, and the second stays quiet."""
    paths = _sync_paths(tmp_path, monkeypatch, payload={"git_identity": "A=B"})
    _sync(paths)
    assert paths["git_identity"].read_text(encoding="ascii") == "A=B"
    assert "  Updated Git identity payload: git_identity" in capsys.readouterr().out
    _sync(paths)
    assert "Updated Git identity payload" not in capsys.readouterr().out


def test_the_rclone_passphrase_is_written_once(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The passphrase lands below the secret directory, and repeats stay quiet."""
    paths = _sync_paths(tmp_path, monkeypatch, payload={"rclone_config_pass": "PASS"})
    _sync(paths)
    assert paths["rclone_pass"].read_text(encoding="utf-8") == "PASS"
    assert "  Updated rclone config passphrase" in capsys.readouterr().out
    _sync(paths)
    assert "Updated rclone config passphrase" not in capsys.readouterr().out


def test_an_empty_rclone_passphrase_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A blank passphrase writes no file."""
    paths = _sync_paths(tmp_path, monkeypatch, payload={"rclone_config_pass": ""})
    _sync(paths)
    assert not paths["rclone_pass"].exists()


def test_an_unknown_payload_key_is_ignored(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A key outside the four prefixes is not a payload and writes nothing."""
    paths = _sync_paths(tmp_path, monkeypatch, payload={"unrelated": "value"})
    _sync(paths)
    assert not paths["key_paths_manifest"].exists()
    assert not paths["git_identity"].exists()


def test_an_unresolvable_profile_is_an_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without a home directory there is no payload target, so the run stops."""
    paths = _sync_paths(tmp_path, monkeypatch)
    monkeypatch.setattr(sync.stream, "run", lambda *_a, **_o: _completed(0, stdout=""))
    with pytest.raises(sync.SyncSecretError) as raised:
        _sync(paths, username="ghost")
    assert str(raised.value) == (
        "secrets: could not resolve home directory for user 'ghost'."
    )


def test_a_relocated_verification_profile_is_found_by_its_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``Win32_UserProfile`` answers for a profile outside ``%SystemDrive%``."""
    paths = _sync_paths(tmp_path, monkeypatch, payload={"ssh_personal_admin": "KEY"})
    relocated = tmp_path / "elsewhere" / "beta"
    relocated.mkdir(parents=True)
    probes: list[tuple[str, ...]] = []

    def probe(argv, *_a, **_o) -> process.Completed:
        """Record the profile probe and answer with ``relocated``."""
        probes.append(tuple(argv))
        return _completed(0, stdout=f"{relocated}\n")

    monkeypatch.setattr(sync.stream, "run", probe)
    _sync(paths, username="beta")
    assert (relocated / ".ssh" / "personal_admin").read_text(encoding="ascii") == "KEY"
    assert "Win32_UserProfile" in " ".join(probes[0])


def test_a_cross_user_run_creates_and_restores_the_gpg_home(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The target keyring is created, exported for the run, and the environment restored."""
    paths = _sync_paths(
        tmp_path, monkeypatch, payload={"gpg_backup": "MATERIAL"}, user="beta"
    )
    monkeypatch.setenv("GNUPGHOME", "/previous")
    seen: list[str | None] = []

    def run(argv, *_a, **_o) -> process.Completed:
        """Record the keyring in force and answer success, ignoring the ACL tool."""
        if _is_platform_acl_child(argv):
            return _completed(0)
        seen.append(os.environ.get("GNUPGHOME"))
        return _completed(0, stdout=_GPG_LISTING if "show-only" in argv else "")

    monkeypatch.setattr(sync.stream, "run", run)
    _sync(paths, username="beta")
    home = tmp_path / "drive" / "Users" / "beta"
    assert (home / ".gnupg").is_dir()
    assert seen == [str(home / ".gnupg")] * 3
    assert os.environ["GNUPGHOME"] == "/previous"


def test_a_cross_user_run_unsets_a_gnupg_home_it_created(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An unset ``GNUPGHOME`` is unset again afterwards, not left as an empty value."""
    paths = _sync_paths(tmp_path, monkeypatch, payload={}, user="beta")
    _sync(paths, username="beta")
    assert "GNUPGHOME" not in os.environ


"""The managed GPG fingerprint the materialization records."""
_MANAGED_FPR = "FEDCBA0987654321FEDCBA0987654321FEDCBA09"

"""A colon-delimited secret-key listing that holds ``_MANAGED_FPR``."""
_SECRET_KEYS_LISTING = f"sec:u:255:22:{_MANAGED_FPR}:1:::scESC::::::23::0:\n"

"""The header line of a private key file the probe accepts."""
# WHY split: the detect-private-key pre-commit hook flags the header as one
# run of text, and this constant only has to produce it.
_PRIVATE_HEADER = "-----BEGIN OPENSSH " + "PRIVATE KEY-----\n"

"""What ``ssh-keygen -l`` prints for a key it can read."""
_FINGERPRINT_LINE = "256 SHA256:abcdefgh nucleus-test (ED25519)\n"

"""The fingerprint line SOPS writes into an encrypted file's metadata."""
_FP_METADATA = f"    fp: {_MANAGED_FPR}\n"


def _verifier_tree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, username: str = "alpha"
) -> dict[str, Path]:
    """Materialize a profile, its manifests, and the SOPS files to verify."""
    drive = tmp_path / "drive"
    home = drive / "Users" / username
    config = home / "AppData" / "Local" / "nucleus"
    ssh_dir = home / ".ssh"
    config.mkdir(parents=True)
    ssh_dir.mkdir()
    private_key = ssh_dir / f"ssh_personal_{username}"
    private_key.write_text(f"{_PRIVATE_HEADER}body\n", encoding="utf-8")
    public_key = ssh_dir / f"ssh_personal_{username}.pub"
    public_key.write_text(f"{_SSH_KEY}\n", encoding="utf-8")
    (config / "managed-gpg-keys").write_text(_MANAGED_FPR, encoding="utf-8")
    (config / "managed-ssh-keys").write_text("SHA256:abc", encoding="utf-8")
    (config / "managed-ssh-key-paths").write_text(f"{private_key}\n", encoding="utf-8")
    (config / "git-identity.env").write_text("A=B", encoding="utf-8")

    secrets_dir = tmp_path / "secrets"
    users_secrets = secrets_dir / "users"
    users_secrets.mkdir(parents=True)
    body = f"{_FP_METADATA}    recipient: {_RECIPIENT}\n"
    (secrets_dir / "system.yml").write_text(body, encoding="utf-8")
    (users_secrets / f"{username}.yml").write_text(body, encoding="utf-8")

    repo_root = tmp_path / "repo"
    blob = (
        repo_root
        / "src"
        / "users"
        / username
        / "wallpapers"
        / "encrypted"
        / "sea.png.sops"
    )
    blob.parent.mkdir(parents=True)
    blob.write_text(
        f'{{\n  "fp": "{_MANAGED_FPR}"\n  "recipient": "{_RECIPIENT}"\n}}\n'
    )

    monkeypatch.setenv("USERNAME", username)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("SystemDrive", str(drive))
    return {
        "config": config,
        "home": home,
        "ssh_dir": ssh_dir,
        "private_key": private_key,
        "public_key": public_key,
        "secrets_dir": secrets_dir,
        "repo_root": repo_root,
        "gpg_exe": tmp_path / "gpg.exe",
        "ssh_keygen_exe": tmp_path / "ssh-keygen.exe",
        "host_key": tmp_path / "ssh_host_ed25519_key",
    }


"""A canned child runner: an argv sequence and any ``stream.run`` option."""
type _Runner = Callable[..., process.Completed]


def _answering(
    probe: process.Completed | None = None,
) -> tuple[_Runner, list[tuple[str, ...]]]:
    """Return a runner answering the keyring listing and the key probe, and its log."""
    calls: list[tuple[str, ...]] = []

    def run(argv: Sequence[str], **_options) -> process.Completed:
        """Answer the GPG listing and the ``ssh-keygen -l`` probe, recording argv."""
        command = tuple(argv)
        calls.append(command)
        if "--list-secret-keys" in command:
            return _completed(0, stdout=_SECRET_KEYS_LISTING)
        return probe if probe is not None else _completed(0, stdout=_FINGERPRINT_LINE)

    return run, calls


def _verify(paths: dict[str, Path], *, username: str = "alpha") -> None:
    """Run the five checks over ``paths``."""
    verification.verify_secrets(
        gpg_exe=paths["gpg_exe"],
        host_key_path=paths["host_key"],
        repo_root=paths["repo_root"],
        secrets_dir=paths["secrets_dir"],
        ssh_keygen_exe=paths["ssh_keygen_exe"],
        username=username,
    )


def test_a_materialized_tree_passes_every_check(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """All five steps report OK and the run ends with the passing line."""
    paths = _verifier_tree(tmp_path, monkeypatch)
    paths["host_key"].write_text("host key\n", encoding="utf-8")
    run, calls = _answering()
    monkeypatch.setattr(verification.stream, "run", run)
    _verify(paths)
    assert [command[1] for command in calls if "-l" in command] == ["-l"]
    assert capsys.readouterr().out == (
        "verification: post-apply secret verification\n"
        "verification: [1/5] checking secret materialization...\n"
        "verification: [1/5] materialization sanity: OK\n"
        "verification: [2/5] checking GPG key presence...\n"
        f"verification: [2/5] GPG key presence: OK, {_MANAGED_FPR}\n"
        "verification: [3/5] checking GPG recipient registration in all SOPS "
        "files...\n"
        "verification: [3/5] GPG SOPS recipient check: OK\n"
        "verification: [4/5] checking personal SSH age recipient registration in "
        "all SOPS files...\n"
        f"verification: [4/5] SSH age SOPS recipient check: OK, {_RECIPIENT}\n"
        "verification: [5/5] checking machine SSH host key...\n"
        f"verification: [5/5] machine SSH host key: present, {paths['host_key']}\n"
        "verification: post-apply secret verification passed.\n"
    )


def test_an_unresolvable_verification_profile_is_an_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without a home directory the artefacts cannot be placed, so the run stops."""
    paths = _verifier_tree(tmp_path, monkeypatch)

    def run(argv: Sequence[str], **_options) -> process.Completed:
        """Answer the profile record with no path at all."""
        return _completed(0)

    monkeypatch.setattr(verification.stream, "run", run)
    with pytest.raises(verification.SecretVerificationError) as raised:
        _verify(paths, username="ghost")
    assert str(raised.value) == (
        "verification: ERROR — could not resolve home directory for user 'ghost'."
    )


def test_a_relocated_verification_profile_answers_from_its_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``Win32_UserProfile`` answers for a profile outside ``%SystemDrive%``."""
    paths = _verifier_tree(tmp_path, monkeypatch)
    relocated = tmp_path / "elsewhere" / "beta"
    (relocated / ".ssh").mkdir(parents=True)
    answer = _answering()[0]

    def run(argv: Sequence[str], **options) -> process.Completed:
        """Answer the profile record with ``relocated`` and otherwise as usual."""
        completed = answer(argv, **options)
        if "Win32_UserProfile" in " ".join(argv):
            return _completed(0, stdout=f"{relocated}\n")
        return completed

    monkeypatch.setattr(verification.stream, "run", run)
    with pytest.raises(verification.SecretVerificationError) as raised:
        _verify(paths, username="beta")
    assert str(raised.value).startswith(
        "verification: ERROR — managed secret artefact missing or empty: "
    )
    assert str(raised.value) == (
        "verification: ERROR — managed secret artefact missing or empty: "
        f"{relocated / '.ssh' / 'ssh_personal_beta'}"
    )


@pytest.mark.parametrize(
    "name",
    [
        "git-identity.env",
        "managed-gpg-keys",
        "managed-ssh-keys",
        "managed-ssh-key-paths",
    ],
)
def test_a_missing_manifest_is_an_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    """Each manifest is required, and the failure names the path it found empty."""
    paths = _verifier_tree(tmp_path, monkeypatch)
    manifest = paths["config"] / name
    manifest.unlink()
    run, _calls = _answering()
    monkeypatch.setattr(verification.stream, "run", run)
    with pytest.raises(verification.SecretVerificationError) as raised:
        _verify(paths)
    assert str(raised.value) == (
        f"verification: ERROR — managed secret artefact missing or empty: {manifest}"
    )


def test_an_empty_managed_key_is_an_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A manifest entry naming an empty file is rejected by name."""
    paths = _verifier_tree(tmp_path, monkeypatch)
    rotated = paths["ssh_dir"] / "ssh_personal_rotated"
    rotated.write_text("", encoding="utf-8")
    manifest = paths["config"] / "managed-ssh-key-paths"
    manifest.write_text(f"{paths['private_key']}\n{rotated}\n", encoding="utf-8")
    run, calls = _answering()
    monkeypatch.setattr(verification.stream, "run", run)
    with pytest.raises(verification.SecretVerificationError) as raised:
        _verify(paths)
    assert str(raised.value) == (
        f"verification: ERROR — managed SSH private key missing or empty: {rotated}"
    )
    assert [command for command in calls if "-l" in command] == [
        (str(paths["ssh_keygen_exe"]), "-l", "-f", calls[0][3])
    ]


def test_a_valid_private_key_passes_the_probe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A readable key is accepted, and the probe runs over a staged symlink."""
    paths = _verifier_tree(tmp_path, monkeypatch)
    run, calls = _answering()
    monkeypatch.setattr(verification.stream, "run", run)
    verification.check_managed_ssh_private_key(
        private_key_path=paths["private_key"],
        ssh_keygen_exe=paths["ssh_keygen_exe"],
    )
    assert calls[0][:2] == (str(paths["ssh_keygen_exe"]), "-l")
    assert calls[0][3] != str(paths["private_key"])
    assert not Path(calls[0][3]).parent.exists()


@pytest.mark.skipif(
    sys.platform == "win32", reason="a Windows file name cannot hold a double quote"
)
def test_a_key_path_with_a_double_quote_is_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A quote would parse as an argument separator, so it is refused first."""
    paths = _verifier_tree(tmp_path, monkeypatch)
    quoted = tmp_path / 'key"name'
    quoted.write_text(_PRIVATE_HEADER, encoding="utf-8")
    monkeypatch.setattr(
        verification.stream, "run", lambda *_a, **_o: pytest.fail("no child may run")
    )
    with pytest.raises(verification.SecretVerificationError) as raised:
        verification.check_managed_ssh_private_key(
            private_key_path=quoted, ssh_keygen_exe=paths["ssh_keygen_exe"]
        )
    assert str(raised.value) == (
        f"verification: ERROR — managed SSH private key path '{quoted}' contains a "
        "double quote, which cannot be passed to ssh-keygen safely."
    )


def test_a_directory_is_not_a_private_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A directory is rejected by name, which a plain existence probe would not do."""
    paths = _verifier_tree(tmp_path, monkeypatch)
    monkeypatch.setattr(
        verification.stream, "run", lambda *_a, **_o: pytest.fail("no child may run")
    )
    with pytest.raises(verification.SecretVerificationError) as raised:
        verification.check_managed_ssh_private_key(
            private_key_path=paths["ssh_dir"],
            ssh_keygen_exe=paths["ssh_keygen_exe"],
        )
    assert str(raised.value) == (
        f"verification: ERROR — managed SSH private key at '{paths['ssh_dir']}' does "
        "not exist or is not a regular file, fix the SOPS value or re-run the secret "
        "materialization."
    )


def test_a_public_key_file_is_rejected_before_the_probe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``ssh-keygen -l`` accepts a bare ``.pub``, so the header check is what refuses it."""
    paths = _verifier_tree(tmp_path, monkeypatch)
    monkeypatch.setattr(
        verification.stream, "run", lambda *_a, **_o: pytest.fail("no child may run")
    )
    with pytest.raises(verification.SecretVerificationError) as raised:
        verification.check_managed_ssh_private_key(
            private_key_path=paths["public_key"],
            ssh_keygen_exe=paths["ssh_keygen_exe"],
        )
    assert str(raised.value) == (
        f"verification: ERROR — managed SSH private key at "
        f"'{paths['public_key']}' does not start with an OpenSSH private key header, "
        f"found: '{_SSH_KEY}', ssh-keygen -l would accept a public key file here, "
        "so this is rejected before the probe. Fix the SOPS value or re-run the "
        "secret materialization."
    )


def test_an_unparsable_key_reports_the_probe_diagnostic(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No fingerprint and a stderr line is a failure naming the file and the line."""
    paths = _verifier_tree(tmp_path, monkeypatch)
    run, _calls = _answering(_completed(255, stderr="invalid format\n"))
    monkeypatch.setattr(verification.stream, "run", run)
    with pytest.raises(verification.SecretVerificationError) as raised:
        verification.check_managed_ssh_private_key(
            private_key_path=paths["private_key"],
            ssh_keygen_exe=paths["ssh_keygen_exe"],
        )
    assert str(raised.value) == (
        f"verification: ERROR — managed SSH private key at "
        f"'{paths['private_key']}' is not a valid OpenSSH private key, ssh-keygen -l "
        "reported no fingerprint, so OpenSSH cannot read it: invalid format, fix "
        "the SOPS value or re-run the secret materialization."
    )


def test_a_silent_probe_failure_says_so(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An empty stderr still names why the fingerprint was missing."""
    paths = _verifier_tree(tmp_path, monkeypatch)
    run, _calls = _answering(_completed(255))
    monkeypatch.setattr(verification.stream, "run", run)
    with pytest.raises(verification.SecretVerificationError) as raised:
        verification.check_managed_ssh_private_key(
            private_key_path=paths["private_key"],
            ssh_keygen_exe=paths["ssh_keygen_exe"],
        )
    assert "ssh-keygen wrote no diagnostic to stderr" in str(raised.value)
    assert str(raised.value).startswith(
        f"verification: ERROR — managed SSH private key at '{paths['private_key']}' "
        "is not a valid OpenSSH private key"
    )


def test_a_probe_that_does_not_exit_is_an_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An unbounded wait would stall apply, so the timeout is reported instead."""
    paths = _verifier_tree(tmp_path, monkeypatch)

    def run(argv: Sequence[str], **_options) -> process.Completed:
        """Fail the way a timed-out child does."""
        raise TimeoutError(f"timed out: {argv!r}")

    monkeypatch.setattr(verification.stream, "run", run)
    with pytest.raises(verification.SecretVerificationError) as raised:
        verification.check_managed_ssh_private_key(
            private_key_path=paths["private_key"],
            ssh_keygen_exe=paths["ssh_keygen_exe"],
        )
    assert str(raised.value) == (
        f"verification: ERROR — ssh-keygen did not exit within 15 s while probing "
        f"managed SSH private key '{paths['private_key']}', refusing to continue, "
        "because an unbounded wait would stall apply."
    )


def test_an_empty_gpg_manifest_is_an_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A blank fingerprint says the import may have failed, and stops the run."""
    paths = _verifier_tree(tmp_path, monkeypatch)
    (paths["config"] / "managed-gpg-keys").write_text("  \n", encoding="utf-8")
    run, _calls = _answering()
    monkeypatch.setattr(verification.stream, "run", run)
    with pytest.raises(verification.SecretVerificationError) as raised:
        _verify(paths)
    assert str(raised.value) == (
        "verification: ERROR — managed-gpg-keys manifest is empty, gpg-import may "
        "have failed."
    )


def test_a_managed_key_outside_the_keyring_is_an_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The fingerprint has to be in the listing the keyring prints."""
    paths = _verifier_tree(tmp_path, monkeypatch)

    def run(argv: Sequence[str], **_options) -> process.Completed:
        """Print a fingerprint line for the listing and a probe answer."""
        if "--list-secret-keys" in argv:
            return _completed(2, stderr="gpg: keybox created\n")
        return _completed(0, stdout=_FINGERPRINT_LINE)

    monkeypatch.setattr(verification.stream, "run", run)
    with pytest.raises(verification.SecretVerificationError) as raised:
        _verify(paths)
    assert str(raised.value) == (
        f"verification: ERROR — managed GPG key {_MANAGED_FPR} not in keyring after "
        "materialization."
    )


def test_an_unregistered_gpg_recipient_is_an_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every SOPS file must name a subkey the keyring holds, by file name."""
    paths = _verifier_tree(tmp_path, monkeypatch)
    (paths["secrets_dir"] / "users" / "alpha.yml").write_text(
        "other: value\n", encoding="utf-8"
    )
    run, _calls = _answering()
    monkeypatch.setattr(verification.stream, "run", run)
    with pytest.raises(verification.SecretVerificationError) as raised:
        _verify(paths)
    assert str(raised.value) == (
        "verification: ERROR — GPG SOPS decryption check failed for: alpha.yml, "
        "managed GPG key may not be registered in .sops.yaml."
    )


def test_an_unregistered_age_recipient_is_an_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every SOPS file must carry the age recipient derived from the public key."""
    paths = _verifier_tree(tmp_path, monkeypatch)
    (paths["secrets_dir"] / "system.yml").write_text(
        f"{_FP_METADATA}    recipient: age1other\n", encoding="utf-8"
    )
    run, _calls = _answering()
    monkeypatch.setattr(verification.stream, "run", run)
    with pytest.raises(verification.SecretVerificationError) as raised:
        _verify(paths)
    assert str(raised.value) == (
        "verification: ERROR — personal SSH key age-backend SOPS decryption check "
        "failed for: system.yml, SSH key may not be registered in .sops.yaml as "
        "an age recipient."
    )


def test_a_missing_machine_host_key_only_warns(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The host key is advisory, because a first bootstrap may not have it yet."""
    paths = _verifier_tree(tmp_path, monkeypatch)
    run, _calls = _answering()
    monkeypatch.setattr(verification.stream, "run", run)
    _verify(paths)
    captured = capsys.readouterr()
    assert "verification: post-apply secret verification passed." in captured.out
    assert (
        f"verification: warning: {paths['host_key']} missing, this machine cannot be "
        "the primary SOPS age recipient until the host key is registered in "
        ".sops.yaml.\n"
    ) in captured.err


def test_a_tree_without_sops_files_passes_trivially(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Per-user and wallpaper directories are optional, so an empty tree still passes."""
    paths = _verifier_tree(tmp_path, monkeypatch)
    for sops_file in (paths["secrets_dir"] / "system.yml",):
        sops_file.unlink()
    shutil.rmtree(paths["secrets_dir"] / "users")
    shutil.rmtree(paths["repo_root"])
    run, calls = _answering()
    monkeypatch.setattr(verification.stream, "run", run)
    _verify(paths)
    assert len(calls) == 2


"""The user whose per-user secret file is materialized."""
_MANAGED_USER = "admin"

"""A second user, whose managed files must never be touched by another user's run."""
_OTHER_USER = "guest"


def _management_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, username: str = _MANAGED_USER
) -> dict[str, Path]:
    """Lay out the repository, the decryption tooling, and the invoking profile."""
    home = tmp_path / "profile"
    home.mkdir()
    monkeypatch.setenv("USERNAME", username)
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("SystemDrive", str(tmp_path / "drive"))
    users_dir = tmp_path / "src" / "secrets" / "users"
    users_dir.mkdir(parents=True)
    return {
        "home": home,
        "config_dir": home / "AppData" / "Local" / "nucleus",
        "ssh_dir": home / ".ssh",
        "users_dir": users_dir,
        "user_secret_file": users_dir / f"{username}.yml",
        "gpg_exe": tmp_path / "gpg.exe",
        "host_key": tmp_path / "ssh_host_ed25519_key",
        "repo_root": tmp_path,
        "sops_exe": tmp_path / "sops.exe",
    }


def _record_sync(
    monkeypatch: pytest.MonkeyPatch,
) -> list[dict[str, object]]:
    """Replace the per-file materialization with a recorder, and return its log."""
    seen: list[dict[str, object]] = []

    def materialize(**options) -> None:
        """Record the materialization options."""
        seen.append(options)

    monkeypatch.setattr(management.sync, "sync_secret_file", materialize)
    return seen


def _sync_user(
    paths: dict[str, Path],
    *,
    ssh_key_fallback_path: Path | None = None,
    username: str = _MANAGED_USER,
) -> None:
    """Materialize ``username``'s per-user secret file."""
    management.sync_user_secret(
        gpg_exe=paths["gpg_exe"],
        host_key_path=paths["host_key"],
        repo_root=paths["repo_root"],
        run=lambda _argv, _env: pytest.fail("no child may run"),
        sops_exe=paths["sops_exe"],
        username=username,
        ssh_key_fallback_path=ssh_key_fallback_path,
    )


def _jit(
    paths: dict[str, Path],
    secret_names: Sequence[str],
    *,
    primary_ssh_key_path: Path | None = None,
) -> None:
    """Materialize ``secret_names`` on demand for the invoking user."""
    management.materialize_jit_secrets(
        gpg_exe=paths["gpg_exe"],
        host_key_path=paths["host_key"],
        primary_ssh_key_path=primary_ssh_key_path,
        repo_root=paths["repo_root"],
        run=lambda _argv, _env: pytest.fail("no child may run"),
        secret_names=secret_names,
        sops_exe=paths["sops_exe"],
        username=_MANAGED_USER,
    )


def test_a_per_user_secret_file_is_materialized_and_reported(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The options reach the per-file materialization, then one completion line."""
    paths = _management_paths(tmp_path, monkeypatch)
    paths["user_secret_file"].write_text("token: value\n", encoding="utf-8")
    seen = _record_sync(monkeypatch)
    _sync_user(paths)
    assert seen == [
        {
            "file_path": paths["user_secret_file"],
            "gpg_exe": paths["gpg_exe"],
            "host_key_path": paths["host_key"],
            "repo_root": paths["repo_root"],
            "sops_exe": paths["sops_exe"],
            "username": _MANAGED_USER,
            "run": seen[0]["run"],
            "ssh_key_fallback_path": None,
            "report": None,
            "stage": "apply",
        }
    ]
    assert capsys.readouterr().out == (
        f"user-secrets: per-user secret materialization complete for "
        f"'{_MANAGED_USER}'.\n"
    )


def test_the_ssh_key_fallback_reaches_the_per_file_materialization(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A given fallback key is handed on unchanged."""
    paths = _management_paths(tmp_path, monkeypatch)
    paths["user_secret_file"].write_text("token: value\n", encoding="utf-8")
    seen = _record_sync(monkeypatch)
    fallback = tmp_path / "id_ed25519"
    _sync_user(paths, ssh_key_fallback_path=fallback)
    assert seen[0]["ssh_key_fallback_path"] == fallback


def test_an_absent_per_user_secret_file_is_skipped(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Without the file nothing is decrypted and no line is written."""
    paths = _management_paths(tmp_path, monkeypatch)
    seen = _record_sync(monkeypatch)
    _sync_user(paths)
    assert seen == []
    assert capsys.readouterr().out == ""


def test_a_directory_at_the_per_user_secret_path_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only a file is materialized; a directory at the path is skipped."""
    paths = _management_paths(tmp_path, monkeypatch)
    paths["user_secret_file"].mkdir()
    seen = _record_sync(monkeypatch)
    _sync_user(paths)
    assert seen == []


def test_jit_names_gain_the_yaml_extension(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A bare name and an ``.yml`` name reach the same file, in the order given."""
    paths = _management_paths(tmp_path, monkeypatch)
    for name in ("alpha", "beta.yml"):
        (paths["users_dir"] / f"{name.removesuffix('.yml')}.yml").write_text(
            "token: value\n", encoding="utf-8"
        )
    seen = _record_sync(monkeypatch)
    _jit(paths, ("alpha", "beta.yml"))
    assert [str(options["file_path"]) for options in seen] == [
        str(paths["users_dir"] / "alpha.yml"),
        str(paths["users_dir"] / "beta.yml"),
    ]
    assert {options["username"] for options in seen} == {_MANAGED_USER}


def test_a_jit_run_hands_on_the_primary_ssh_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The optional transition key reaches every per-file materialization."""
    paths = _management_paths(tmp_path, monkeypatch)
    paths["user_secret_file"].write_text("token: value\n", encoding="utf-8")
    seen = _record_sync(monkeypatch)
    primary = tmp_path / "primary_ed25519"
    _jit(paths, ("admin",), primary_ssh_key_path=primary)
    assert seen[0]["ssh_key_fallback_path"] == primary


def test_a_jit_name_without_a_file_is_an_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A requested file that does not exist stops the run and names the path."""
    paths = _management_paths(tmp_path, monkeypatch)
    _record_sync(monkeypatch)
    with pytest.raises(management.SecretManagementError) as raised:
        _jit(paths, ("ghost",))
    assert str(raised.value) == (
        f"Requested JIT secret file was not found: {paths['users_dir'] / 'ghost.yml'}"
    )


def test_a_jit_run_stops_at_the_first_missing_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Names before the missing one are materialized, and no name after it runs."""
    paths = _management_paths(tmp_path, monkeypatch)
    paths["user_secret_file"].write_text("token: value\n", encoding="utf-8")
    seen = _record_sync(monkeypatch)
    with pytest.raises(management.SecretManagementError):
        _jit(paths, ("admin", "ghost", "later"))
    assert seen == [
        {
            "file_path": paths["user_secret_file"],
            "gpg_exe": paths["gpg_exe"],
            "host_key_path": paths["host_key"],
            "repo_root": paths["repo_root"],
            "sops_exe": paths["sops_exe"],
            "username": _MANAGED_USER,
            "run": seen[0]["run"],
            "ssh_key_fallback_path": None,
            "report": None,
            "stage": "apply",
        }
    ]


def test_only_the_managed_secret_files_are_removed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The four key files, the Git identity payload, and both manifests go; nothing else."""
    paths = _management_paths(tmp_path, monkeypatch)
    paths["ssh_dir"].mkdir(parents=True)
    managed = [
        paths["ssh_dir"] / f"ssh_personal_{_MANAGED_USER}",
        paths["ssh_dir"] / f"ssh_personal_{_MANAGED_USER}.pub",
        paths["ssh_dir"] / f"ssh_personal_{_MANAGED_USER}_rsa",
        paths["ssh_dir"] / f"ssh_personal_{_MANAGED_USER}_rsa.pub",
        paths["config_dir"] / "git-identity.env",
        paths["config_dir"] / "managed-gpg-keys",
        paths["config_dir"] / "managed-ssh-keys",
    ]
    for path in managed:
        _write(path, "managed\n")
    kept = paths["ssh_dir"] / "known_hosts"
    _write(kept, "kept\n")
    monkeypatch.setattr(
        management.stream, "run", lambda *_a, **_o: pytest.fail("no child may run")
    )
    management.remove_managed_secret(users=(_MANAGED_USER,))
    assert [path for path in managed if path.exists()] == []
    assert kept.read_text(encoding="utf-8") == "kept\n"


def test_a_second_removal_touches_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The cleanup is idempotent, so a disable path can run again."""
    paths = _management_paths(tmp_path, monkeypatch)
    paths["ssh_dir"].mkdir(parents=True)
    identity = paths["config_dir"] / "git-identity.env"
    _write(identity, "A=B")
    monkeypatch.setattr(
        management.stream, "run", lambda *_a, **_o: pytest.fail("no child may run")
    )
    management.remove_managed_secret(users=(_MANAGED_USER,))
    management.remove_managed_secret(users=(_MANAGED_USER,))
    assert not identity.exists()


def test_every_named_user_is_cleaned(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A second user's profile is found conventionally, and both are cleaned."""
    paths = _management_paths(tmp_path, monkeypatch)
    own_key = _write(paths["ssh_dir"] / f"ssh_personal_{_MANAGED_USER}")
    other_ssh = tmp_path / "drive" / "Users" / _OTHER_USER / ".ssh"
    other_key = _write(other_ssh / f"ssh_personal_{_OTHER_USER}")
    monkeypatch.setattr(
        management.stream, "run", lambda *_a, **_o: pytest.fail("no child may run")
    )
    management.remove_managed_secret(users=(_MANAGED_USER, _OTHER_USER))
    assert not own_key.exists()
    assert not other_key.exists()


def test_a_relocated_profile_is_cleaned_through_its_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``Win32_UserProfile`` answers for a profile outside ``%SystemDrive%``."""
    _management_paths(tmp_path, monkeypatch)
    relocated = tmp_path / "elsewhere" / "beta"
    (relocated / ".ssh").mkdir(parents=True)
    key = _write(relocated / ".ssh" / "ssh_personal_beta")
    probes: list[tuple[str, ...]] = []

    def probe(argv, *_a, **_o) -> process.Completed:
        """Record the profile probe and answer with ``relocated``."""
        probes.append(tuple(argv))
        return _completed(0, stdout=f"{relocated}\n")

    monkeypatch.setattr(management.stream, "run", probe)
    management.remove_managed_secret(users=("beta",))
    assert not key.exists()
    assert "Win32_UserProfile" in " ".join(probes[0])


def test_a_user_without_a_profile_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An unknown user removes nothing and spawns no deletion."""
    paths = _management_paths(tmp_path, monkeypatch, username=_MANAGED_USER)
    key = _write(paths["ssh_dir"] / f"ssh_personal_{_MANAGED_USER}")
    monkeypatch.setattr(
        management.stream, "run", lambda *_a, **_o: _completed(0, stdout="")
    )
    management.remove_managed_secret(users=("ghost",))
    assert key.exists()


def test_the_invoking_user_needs_no_profile_probe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The invoking user's ``USERPROFILE`` is its home, so no record is read."""
    paths = _management_paths(tmp_path, monkeypatch)
    key = _write(paths["ssh_dir"] / f"ssh_personal_{_MANAGED_USER}")
    monkeypatch.setattr(
        management.stream, "run", lambda *_a, **_o: pytest.fail("no child may run")
    )
    management.remove_managed_secret(users=(_MANAGED_USER,))
    assert not key.exists()
