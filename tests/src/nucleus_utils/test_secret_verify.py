"""Pin the secret verification's probe, recipient, and artefact checks.

The SSH private-key probe exists because an unparsable key makes ssh report
"invalid format" and fall back to no authentication, which a running agent hides
by answering first. Validity is the whole contract: a passphrase-protected key is
a valid key, so it passes.
"""

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from nucleus.core import sops
from nucleus_utils import secret_verify
from tests.src.nucleus_utils.support import invoke_utils

"""Public API of this test module (empty)."""
__all__ = ()

"""The verification verb is the POSIX activation path, and its probes are shell stubs.

WHY: it reads the keyring through ``gpg``, ``ssh-to-age``, and ``ssh-keygen``, and
the suite stubs the first two as POSIX shell scripts. Windows verifies through
``nucleus_windows.secrets.verification`` instead.
"""
pytestmark = pytest.mark.skipif(
    sys.platform == "win32",
    reason="the secrets verbs run from POSIX activation",
)


@pytest.fixture(autouse=True)
def _registered_machine_age_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Stand in for the machine age key activation derives from the host SSH key.

    WHY: the verb warns when that file is missing, and a bare runner has no SYSTEM
    root to hold it, so a test that asserts on stderr read the warning instead of
    its subject. ``NUCLEUS_MACHINE_AGE_KEY_FILE`` is the override the verb
    documents; ``test_a_missing_machine_age_key_only_warns`` replaces the resolver
    itself, so it still sees the key absent.
    """
    key = tmp_path / "machine-age-key.txt"
    key.touch()
    monkeypatch.setenv("NUCLEUS_MACHINE_AGE_KEY_FILE", str(key))


"""The ssh-keygen the probe checks with; a host without one fails the suite."""
_SSH_KEYGEN = shutil.which("ssh-keygen")

"""The managed key fingerprint the GPG stub lists."""
_MANAGED_FINGERPRINT = "DEADBEEF"

"""The 40-hex SOPS recipient the GPG stub also lists."""
_SOPS_FINGERPRINT = "A" * 40

"""The age recipient the ssh-to-age stub derives."""
_AGE_RECIPIENT = "age1nucleustest"

"""The SOPS file body that names both recipients."""
_SOPS_BODY = f"SECRET[age]: {_AGE_RECIPIENT}\n    fp: {_SOPS_FINGERPRINT}\n"


def _stub(directory: Path, name: str, body: str) -> Path:
    """Write an executable shell stub named ``name`` and return its path."""
    path = directory / name
    path.write_text(f"#!/bin/sh\n{body}\n")
    path.chmod(0o755)
    return path


def _fixture(tmp_path: Path) -> dict[str, Path]:
    """Build the fixture tree keyed by its artefact names."""
    binary = tmp_path / "bin"
    binary.mkdir()
    _stub(
        binary,
        "gpg",
        f'echo "sec:u:1:{_MANAGED_FINGERPRINT}"\n'
        f'echo "sec:u:1:{_SOPS_FINGERPRINT}"\n'
        'echo "sec:u:1:${GNUPGHOME}"',
    )
    _stub(binary, "ssh-to-age", f"echo {_AGE_RECIPIENT}")
    gnupg = tmp_path / "gnupg"
    gnupg.mkdir()
    artifacts = {
        "gpg": binary / "gpg",
        "ssh_to_age": binary / "ssh-to-age",
        "gnupg_home": gnupg,
        "managed_gpg_keys": tmp_path / "managed-gpg-keys",
        "git_identity": tmp_path / "git-identity",
        "ssh_public_key": tmp_path / "ssh_personal.pub",
        "managed_ssh_keys": tmp_path / "managed-ssh-keys",
        "managed_ssh_key_paths": tmp_path / "managed-ssh-key-paths",
        "sops_file": tmp_path / "secret.yml",
    }
    artifacts["managed_gpg_keys"].write_text(f"{_MANAGED_FINGERPRINT}\n")
    artifacts["git_identity"].write_text("git identity\n")
    artifacts["ssh_public_key"].write_text(
        "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIEXAMPLE fixture\n"
    )
    artifacts["managed_ssh_keys"].write_text("adopted\n")
    artifacts["managed_ssh_key_paths"].write_text("")
    artifacts["sops_file"].write_text(_SOPS_BODY)
    return artifacts


def _arguments(
    artifacts: dict[str, Path], private_key: Path, *, ssh_keygen: str
) -> tuple[str, ...]:
    """Return the verify argv for one fixture and private key."""
    documents = [
        {"path": str(artifacts["sops_file"]), "displayName": "secret.yml"},
    ]
    return (
        "--gpg",
        str(artifacts["gpg"]),
        "--ssh-to-age",
        str(artifacts["ssh_to_age"]),
        "--ssh-keygen",
        ssh_keygen,
        "--gnupg-home",
        str(artifacts["gnupg_home"]),
        "--sops-files",
        json.dumps(documents),
        "--git-identity",
        str(artifacts["git_identity"]),
        "--ssh-private-key",
        str(private_key),
        "--ssh-public-key",
        str(artifacts["ssh_public_key"]),
        "--managed-gpg-keys",
        str(artifacts["managed_gpg_keys"]),
        "--managed-ssh-key-paths",
        str(artifacts["managed_ssh_key_paths"]),
        "--managed-ssh-keys",
        str(artifacts["managed_ssh_keys"]),
    )


def _ssh_keygen() -> str:
    """Return the ssh-keygen path, failing the suite when the host has none."""
    if _SSH_KEYGEN is None:
        pytest.fail("ssh-keygen is required to materialize fixture keys")
    return _SSH_KEYGEN


def _key(path: Path, kind: str) -> Path:
    """Materialize ``kind`` at ``path`` and return it.

    ``truncated`` keeps the PEM header and cuts the first base64 line, so only
    the ``ssh-keygen -l`` check can reject it. ``public`` stands a bare public
    key where a private key belongs, which only the header check rejects.
    """
    if kind == "absent":
        return path
    ssh_keygen = _ssh_keygen()
    if kind == "generated":
        subprocess.run(
            (ssh_keygen, "-q", "-t", "ed25519", "-N", "", "-f", str(path)),
            check=True,
            capture_output=True,
        )
    elif kind == "protected":
        subprocess.run(
            (ssh_keygen, "-q", "-t", "ed25519", "-N", "sekrit", "-f", str(path)),
            check=True,
            capture_output=True,
        )
    elif kind == "public":
        _key(path, "generated")
        public = subprocess.run(
            (ssh_keygen, "-y", "-f", str(path)),
            check=True,
            capture_output=True,
            text=True,
        ).stdout
        path.write_text(public)
    elif kind == "truncated":
        _key(path, "generated")
        lines = path.read_bytes().splitlines()
        path.write_bytes(lines[0] + b"\n" + lines[1][:40] + b"\n")
        path.chmod(0o600)
    elif kind == "garbage":
        path.write_text("this is not a private key\n")
        path.chmod(0o600)
    else:
        raise ValueError(f"unknown fixture kind: {kind}")
    return path


def _run(artifacts: dict[str, Path], private_key: Path, *, ssh_keygen: str) -> int:
    """Run the verify verb over one fixture."""
    return invoke_utils(
        secret_verify, _arguments(artifacts, private_key, ssh_keygen=ssh_keygen)
    )


@pytest.mark.parametrize("kind", ("generated", "protected"))
def test_a_valid_private_key_passes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], kind: str
) -> None:
    """A readable key and a passphrase-protected key are both valid keys."""
    artifacts = _fixture(tmp_path)
    private_key = _key(tmp_path / "ssh_personal_test", kind)
    artifacts["managed_ssh_key_paths"].write_text(f"{private_key}\n")
    assert _run(artifacts, private_key, ssh_keygen=_ssh_keygen()) == 0
    assert "ERROR" not in capsys.readouterr().err


def test_an_unparsable_private_key_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A file that is not a private key is rejected by the header check."""
    artifacts = _fixture(tmp_path)
    private_key = _key(tmp_path / "ssh_personal_test", "garbage")
    artifacts["managed_ssh_key_paths"].write_text(f"{private_key}\n")
    assert _run(artifacts, private_key, ssh_keygen=_ssh_keygen()) == 1
    assert "no private-key PEM header" in capsys.readouterr().err


def test_a_truncated_private_key_body_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A correct header over a cut body is rejected only by ssh-keygen."""
    artifacts = _fixture(tmp_path)
    private_key = _key(tmp_path / "ssh_personal_test", "truncated")
    artifacts["managed_ssh_key_paths"].write_text(f"{private_key}\n")
    assert _run(artifacts, private_key, ssh_keygen=_ssh_keygen()) == 1
    assert "ssh-keygen -l could not read it" in capsys.readouterr().err


def test_a_public_key_in_place_of_a_private_key_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A bare public key fingerprints happily, so only the header check rejects it."""
    artifacts = _fixture(tmp_path)
    private_key = _key(tmp_path / "ssh_personal_test", "public")
    artifacts["managed_ssh_key_paths"].write_text(f"{private_key}\n")
    assert _run(artifacts, private_key, ssh_keygen=_ssh_keygen()) == 1
    assert "no private-key PEM header" in capsys.readouterr().err


def test_an_absent_private_key_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A managed key the manifest names but nothing wrote is a failure."""
    artifacts = _fixture(tmp_path)
    private_key = _key(tmp_path / "ssh_personal_test", "absent")
    artifacts["managed_ssh_key_paths"].write_text(f"{private_key}\n")
    assert _run(artifacts, private_key, ssh_keygen=_ssh_keygen()) == 1
    assert "missing or empty" in capsys.readouterr().err


def test_a_public_sibling_cannot_mask_a_broken_private_key(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The probe runs through a symlink, so no sibling .pub can answer for the key."""
    artifacts = _fixture(tmp_path)
    private_key = _key(tmp_path / "ssh_personal_test", "truncated")
    other = _key(tmp_path / "other", "generated")
    Path(f"{private_key}.pub").write_text(Path(f"{other}.pub").read_text())
    artifacts["managed_ssh_key_paths"].write_text(f"{private_key}\n")
    assert _run(artifacts, private_key, ssh_keygen=_ssh_keygen()) == 1
    assert "not a valid OpenSSH private key" in capsys.readouterr().err


def test_a_missing_artefact_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Every materialized artefact is required to exist and hold content."""
    artifacts = _fixture(tmp_path)
    private_key = _key(tmp_path / "ssh_personal_test", "generated")
    artifacts["managed_ssh_key_paths"].write_text(f"{private_key}\n")
    artifacts["managed_gpg_keys"].write_text("")
    assert _run(artifacts, private_key, ssh_keygen=_ssh_keygen()) == 1
    assert "managed secret artefact missing or empty at" in capsys.readouterr().err


def test_a_gpg_recipient_missing_from_the_keyring_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A SOPS file naming a key this keyring lacks cannot be decrypted here."""
    artifacts = _fixture(tmp_path)
    private_key = _key(tmp_path / "ssh_personal_test", "generated")
    artifacts["managed_ssh_key_paths"].write_text(f"{private_key}\n")
    artifacts["sops_file"].write_text(
        f"SECRET[age]: {_AGE_RECIPIENT}\n    fp: {'B' * 40}\n"
    )
    assert _run(artifacts, private_key, ssh_keygen=_ssh_keygen()) == 1
    assert "secret.yml" in capsys.readouterr().err


def test_an_ssh_age_recipient_missing_from_the_sops_file_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A SOPS file that does not name this host's age recipient is reported."""
    artifacts = _fixture(tmp_path)
    private_key = _key(tmp_path / "ssh_personal_test", "generated")
    artifacts["managed_ssh_key_paths"].write_text(f"{private_key}\n")
    artifacts["sops_file"].write_text(
        f"SECRET[age]: age1someoneelse\n    fp: {_SOPS_FINGERPRINT}\n"
    )
    assert _run(artifacts, private_key, ssh_keygen=_ssh_keygen()) == 1
    assert "secret.yml" in capsys.readouterr().err


def test_the_gpg_check_reads_the_requested_keyring(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The keyring the caller passes decides which secret keys the check sees."""
    artifacts = _fixture(tmp_path)
    private_key = _key(tmp_path / "ssh_personal_test", "generated")
    artifacts["managed_ssh_key_paths"].write_text(f"{private_key}\n")
    artifacts["managed_gpg_keys"].write_text(f"{artifacts['gnupg_home']}\n")
    assert _run(artifacts, private_key, ssh_keygen=_ssh_keygen()) == 0
    assert capsys.readouterr().err == ""


def test_a_missing_machine_age_key_only_warns(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Bootstrap registers the machine key later, so its absence is not a failure."""
    artifacts = _fixture(tmp_path)
    private_key = _key(tmp_path / "ssh_personal_test", "generated")
    artifacts["managed_ssh_key_paths"].write_text(f"{private_key}\n")
    absent = tmp_path / "machine.txt"
    monkeypatch.setattr(sops, "default_machine_age_key_path", lambda: absent)
    assert _run(artifacts, private_key, ssh_keygen=_ssh_keygen()) == 0
    assert (
        "missing; this machine cannot be a SOPS age device" in capsys.readouterr().err
    )


def test_an_unknown_option_is_rejected(capsys: pytest.CaptureFixture[str]) -> None:
    """A misspelled option is reported instead of ignored."""
    assert invoke_utils(secret_verify, ("--nope", "value")) == 2
    assert "unknown option '--nope'" in capsys.readouterr().err
