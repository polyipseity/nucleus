"""Behavioural tests for the shared CLI option grammar, parser, and renderer."""

from collections.abc import Sequence
from typing import cast

import pytest

from nucleus import Invocation
from nucleus.core import cli
from nucleus.core.cli import (
    CommandSpec,
    Option,
    Parsed,
    Positional,
    Subcommand,
    UsageError,
)
from nucleus.core.output import Palette

"""Public API of this test module (empty)."""
__all__ = ()

"""A plain palette used by deterministic renderer assertions."""
_PLAIN = Palette(stdout_enabled=False, stderr_enabled=False)

"""A palette with only stdout colour enabled."""
_COLOR = Palette(stdout_enabled=True, stderr_enabled=False)


def _option(
    long: str,
    dest: str,
    *,
    short: str | None = None,
    takes_value: bool = False,
    repeatable: bool = False,
    choices: tuple[str, ...] = (),
    optional_value: bool = False,
    negates: str | None = None,
    help_text: str = "",
    hidden: bool = False,
    metavar: str | None = None,
) -> Option:
    """Build an option with keyword-only fields supplied by the caller."""
    return Option(
        long=long,
        short=short,
        dest=dest,
        takes_value=takes_value,
        repeatable=repeatable,
        choices=choices,
        optional_value=optional_value,
        negates=negates,
        help=help_text,
        hidden=hidden,
        metavar=metavar,
    )


def _command(
    options: tuple[Option, ...] = (),
    subcommands: tuple[Subcommand, ...] = (),
    *,
    default_action: str | None = None,
    positionals: tuple[Positional, ...] = (),
    passthrough: bool = False,
) -> CommandSpec:
    """Build a ``demo`` command spec with the supplied declarations."""
    return CommandSpec(
        name="demo",
        summary="Run the demo tool.",
        description="Run the demo tool.",
        options=options,
        subcommands=subcommands,
        default_action=default_action,
        positionals=positionals,
        passthrough=passthrough,
    )


def _value_spec() -> CommandSpec:
    """Return a leaf spec covering value, repeatable, choices, negation, and hidden."""
    return _command(
        options=(
            _option("--target", "target", takes_value=True, help_text="Target value"),
            _option("--tag", "tag", takes_value=True, repeatable=True, help_text="Tag"),
            _option(
                "--scope",
                "scope",
                takes_value=True,
                choices=("user", "system"),
                help_text="Scope",
            ),
            _option("--color", "color", help_text="Colour output"),
            _option(
                "--no-color",
                "color",
                negates="color",
                help_text="Disable colour output",
            ),
            _option(
                "--verbose",
                "verbose",
                takes_value=True,
                optional_value=True,
                help_text="Select stages",
                metavar="STAGE",
            ),
            _option("--internal", "internal", help_text="Internal", hidden=True),
        ),
        positionals=(Positional(name="file", required=True, help="Input file"),),
    )


def _help_spec() -> CommandSpec:
    """Return a command with subcommands and options used for help rendering."""
    return _command(
        options=(
            _option("--color", "color", help_text="Colour output"),
            _option(
                "--scope",
                "scope",
                takes_value=True,
                choices=("user", "system"),
                help_text="Log root to operate on",
                metavar="SCOPE",
            ),
            _option(
                "--verbose",
                "verbose",
                takes_value=True,
                optional_value=True,
                help_text="Select stages",
                metavar="STAGE",
            ),
            _option("--internal", "internal", help_text="Secret", hidden=True),
        ),
        subcommands=(
            Subcommand(
                name="run",
                summary="Run the demo.",
                handler="demo.run",
                options=(),
            ),
            Subcommand(
                name="status",
                summary="Show demo status.",
                handler="demo.status",
                options=(_option("--json", "json", help_text="Emit JSON"),),
            ),
        ),
    )


"""The golden root help text for the sample command."""
_HELP_TEXT = """usage: nucleus demo [options] <command>

Run the demo tool.

commands:
  run     Run the demo.
  status  Show demo status.

options:
      --color              Colour output.
      --scope   <SCOPE>    Log root to operate on.
      --verbose [<STAGE>]  Select stages.
  -h, --help               Show help.
"""

"""The golden status help text for the sample command."""
_STATUS_HELP_TEXT = """usage: nucleus demo status [options]

Show demo status.

options:
      --json  Emit JSON.
  -h, --help  Show help.
"""


def test_value_required_accepts_separate_and_equals_spellings() -> None:
    """A required value option accepts both ``--x value`` and ``--x=value``."""
    spec = _command(options=(_option("--target", "target", takes_value=True),))
    separate = cli.parse(spec, ("--target", "one"))
    equals = cli.parse(spec, ("--target=two",))
    assert cli.value(separate, "target") == "one"
    assert cli.value(equals, "target") == "two"


def test_short_value_option_accepts_a_separate_value() -> None:
    """A short value-taking option consumes the following token."""
    spec = _command(
        options=(_option("--scope", "scope", short="-s", takes_value=True),)
    )
    parsed = cli.parse(spec, ("-s", "system"))
    assert cli.value(parsed, "scope") == "system"


def test_boolean_option_rejects_an_inline_value() -> None:
    """``--flag=value`` is a usage error when the option takes no value."""
    with pytest.raises(UsageError) as caught:
        cli.parse(_value_spec(), ("--color=yes", "input.txt"))
    assert caught.value.message == "--color takes no value"


def test_value_required_without_value_is_a_usage_error() -> None:
    """A value option at the end of the line fails naming the option and usage."""
    spec = _command(options=(_option("--target", "target", takes_value=True),))
    with pytest.raises(UsageError) as caught:
        cli.parse(spec, ("--target",))
    assert caught.value.message == "--target needs a value"
    assert caught.value.usage == "usage: nucleus demo [options]"


def test_optional_value_does_not_consume_the_next_token() -> None:
    """An optional value is true alone, takes ``=value``, and leaves the next token."""
    spec = _value_spec()
    bare = cli.parse(spec, ("--verbose", "input.txt"))
    assigned = cli.parse(spec, ("--verbose=preflight", "input.txt"))
    assert cli.flag(bare, "verbose") is True
    assert cli.value(bare, "file") == "input.txt"
    assert cli.value(assigned, "verbose") == "preflight"
    assert cli.value(assigned, "file") == "input.txt"


def test_repeatable_optional_value_keeps_a_bare_flag_in_either_order() -> None:
    """A bare optional repeatable flag dominates later or earlier stage values."""
    spec = _command(
        options=(
            _option(
                "--verbose",
                "verbose",
                takes_value=True,
                repeatable=True,
                optional_value=True,
                help_text="Select stages",
            ),
        ),
    )
    for tokens in (
        ("--verbose", "--verbose=preflight"),
        ("--verbose=preflight", "--verbose"),
    ):
        parsed = cli.parse(spec, tokens)
        assert parsed.values["verbose"] is True


def test_repeatable_option_accumulates_each_value_in_order() -> None:
    """A repeatable value option produces every value in the order given."""
    spec = _value_spec()
    parsed = cli.parse(spec, ("--tag", "a", "--tag=b", "input.txt"))
    assert cli.values(parsed, "tag") == ("a", "b")
    assert cli.values(cli.parse(spec, ("input.txt",)), "tag") == ()


def test_choices_reject_a_value_outside_the_declared_set() -> None:
    """A choice option accepts a declared value and rejects anything else."""
    spec = _value_spec()
    assert (
        cli.value(cli.parse(spec, ("--scope", "user", "input.txt")), "scope") == "user"
    )
    with pytest.raises(UsageError) as caught:
        cli.parse(spec, ("--scope", "nope", "input.txt"))
    assert caught.value.message == "--scope must be one of: user, system"
    assert caught.value.usage == "usage: nucleus demo [options] <file>"


def test_negating_option_stores_false_for_its_positive_destination() -> None:
    """A negating boolean stores false for the positive destination."""
    spec = _value_spec()
    positive = cli.parse(spec, ("--color", "input.txt"))
    negative = cli.parse(spec, ("--no-color", "input.txt"))
    assert cli.flag(positive, "color") is True
    assert cli.flag(negative, "color") is False
    assert negative.values["color"] is False


def test_hidden_option_is_rejected_unless_explicitly_allowed() -> None:
    """A hidden option is refused by default and parses only with the internal opt-in."""
    spec = _value_spec()
    with pytest.raises(UsageError) as caught:
        cli.parse(spec, ("--internal", "input.txt"))
    assert caught.value.message == "unknown option '--internal'"
    allowed = cli.parse(spec, ("--internal", "input.txt"), allow_hidden=True)
    assert cli.flag(allowed, "internal") is True


def test_hidden_subcommand_is_rejected_unless_explicitly_allowed() -> None:
    """A hidden subcommand is refused by default and parses only with the opt-in."""
    spec = _command(
        subcommands=(
            Subcommand(
                name="internal",
                summary="Run an internal hook.",
                handler="demo.internal",
                hidden=True,
            ),
        )
    )
    with pytest.raises(UsageError) as caught:
        cli.parse(spec, ("internal",))
    assert caught.value.message == "unknown command 'internal'"
    allowed = cli.parse(spec, ("internal",), allow_hidden=True)
    assert allowed.command == ("internal",)


def test_dashdash_passthrough_is_rejected_unless_declared() -> None:
    """The ``--`` passthrough token fails when the node does not declare it."""
    spec = _command(options=(_option("--flag", "flag"),))
    with pytest.raises(UsageError) as caught:
        cli.parse(spec, ("--", "--flag"))
    assert caught.value.message == "unsupported argument '--'"


def test_dashdash_passthrough_forwards_every_remaining_token_verbatim() -> None:
    """A passthrough node forwards tokens after ``--`` without option parsing."""
    spec = _command(options=(_option("--flag", "flag"),), passthrough=True)
    parsed = cli.parse(spec, ("--flag", "--", "--literal", "value"))
    assert cli.flag(parsed, "flag") is True
    assert parsed.args == ("--literal", "value")
    leading = cli.parse(spec, ("--", "--flag", "value"))
    assert cli.flag(leading, "flag") is False
    assert leading.args == ("--flag", "value")


def test_passthrough_subcommand_forwards_every_token_after_its_name() -> None:
    """A passthrough subcommand keeps every following token as raw arguments."""
    spec = _command(
        options=(_option("--json", "json"),),
        subcommands=(
            Subcommand(
                name="apply",
                summary="Apply.",
                handler="demo.apply",
                options=(),
                passthrough=True,
            ),
        ),
    )
    parsed = cli.parse(spec, ("--json", "apply", "--verbose=rebuild", "tail"))
    assert parsed.command == ("apply",)
    assert cli.flag(parsed, "json") is True
    assert parsed.args == ("--verbose=rebuild", "tail")


def test_positional_parsing_handles_required_and_variadic_arguments() -> None:
    """Fixed positionals fill in order and a variadic tail consumes the rest."""
    spec = _command(
        positionals=(
            Positional(name="first", required=True),
            Positional(name="rest", variadic=True),
        ),
        default_action="run",
    )
    parsed = cli.parse(spec, ("one", "two", "three"))
    assert cli.value(parsed, "first") == "one"
    assert cli.values(parsed, "rest") == ("two", "three")
    with pytest.raises(UsageError) as caught:
        cli.parse(spec, ())
    assert caught.value.message == "missing required argument 'first'"


def test_unknown_option_command_and_extra_argument_report_usage_errors() -> None:
    """Unknown options, unknown commands, and extra arguments each raise usage."""
    spec = _help_spec()
    with pytest.raises(UsageError) as unknown_option:
        cli.parse(spec, ("--nope",))
    assert unknown_option.value.message == "unknown option '--nope'"
    with pytest.raises(UsageError) as unknown_command:
        cli.parse(spec, ("nope",))
    assert unknown_command.value.message == "unknown command 'nope'"
    leaf = _command()
    with pytest.raises(UsageError) as extra:
        cli.parse(leaf, ("extra",))
    assert extra.value.message == "unexpected argument 'extra'"


def test_nested_help_requests_the_selected_subcommand_level() -> None:
    """``status --help`` selects the status command and asks for its help."""
    parsed = cli.parse(_help_spec(), ("status", "--help"))
    assert parsed.command == ("status",)
    assert parsed.help is True
    root_help = cli.parse(_help_spec(), ("--help",))
    assert root_help.command == ()
    assert root_help.help is True


def test_bare_help_does_not_trigger_when_an_option_is_supplied() -> None:
    """An option without a command leaves help off for command and leaf specs."""
    supplied = cli.parse(_help_spec(), ("--color",))
    assert supplied.help is False
    assert supplied.command == ()
    assert cli.flag(supplied, "color") is True
    leaf_spec = _command(options=(_option("--flag", "flag"),))
    leaf_supplied = cli.parse(leaf_spec, ("--flag",))
    assert leaf_supplied.help is False
    assert cli.flag(leaf_supplied, "flag") is True


def test_bare_word_help_is_an_ordinary_positional() -> None:
    """The word ``help`` is parsed as a value, not as an implicit help switch."""
    parsed = cli.parse(_value_spec(), ("help",))
    assert parsed.help is False
    assert cli.value(parsed, "file") == "help"


def test_bare_command_without_default_action_requests_help() -> None:
    """A bare command with no default action marks its help as requested."""
    parsed = cli.parse(_help_spec(), ())
    assert parsed.command == ()
    assert parsed.help is True
    leaf = _command()
    leaf_parsed = cli.parse(leaf, ())
    assert leaf_parsed.help is True


def test_bare_command_with_default_action_does_not_request_help() -> None:
    """A declared default action leaves an empty argument list to the handler."""
    spec = _command(default_action="run")
    parsed = cli.parse(spec, ())
    assert parsed.help is False
    assert parsed.command == ()


def test_parsed_values_mapping_is_immutable() -> None:
    """The parsed value mapping cannot be changed after parsing."""
    parsed = cli.parse(_value_spec(), ("--target", "one", "input.txt"))
    # WHY: the cast reaches the mutation the type system forbids, which is how
    # this test proves the runtime guard behind the declared read-only mapping.
    values = cast("dict[str, object]", parsed.values)
    with pytest.raises(TypeError):
        values["target"] = "two"


def test_retrieval_helpers_type_check_and_raise_on_missing_values() -> None:
    """Helpers distinguish flags from values and surface absent or wrong kinds."""
    parsed = cli.parse(_value_spec(), ("--color", "--target", "x", "input.txt"))
    assert cli.flag(parsed, "color") is True
    assert cli.flag(parsed, "verbose") is False
    assert cli.value(parsed, "target") == "x"
    with pytest.raises(KeyError):
        cli.value(parsed, "scope")
    with pytest.raises(TypeError):
        cli.value(parsed, "color")
    with pytest.raises(TypeError):
        cli.values(parsed, "target")
    with pytest.raises(TypeError):
        cli.flag(parsed, "target")


def test_render_usage_formats_leaf_and_nested_command_paths() -> None:
    """Usage names the command path, option placeholder, and subcommand placeholder."""
    spec = _help_spec()
    assert cli.render_usage(spec) == "usage: nucleus demo [options] <command>"
    assert (
        cli.render_usage(spec, command=("status",))
        == "usage: nucleus demo status [options]"
    )
    path_spec = _command(positionals=(Positional(name="file", required=True),))
    assert cli.render_usage(path_spec) == "usage: nucleus demo [options] <file>"


def test_render_help_matches_the_golden_layout() -> None:
    """Help renders lowercase headings, aligned columns, hidden excluded, help last."""
    assert cli.render_help(_help_spec(), paint=_PLAIN) == _HELP_TEXT


def test_render_help_for_a_subcommand_uses_its_own_options() -> None:
    """A subcommand's help uses that level's usage, summary, and options."""
    assert (
        cli.render_help(_help_spec(), command=("status",), paint=_PLAIN)
        == _STATUS_HELP_TEXT
    )


def test_render_help_styles_headings_and_labels_with_an_enabled_palette() -> None:
    """Enabling the palette adds colour around headings and labels only."""
    plain = cli.render_help(_help_spec(), paint=_PLAIN)
    colored = cli.render_help(_help_spec(), paint=_COLOR)
    assert "\x1b[" not in plain
    assert "\x1b[1m" in colored
    assert colored != plain


def test_write_help_writes_to_stdout_and_returns_zero(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Writing help sends the rendered text to stdout and returns status 0."""
    assert cli.write_help(_help_spec(), command=("status",)) == 0
    captured = capsys.readouterr()
    assert captured.out == _STATUS_HELP_TEXT
    assert captured.err == ""


def test_fail_usage_writes_f1_error_and_usage_to_stderr(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A usage failure prints one F1 error line and the usage line to stderr."""
    error = UsageError(
        "unknown option '--nope'", "usage: nucleus demo [options] <command>"
    )
    assert cli.fail_usage(_help_spec(), error) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    lines = captured.err.splitlines()
    assert lines[0] == "demo: error: unknown option '--nope'"
    assert lines[1] == "usage: nucleus demo [options] <command>"


def test_run_dispatches_valid_arguments_to_the_handler() -> None:
    """A valid parse reaches the handler with parsed values and its exit code."""
    seen: list[Parsed] = []

    def handler(parsed: Parsed) -> int:
        """Record the parsed invocation and return a distinct status."""
        seen.append(parsed)
        return 7

    assert cli.run(_help_spec(), ("status", "--json"), handler) == 7
    assert len(seen) == 1
    assert seen[0].command == ("status",)
    assert cli.flag(seen[0], "json") is True


def test_run_handles_help_bare_usage_and_default_action(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The shared runner covers help, bare commands, usage failures, and defaults."""

    def handler(parsed: Parsed) -> int:
        """Confirm a default-action invocation reached the handler."""
        assert parsed.command == ()
        return 3

    assert cli.run(_help_spec(), ("status", "--help"), handler) == 0
    assert capsys.readouterr().out == _STATUS_HELP_TEXT
    assert cli.run(_help_spec(), (), handler) == 0
    assert capsys.readouterr().out == _HELP_TEXT
    assert cli.run(_help_spec(), ("--nope",), handler) == 2
    captured = capsys.readouterr()
    assert "demo: error: unknown option '--nope'" in captured.err
    assert "usage: nucleus demo [options] <command>" in captured.err
    assert cli.run(_command(default_action="run"), (), handler) == 3


def test_render_usage_rejects_an_unknown_command_path() -> None:
    """Rendering an unknown nested command path is a structural error."""
    with pytest.raises(ValueError, match="unknown command path"):
        cli.render_help(_help_spec(), command=("missing",))


@pytest.mark.parametrize("tokens", (("--target",), ("--nope",), ("status", "extra")))
def test_parse_rejects_malformed_arguments(tokens: Sequence[str]) -> None:
    """Every malformed argument shape raises ``UsageError`` with a usage line."""
    with pytest.raises(UsageError) as caught:
        cli.parse(_help_spec(), tokens)
    assert caught.value.usage.startswith("usage: nucleus demo")


def test_subcommand_handler_accepts_a_reference_or_callable() -> None:
    """A subcommand handler is either an entry-point reference or a callable."""

    def handler(parsed: Parsed) -> int:
        """Accept one parsed invocation and return success."""
        return 0

    callable_subcommand = Subcommand(name="run", summary="Run.", handler=handler)
    reference_subcommand = Subcommand(name="run", summary="Run.", handler="demo:run")
    assert callable_subcommand.handler is handler
    assert reference_subcommand.handler == "demo:run"


def test_option_signature_accepts_the_declared_keyword_fields() -> None:
    """All documented ``Option`` fields construct a keyword-only frozen option."""
    option = Option(
        long="--scope",
        short="-s",
        dest="scope",
        takes_value=True,
        repeatable=True,
        choices=("user", "system"),
        optional_value=True,
        negates=None,
        help="Log root.",
        hidden=False,
        metavar="SCOPE",
    )
    assert option.long == "--scope"
    assert option.metavar == "SCOPE"


def test_repeatable_value_options_mark_help_placeholders() -> None:
    """Repeatable value options carry a trailing ellipsis in their help label."""
    spec = _command(
        options=(
            _option(
                "--tag",
                "tag",
                takes_value=True,
                repeatable=True,
                help_text="Tag",
            ),
            _option(
                "--stage",
                "stage",
                takes_value=True,
                repeatable=True,
                optional_value=True,
                help_text="Stage",
                metavar="STAGE",
            ),
        )
    )
    help_text = cli.render_help(spec)
    assert "--tag   <TAG>..." in help_text
    assert "--stage [<STAGE>]..." in help_text
    assert cli.render_help(_value_spec())


def test_parse_invocation_merges_repeatable_prefix_and_post_values() -> None:
    """Pre-command repeatable values merge with post-command values in order."""
    spec = _command(
        options=(
            _option(
                "--tag",
                "tag",
                takes_value=True,
                repeatable=True,
                help_text="Tag",
            ),
            _option(
                "--stage",
                "stage",
                takes_value=True,
                repeatable=True,
                optional_value=True,
                help_text="Stage",
            ),
        ),
    )
    invocation = Invocation(
        "demo",
        ("--tag=post", "--stage=rebuild"),
        frozenset(),
        {},
        prefix=(("tag", "pre"), ("stage", "preflight")),
    )
    parsed = cli.parse_invocation(spec, invocation)
    assert cli.values(parsed, "tag") == ("pre", "post")
    assert cli.values(parsed, "stage") == ("preflight", "rebuild")
    bare = Invocation(
        "demo",
        ("--stage=rebuild",),
        frozenset(),
        {},
        prefix=(("stage", "preflight"), ("stage", True)),
    )
    assert cli.parse_invocation(spec, bare).values["stage"] is True


def test_parse_invocation_merges_hyphenated_long_names_by_dest() -> None:
    """A hyphenated long option merges under its underscore destination."""
    spec = _command(
        options=(
            _option(
                "--config-file",
                "config_file",
                takes_value=True,
                repeatable=True,
                help_text="Config file",
            ),
            _option(
                "--user",
                "target_user",
                takes_value=True,
                repeatable=True,
                help_text="Target user",
            ),
        ),
    )
    invocation = Invocation(
        "demo",
        ("--config-file=post.yml", "--user=after"),
        frozenset(),
        {},
        prefix=(("config-file", "pre.yml"), ("user", "before")),
    )
    parsed = cli.parse_invocation(spec, invocation)
    assert cli.values(parsed, "config_file") == ("pre.yml", "post.yml")
    assert cli.values(parsed, "target_user") == ("before", "after")


def test_replay_arguments_reconstructs_prefix_forms_and_keeps_post_args() -> None:
    """Replay emits long prefix forms in order before the post-command arguments."""
    spec = _command(
        options=(
            _option(
                "--user",
                "target_user",
                short="-u",
                takes_value=True,
                help_text="Target user",
            ),
            _option(
                "--verbose",
                "verbose",
                takes_value=True,
                optional_value=True,
                repeatable=True,
                help_text="Stages",
                metavar="STAGE",
            ),
            _option(
                "--min-free-bytes",
                "min_free_bytes",
                takes_value=True,
                help_text="Free bytes",
            ),
        )
    )
    invocation = Invocation(
        "demo",
        ("--no-health-check",),
        frozenset(),
        {},
        prefix=(
            ("user", "alice"),
            ("verbose", True),
            ("verbose", "preflight"),
            ("min-free-bytes", "123"),
        ),
    )
    assert cli.replay_arguments(spec, invocation) == (
        "--user=alice",
        "--verbose",
        "--verbose=preflight",
        "--min-free-bytes=123",
        "--no-health-check",
    )


def test_replay_arguments_skips_help_and_guards_hidden_options() -> None:
    """Replay skips a help marker and rejects hidden options without the opt-in."""
    spec = _command(
        options=(_option("--secret", "secret", takes_value=True, hidden=True),)
    )
    help_invocation = Invocation(
        "demo", ("status",), frozenset(), {}, prefix=(("help", True),)
    )
    assert cli.replay_arguments(spec, help_invocation) == ("status",)
    hidden_invocation = Invocation(
        "demo", (), frozenset(), {}, prefix=(("secret", "value"),)
    )
    with pytest.raises(UsageError) as caught:
        cli.replay_arguments(spec, hidden_invocation)
    assert caught.value.message == "--secret is not supported by nucleus demo"
    assert cli.replay_arguments(spec, hidden_invocation, allow_hidden=True) == (
        "--secret=value",
    )


def test_root_options_declares_the_noninteractive_flag() -> None:
    """The shared root declaration carries one boolean strict-mode option."""
    assert len(cli.ROOT_OPTIONS) == 1
    option = cli.ROOT_OPTIONS[0]
    assert option.long == "--non-interactive"
    assert option.short is None
    assert option.takes_value is False
    assert option.help


def test_root_options_parse_as_a_boolean_without_inline_value() -> None:
    """The root option stores true alone and rejects an inline value."""
    spec = _command(options=(*cli.ROOT_OPTIONS,))
    parsed = cli.parse(spec, ("--non-interactive",))
    assert parsed.values["non_interactive"] is True
    with pytest.raises(UsageError) as caught:
        cli.parse(spec, ("--non-interactive=yes",))
    assert caught.value.message == "--non-interactive takes no value"


def test_root_options_render_once_in_help() -> None:
    """A spec carrying the root option lists it once."""
    spec = _command(options=(*cli.ROOT_OPTIONS,))
    text = cli.render_help(spec)
    assert text.count("--non-interactive") == 1
    assert cli.ROOT_OPTIONS[0].help in text
