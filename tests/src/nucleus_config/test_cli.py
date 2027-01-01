"""Tests for the config dispatcher: subcommands, flags, output, and exit codes."""

import json
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

from nucleus import Invocation
from nucleus.core.cli import render_help
from nucleus.core.jsonio import JSON
from nucleus_config import cli, defaults, store

"""Public API of this test module (empty)."""
__all__ = ()

"""POSIX permission bits do not exist on Windows, where ``st_mode`` is synthetic."""
_requires_posix_modes = pytest.mark.skipif(
    sys.platform == "win32", reason="POSIX permission bits do not exist on Windows"
)

"""The flat document a host with no config file lists."""
LIST_TEXT = (
    "applyHistoryLimit=256\n"
    "camilladsp.enable=true\n"
    "camilladsp.heartbeat=true\n"
    "harness-approval.enable=true\n"
    'harness-approval.sources=["prompt","hermes"]\n'
    "harness-approval.timeout-seconds.hermes=300\n"
    "harness-approval.timeout-seconds.prompt=600\n"
    "harness-drive.enable=true\n"
    "harness-notify.enable=true\n"
    'harness-notify.channels=["telegram","ntfy","discord"]\n'
    "harness-notify.max-chars=1200\n"
    "sandbox-context.inject-on-change=true\n"
)

"""The dotted-key object ``list --json`` prints, with its extra blank line."""
LIST_JSON = (
    '{"applyHistoryLimit":256,"camilladsp.enable":true,'
    '"camilladsp.heartbeat":true,'
    '"harness-approval.enable":true,'
    '"harness-approval.sources":["prompt","hermes"],'
    '"harness-approval.timeout-seconds.hermes":300,'
    '"harness-approval.timeout-seconds.prompt":600,'
    '"harness-drive.enable":true,"harness-notify.enable":true,'
    '"harness-notify.channels":["telegram","ntfy","discord"],'
    '"harness-notify.max-chars":1200,'
    '"sandbox-context.inject-on-change":true}\n\n'
)


def _invoke(args: list[str]) -> int:
    """Run ``nucleus config`` with ``args`` after the command name."""
    return cli.main(Invocation("config", tuple(args), frozenset(), {}))


def test_config_path_sits_under_the_users_home(
    tmp_path: Path, real_config_path: Callable[[], Path]
) -> None:
    """The canonical path is ``$HOME/.local/state/nucleus/config.json``."""
    assert real_config_path() == tmp_path / "home" / ".local/state/nucleus/config.json"


def _write(config_file: Path, document: str) -> None:
    """Create the temporary configuration file with ``document``."""
    config_file.parent.mkdir(parents=True, exist_ok=True)
    config_file.write_text(document, encoding="utf-8")


@pytest.mark.parametrize("token", ("-h", "--help"))
def test_help_prints_the_usage(capsys: pytest.CaptureFixture[str], token: str) -> None:
    """Both help spellings print the usage and exit 0."""
    assert _invoke([token]) == 0
    assert capsys.readouterr().out == render_help(cli.COMMAND_SPEC)


def test_unknown_command_prints_one_error(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A word outside the subcommand set writes one error line and exits 2."""
    assert _invoke(["bogus"]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("config: error: unknown command 'bogus'\n")


def test_missing_command_names_the_empty_word(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A bare invocation prints the shared help."""
    assert _invoke([]) == 0
    assert capsys.readouterr().out == render_help(cli.COMMAND_SPEC)


def test_get_prints_the_declared_fallback_verbatim(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """With no file, the whole-document dump is the fallback text, not a re-render."""
    assert _invoke(["get"]) == 0
    assert capsys.readouterr().out == defaults.TEXT + "\n"


def test_get_prints_one_scalar(capsys: pytest.CaptureFixture[str]) -> None:
    """A dotted path prints the scalar alone."""
    assert _invoke(["get", "harness-approval.timeout-seconds.prompt"]) == 0
    assert capsys.readouterr().out == "600\n"


def test_get_prints_a_false_boolean(
    capsys: pytest.CaptureFixture[str], config_file: Path
) -> None:
    """A false value prints as false instead of looking like a missing key."""
    _write(config_file, '{"harness-notify":{"enable":false}}')
    assert _invoke(["get", "harness-notify.enable"]) == 0
    assert capsys.readouterr().out == "false\n"


def test_get_prints_a_present_null(
    capsys: pytest.CaptureFixture[str], config_file: Path
) -> None:
    """A key that exists with null prints null and exits 0."""
    _write(config_file, '{"no-such-section":{"flag":null}}')
    assert _invoke(["get", "no-such-section.flag"]) == 0
    assert capsys.readouterr().out == "null\n"


def test_get_unknown_key_exits_one_with_no_output(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An absent path exits 1 with no output."""
    assert _invoke(["get", "no-such-section.no-such-key"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""


def test_get_rejects_a_second_key(capsys: pytest.CaptureFixture[str]) -> None:
    """A second word is refused instead of silently ignored."""
    assert _invoke(["get", "camilladsp.enable", "ignored"]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("config: error: unexpected argument 'ignored'\n")


def test_get_prints_a_section_as_indented_json(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A section is printed the way ``jq -r`` printed it."""
    assert _invoke(["get", "harness-approval"]) == 0
    assert capsys.readouterr().out == (
        "{\n"
        '  "enable": true,\n'
        '  "sources": [\n'
        '    "prompt",\n'
        '    "hermes"\n'
        "  ],\n"
        '  "timeout-seconds": {\n'
        '    "hermes": 300,\n'
        '    "prompt": 600\n'
        "  }\n"
        "}\n"
    )


def test_get_merges_the_user_file_over_the_defaults(
    capsys: pytest.CaptureFixture[str], config_file: Path
) -> None:
    """A user section keeps the default members it does not override."""
    _write(config_file, '{"camilladsp":{"heartbeat":false}}')
    assert _invoke(["get", "camilladsp"]) == 0
    assert capsys.readouterr().out == (
        '{\n  "enable": true,\n  "heartbeat": false\n}\n'
    )


def test_get_with_no_arguments_merges_and_sorts(
    capsys: pytest.CaptureFixture[str], config_file: Path
) -> None:
    """A document read from a file prints sorted, with arrays reformatted."""
    _write(config_file, '{"camilladsp":{"heartbeat":false}}')
    assert _invoke(["get"]) == 0
    out = capsys.readouterr().out
    assert out.startswith('{\n  "applyHistoryLimit": 256,\n  "camilladsp": {\n')
    assert out.index('"applyHistoryLimit"') < out.index('"camilladsp"')
    assert out.index('"camilladsp"') < out.index('"harness-approval"')
    assert '    "channels": [\n      "telegram",\n      "ntfy",\n' in out
    assert '"heartbeat": false' in out
    assert out.endswith("}\n")


@pytest.mark.parametrize("args", (["set"], ["set", "only-a-key"]))
def test_set_requires_a_key_and_a_value(
    capsys: pytest.CaptureFixture[str], args: list[str]
) -> None:
    """Fewer than two words writes one error line and exits 2."""
    assert _invoke(args) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("config: error: missing required argument")


def test_set_stores_a_boolean_not_the_string(
    capsys: pytest.CaptureFixture[str], config_file: Path
) -> None:
    """``set ... false`` stores a JSON boolean, which ``get`` prints unquoted."""
    assert _invoke(["set", "harness-notify.enable", "false"]) == 0
    assert json.loads(config_file.read_text(encoding="utf-8")) == {
        "harness-notify": {"enable": False}
    }
    assert capsys.readouterr().out == ""
    assert _invoke(["get", "harness-notify.enable"]) == 0
    assert capsys.readouterr().out == "false\n"


def test_set_stores_the_approval_enable_switch(
    capsys: pytest.CaptureFixture[str], config_file: Path
) -> None:
    """The approval gate can be disabled independently of notifications."""
    assert _invoke(["get", "harness-approval.enable"]) == 0
    assert capsys.readouterr().out == "true\n"
    assert _invoke(["set", "harness-approval.enable", "false"]) == 0
    assert json.loads(config_file.read_text(encoding="utf-8")) == {
        "harness-approval": {"enable": False}
    }
    assert _invoke(["get", "harness-approval.enable"]) == 0
    assert capsys.readouterr().out == "false\n"


def test_set_stores_a_json_array(
    capsys: pytest.CaptureFixture[str], config_file: Path
) -> None:
    """A JSON array value round-trips as an array."""
    assert _invoke(["set", "harness-notify.channels", '["ntfy"]']) == 0
    assert _invoke(["get", "harness-notify.channels"]) == 0
    assert capsys.readouterr().out == '[\n  "ntfy"\n]\n'


def test_set_stores_a_bare_word_as_a_string(config_file: Path) -> None:
    """A value that does not parse as JSON is stored as the raw string."""
    assert _invoke(["set", "camilladsp.heartbeat", "yes"]) == 0
    assert json.loads(config_file.read_text(encoding="utf-8")) == {
        "camilladsp": {"heartbeat": "yes"}
    }


def test_set_with_an_empty_key_replaces_the_document(
    capsys: pytest.CaptureFixture[str], config_file: Path
) -> None:
    """An empty key is no path at all, so the value becomes the whole document."""
    _write(config_file, "{}")
    assert _invoke(["set", "", "v"]) == 0
    assert config_file.read_text(encoding="utf-8") == '"v"\n'
    assert _invoke(["get", ""]) == 0
    # WHY unquoted: `jq -r` prints a string document raw, without its quotes.
    assert capsys.readouterr().out == "v\n"


def test_set_joins_the_remaining_words(config_file: Path) -> None:
    """Words after the key join with one space."""
    assert _invoke(["set", "harness-notify.max-chars", "hello", "world"]) == 0
    assert json.loads(config_file.read_text(encoding="utf-8")) == {
        "harness-notify": {"max-chars": "hello world"}
    }


def test_set_null_restores_the_default(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A null override means unset, so the shipped value shows through again."""
    assert _invoke(["set", "harness-approval.timeout-seconds.hermes", "30"]) == 0
    assert _invoke(["set", "harness-approval.timeout-seconds.hermes", "null"]) == 0
    assert _invoke(["get", "harness-approval.timeout-seconds.hermes"]) == 0
    assert capsys.readouterr().out == "300\n"


def test_set_creates_missing_intermediate_objects(config_file: Path) -> None:
    """A nested path below absent keys creates the objects it needs."""
    assert _invoke(["set", "deep.a.b", "1"]) == 0
    assert json.loads(config_file.read_text(encoding="utf-8")) == {
        "deep": {"a": {"b": 1}}
    }


def test_set_refuses_a_scalar_intermediate(
    capsys: pytest.CaptureFixture[str], config_file: Path
) -> None:
    """A path below a scalar fails without touching the file."""
    _write(config_file, '{"a":1}')
    assert _invoke(["set", "a.b", "2"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert (
        captured.err
        == "config: error: a.b: cannot set below 'a', which holds a number\n"
    )
    assert config_file.read_text(encoding="utf-8") == '{"a":1}'


def test_set_refuses_a_read_only_file(
    capsys: pytest.CaptureFixture[str], config_file: Path
) -> None:
    """A read-only file is reported, and its contents stay as they were."""
    _write(config_file, "{}")
    config_file.chmod(0o444)
    assert _invoke(["set", "k", "1"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.endswith(
        "is read-only, refusing to overwrite a deployed file\n"
    )
    assert config_file.read_text(encoding="utf-8") == "{}"


def test_set_writes_through_a_deployment_symlink(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Writing a symlinked config replaces its target and keeps the link."""
    target = tmp_path / "deployed.json"
    target.write_text("{}", encoding="utf-8")
    link = tmp_path / "config.json"
    link.symlink_to(target)
    monkeypatch.setattr(store, "config_path", lambda: link)
    assert _invoke(["set", "k", "1"]) == 0
    assert link.is_symlink()
    assert json.loads(target.read_text(encoding="utf-8")) == {"k": 1}


def test_set_reports_a_write_failure(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failing write exits 1 instead of reporting the value as stored."""

    def _fail(_path: Path, _text: str) -> None:
        """Refuse the write the way a full disk would."""
        raise OSError("disk full")

    monkeypatch.setattr(store.fs, "write_text_atomic", _fail)
    assert _invoke(["set", "k", "1"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("config: error: cannot write ")
    assert captured.err.endswith(": disk full\n")


def test_invalid_json_names_the_file(
    capsys: pytest.CaptureFixture[str], config_file: Path
) -> None:
    """A malformed file fails with one line naming it and exits 1."""
    _write(config_file, "{")
    assert _invoke(["get"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith(f"config: error: {config_file}: invalid JSON: ")


@pytest.mark.parametrize(
    ("document", "shape"),
    (
        ("[]", "an array"),
        ("1", "a number"),
        ("true", "a boolean"),
        ('"x"', "a string"),
        ("null", "null"),
    ),
)
def test_set_refuses_a_non_object_document(
    capsys: pytest.CaptureFixture[str],
    config_file: Path,
    document: str,
    shape: str,
) -> None:
    """A document that is not an object cannot take a key, and stays untouched."""
    _write(config_file, document)
    assert _invoke(["set", "k", "1"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == (
        f"config: error: {config_file}: expected a JSON object, found {shape}\n"
    )
    assert config_file.read_text(encoding="utf-8") == document


@_requires_posix_modes
def test_get_reports_an_unreadable_file(
    capsys: pytest.CaptureFixture[str], config_file: Path
) -> None:
    """A file the process cannot read fails with one line naming it."""
    _write(config_file, "{}")
    config_file.chmod(0o000)
    assert _invoke(["get"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith(f"config: error: cannot read {config_file}: ")
    config_file.chmod(0o644)


@_requires_posix_modes
def test_unsearchable_parent_fails_instead_of_reading_defaults(
    capsys: pytest.CaptureFixture[str], config_file: Path
) -> None:
    """A config that cannot be stat'ed is an error, and no read or write replaces it."""
    _write(config_file, '{"k":"kept"}')
    parent = config_file.parent
    parent.chmod(0o000)
    try:
        assert _invoke(["get", "k"]) == 1
        get_err = capsys.readouterr().err
        assert _invoke(["set", "k", "lost"]) == 1
        set_err = capsys.readouterr().err
    finally:
        parent.chmod(0o755)
    assert get_err.startswith("config: error: cannot stat ")
    assert set_err.startswith("config: error: cannot stat ")
    assert config_file.read_text(encoding="utf-8") == '{"k":"kept"}'


def test_dangling_symlink_fails_instead_of_reading_defaults(
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A link with no target is present but unreadable, so nothing creates the target."""
    link = tmp_path / "config.json"
    target = tmp_path / "missing.json"
    link.symlink_to(target)
    monkeypatch.setattr(store, "config_path", lambda: link)
    assert _invoke(["get", "k"]) == 1
    get_err = capsys.readouterr().err
    assert _invoke(["set", "k", "1"]) == 1
    set_err = capsys.readouterr().err
    # WHY the empty key too: that path writes without reading a key, so it must
    # still refuse before it reaches the write.
    assert _invoke(["set", "", "v"]) == 1
    empty_err = capsys.readouterr().err
    for line in (get_err, set_err, empty_err):
        assert line.startswith(f"config: error: cannot read {link}: ")
    assert link.is_symlink()
    assert not target.exists()


def test_malformed_defaults_surface_as_one_error_line(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A broken declaration writes one F1 line instead of a traceback."""

    def _stray(_text: str, *, source: str) -> JSON:
        """Return a value the declaration must never hold."""
        del source
        return list[JSON]()

    monkeypatch.setattr(defaults.jsonio, "loads", _stray)
    # WHY a key and not the bare dump: with no file, `get` prints the declared
    # TEXT without parsing it, so only a merged read reaches the declaration.
    assert _invoke(["get", "camilladsp.enable"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == (
        "config: error: nucleus_config.defaults.TEXT is not a JSON object, found list\n"
    )


def test_list_prints_flat_key_value_pairs(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The no-file list prints compact values in the documented line order."""
    assert _invoke(["list"]) == 0
    assert capsys.readouterr().out == LIST_TEXT


def test_list_json_prints_the_dotted_key_object(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``--json`` prints one compact object followed by an extra blank line."""
    assert _invoke(["list", "--json"]) == 0
    assert capsys.readouterr().out == LIST_JSON


def test_list_json_reflects_a_user_value(
    capsys: pytest.CaptureFixture[str], config_file: Path
) -> None:
    """A stored value appears in the generated object, escaped as JSON."""
    _write(config_file, '{"camilladsp":{"heartbeat":"yes"}}')
    assert _invoke(["list", "--json"]) == 0
    assert '"camilladsp.heartbeat":"yes"' in capsys.readouterr().out


def test_list_rejects_an_unsupported_argument(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A stray word is refused instead of ignored."""
    assert _invoke(["list", "extra"]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("config: error: unexpected argument 'extra'\n")


def test_list_help_prints_the_usage(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``list -h`` prints the usage and exits 0."""
    assert _invoke(["list", "-h"]) == 0
    assert capsys.readouterr().out == render_help(cli.COMMAND_SPEC, command=("list",))


def test_interrupt_exits_130(monkeypatch: pytest.MonkeyPatch) -> None:
    """A reader interrupted at the terminal keeps the conventional status."""

    def _interrupt() -> None:
        """Abandon the read the way Ctrl-C would."""
        raise KeyboardInterrupt

    monkeypatch.setattr(store, "merged_text", _interrupt)
    assert _invoke(["get"]) == 130
