"""Pin the SSH Ed25519 to age recipient conversion."""

import os
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

from nucleus.core import process
from nucleus.core.jsonio import JSON
from nucleus_windows.secrets import decrypt, host_age_key, ssh_age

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
        f"ssh-ed25519 public key line; got '{got}'."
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

    monkeypatch.setattr(process, "run", run)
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
    monkeypatch.setattr(process, "run", lambda *_a, **_o: _completed(0))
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
        process,
        "run",
        lambda *_a, **_o: pytest.fail("no child may run"),
    )
    _register(paths)
    assert paths["sops_yaml_path"].read_text(encoding="utf-8") == _SOPS_YAML
    err = capsys.readouterr().err
    assert (
        f"sops: warning: {paths['host_key']} not found; "
        "skipping machine age key auto-registration."
    ) in err


def test_an_already_registered_key_skips_rewrapping(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """An idempotent second run inserts nothing and spawns no sops."""
    registered = _SOPS_YAML.replace("age1otherhostrecipient", _RECIPIENT)
    paths = _tree(tmp_path, sops_yaml=registered)
    monkeypatch.setattr(
        process, "run", lambda *_a, **_o: pytest.fail("no child may run")
    )
    _register(paths)
    assert paths["sops_yaml_path"].read_text(encoding="utf-8") == registered
    assert (
        "machine age key already registered in .sops.yaml; skipping auto-registration."
    ) in capsys.readouterr().out


def test_a_missing_marker_is_an_error(tmp_path: Path) -> None:
    """Without the marker the key has no insertion point, so the run stops."""
    paths = _tree(tmp_path, sops_yaml="keys:\n  - &personal age1personal\n")
    with pytest.raises(host_age_key.HostAgeKeyError) as raised:
        _register(paths)
    assert str(raised.value) == (
        "sops: ERROR — .sops.yaml marker comment not found; "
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
        "sops: ERROR — failed to insert machine age key into .sops.yaml; "
        "verify the marker comment is present and the file encoding is UTF-8."
    )


def test_a_failed_rewrap_reports_sops_output(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """sops stderr is surfaced so a missing GPG key is diagnosable."""
    paths = _tree(tmp_path)
    monkeypatch.setattr(
        process, "run", lambda *_a, **_o: _completed(2, "", "no identity matched\n")
    )
    with pytest.raises(host_age_key.HostAgeKeyError) as raised:
        _register(paths)
    secret = paths["secrets_dir"] / "users" / "default.yml"
    assert str(raised.value) == (
        f"sops: ERROR — sops updatekeys failed for {secret}.  "
        "Ensure the primary GPG key is imported first: gpg --import <backup-key-file>"
    )
    assert "sops: error: no identity matched" in capsys.readouterr().err


def test_no_files_to_rewrap_spawns_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Trailing directories are optional, so an empty tree registers and stops."""
    paths = _tree(tmp_path)
    (paths["secrets_dir"] / "users" / "default.yml").unlink()
    paths["blob"].unlink()
    monkeypatch.setattr(
        process, "run", lambda *_a, **_o: pytest.fail("no child may run")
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
_DATA: JSON = {"token": "value"}


def _runner(
    succeeds: str, *, gpg_record: str = _GPG_SECRET
) -> tuple[decrypt.Runner, list[tuple[tuple[str, ...], dict[str, str]]]]:
    """Return a runner succeeding only for ``succeeds`` and its sops attempt log."""
    attempts: list[tuple[tuple[str, ...], dict[str, str]]] = []

    def run(argv, env) -> process.Completed:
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

"""The payload a successful sops run prints, and the data it parses to."""
_PAYLOAD = '{"token": "value"}'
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
    """A directory at the age key path is not a key, as ``-PathType Leaf`` required."""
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


def test_an_exhausted_chain_raises_the_original_message(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Exhaustion reports every identity the original named, in its wording."""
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
    """The blob failure names itself a blob, as the original's message did."""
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

    monkeypatch.setattr(decrypt.process, "run", probe)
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
        decrypt.process,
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
        decrypt.process, "run", lambda *_a, **_o: _completed(0, stdout="")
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
