"""Pin the SSH Ed25519 to age recipient conversion."""

import pytest

from nucleus_windows.secrets import ssh_age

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
