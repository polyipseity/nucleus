"""Tests for ``list``: the profile table, one profile, and the JSON documents."""

from collections.abc import Callable
from pathlib import Path

import pytest

"""Public API of this test module (empty)."""
__all__ = ()


def test_the_table_names_every_profile(
    invoke: Callable[[list[str]], int], capsys: pytest.CaptureFixture[str]
) -> None:
    """The default listing joins each profile's models on one row."""
    assert invoke(["list"]) == 0
    assert capsys.readouterr().out == (
        "Profile      Models\n"
        "------------------------------------------------------------\n"
        "MacBook      devstral-small-2:24b, qwen2.5:1.5b\n"
        "NixOS        qwen2.5:1.5b\n"
        "Windows      qwen2.5:1.5b\n"
    )


def test_one_profile_lists_its_models(
    invoke: Callable[[list[str]], int], capsys: pytest.CaptureFixture[str]
) -> None:
    """``--profile`` prints a heading and one model per line."""
    assert invoke(["list", "--profile", "MacBook"]) == 0
    assert capsys.readouterr().out == (
        "Profile: MacBook\n"
        "--------------------------------------------------\n"
        "  devstral-small-2:24b\n"
        "  qwen2.5:1.5b\n"
    )


def test_the_ai_profile_alias_filters_the_same_way(
    invoke: Callable[[list[str]], int], capsys: pytest.CaptureFixture[str]
) -> None:
    """``--ai-profile`` is the documented alias for ``--profile``."""
    assert invoke(["list", "--ai-profile", "NixOS"]) == 0
    assert "Profile: NixOS\n" in capsys.readouterr().out


def test_the_json_document_names_every_profile(
    invoke: Callable[[list[str]], int], capsys: pytest.CaptureFixture[str]
) -> None:
    """``--json`` prints one compact document with every profile."""
    assert invoke(["list", "--json"]) == 0
    assert capsys.readouterr().out == (
        '{"profiles":[{"profile":"MacBook","models":["devstral-small-2:24b",'
        '"qwen2.5:1.5b"]},{"profile":"NixOS","models":["qwen2.5:1.5b"]},'
        '{"profile":"Windows","models":["qwen2.5:1.5b"]}]}\n'
    )


def test_the_json_document_of_one_profile(
    invoke: Callable[[list[str]], int], capsys: pytest.CaptureFixture[str]
) -> None:
    """``--profile`` with ``--json`` prints only that profile."""
    assert invoke(["list", "--profile", "MacBook", "--json"]) == 0
    assert capsys.readouterr().out == (
        '{"profile":"MacBook","models":["devstral-small-2:24b","qwen2.5:1.5b"]}\n'
    )


def test_an_unknown_profile_is_null_in_json(
    invoke: Callable[[list[str]], int], capsys: pytest.CaptureFixture[str]
) -> None:
    """The shell's JSON branch printed the missing profile as null."""
    assert invoke(["list", "--profile", "Bogus", "--json"]) == 0
    assert capsys.readouterr().out == '{"profile":"Bogus","models":null}\n'


def test_an_unknown_profile_is_an_error_in_text(
    invoke: Callable[[list[str]], int], capsys: pytest.CaptureFixture[str]
) -> None:
    """The shell's text branch failed on the same selection."""
    assert invoke(["list", "--profile", "Bogus"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == (
        "ai: error: profile 'Bogus' is not declared in the manifest\n"
    )


def test_a_missing_manifest_is_an_error(
    invoke: Callable[[list[str]], int],
    capsys: pytest.CaptureFixture[str],
    checkout: Path,
) -> None:
    """A checkout without the catalog names the path it looked for."""
    (checkout / "src/modules/configs/ollama/models.json").unlink()
    assert invoke(["list"]) == 1
    expected = (
        f"ai: error: models manifest not found at "
        f"{checkout / 'src/modules/configs/ollama/models.json'}\n"
    )
    assert capsys.readouterr().err == expected


def test_a_missing_registry_does_not_block_the_listing(
    invoke: Callable[[list[str]], int],
    capsys: pytest.CaptureFixture[str],
    checkout: Path,
) -> None:
    """The listing reads only the catalog, so a checkout without the registry still lists."""
    (checkout / "src/modules/services.json").unlink()
    assert invoke(["list", "--profile", "NixOS"]) == 0
    assert capsys.readouterr().out == (
        "Profile: NixOS\n"
        "--------------------------------------------------\n"
        "  qwen2.5:1.5b\n"
    )
