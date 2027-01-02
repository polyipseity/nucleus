"""Tests for step 12: the pattern-based repository policy rules.

Each test builds a ``tmp_path`` tree and calls the rule it exercises, so the
repository's own files never decide a result. The one end-to-end case pins a
config referenced without its ``config-method`` annotation as the finding.
"""

from collections.abc import Mapping
from pathlib import Path

import pytest

from nucleus.core import stream
from nucleus.core.process import Completed
from nucleus.core.steps import Mode
from nucleus_check.checks import policy_paths, registered, repo_policy_pattern
from nucleus_check.policy import Tree
from tests.src.nucleus_check.checks._steps import completed, make_context

"""Public API of this test module (empty)."""
__all__ = ()

"""Every rule in the step's declared order, with its pass line.

The order and wording match the step's rules and their pass messages; a rule's
entry here is its contract even when this test file does not fire it.
"""
_EXPECTED = (
    ("activation naming policy", "activation naming policy passed."),
    ("config method compliance", "config method compliance passed."),
    ("logging format policy", "logging format policy passed."),
    ("label literal policy", "label literal policy passed."),
    ("message wording policy", "message wording policy passed."),
    ("removed skip mechanism", "no removed skip mechanism found."),
    ("nix file structure", "nix file structure passed."),
    ("log capture pair policy", "log capture pair policy passed."),
    ("envrc ban policy", "envrc ban policy passed."),
    ("prompt template contract", "prompt template contract passed."),
    ("python interpreter policy", "python interpreter policy passed."),
    ("instruction skill scope", "instruction skill scope passed."),
    ("curl provisioning policy", "curl provisioning policy passed."),
    ("yaml extension policy", "yaml extension policy passed."),
    ("fixture shape policy", "fixture shape policy passed."),
)

"""The skip constructs, composed at runtime so this file is not its own finding."""
_SKIP_TOKEN = "skip" + "_step"

"""The test harness's skip assertion, composed for the same reason."""
_SKIP_ASSERTION_TOKEN = "assert" + "_skip"

"""The test harness's skip tally, split so this file is not its own finding."""
_SKIP_TALLY_TOKEN = "TESTS_" + "SKIP" + "PED"

"""The converted script helpers the skip scan must keep covering."""
_CONVERTED_SKIP_MODULES = (
    "src/nucleus/core/merge_harness_models.py",
    "src/nucleus_ai/litellm_aliases.py",
    "src/nucleus_check/instruction_byte_cap.py",
    "src/nucleus_macos/wallpaper_store.py",
    "src/nucleus_utils/trust_pi.py",
    "src/nucleus_utils/trust_vscode.py",
)


@pytest.fixture(autouse=True)
def _plain_output(monkeypatch: pytest.MonkeyPatch) -> None:
    """Turn colour off so each assertion reads the line itself."""
    monkeypatch.setenv("NO_COLOR", "1")


def _write(root: Path, name: str, text: str) -> None:
    """Write one text file under ``root``, creating its parent."""
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _tree(root: Path) -> Tree:
    """Return the tree the rules read ``root`` through."""
    return Tree(root=root, environment={}, timeout=None)


def _stub_git(
    monkeypatch: pytest.MonkeyPatch, tracked: tuple[str, ...] = ()
) -> list[tuple[str, ...]]:
    """Answer git from ``tracked`` and report the root as outside a work tree.

    A stub keeps a rule's file list independent of the fixture's git state, and
    ``rev-parse`` reading false means the walked lists pass through the ignore
    filter unchanged, which is the deny list's contract outside a work tree.
    """
    calls: list[tuple[str, ...]] = []

    def fake_run(
        argv: tuple[str, ...],
        **_options: Mapping[str, str] | Path | float | bool | None,
    ) -> Completed:
        """Record ``argv`` and answer the git queries the tree makes."""
        recorded = tuple(argv)
        calls.append(recorded)
        if "ls-files" in recorded:
            return completed(stdout="".join(f"{path}\n" for path in tracked))
        if "rev-parse" in recorded:
            return completed(stdout="false\n")
        raise AssertionError(f"unexpected child: {recorded}")

    monkeypatch.setattr(stream, "run", fake_run)
    return calls


def _expected_output(failed: frozenset[str] = frozenset()) -> str:
    """Return the stdout the step writes for a run where ``failed`` rules fire."""
    lines: list[str] = []
    for title, passed in _EXPECTED:
        lines.append(f"check[12 repository policy pattern rules]: --- {title} ---")
        if title not in failed:
            lines.append(f"check[12 repository policy pattern rules]: {passed}")
    if not failed:
        lines.append(
            "check[12 repository policy pattern rules]: repository policy (pattern-based) passed."
        )
    return "".join(f"{line}\n" for line in lines)


def _config_fixture(root: Path) -> None:
    """Create the released-ages shape: a config, its reference, and prompts.

    The reference lives where the real tree keeps one, in the data-driven policy
    step, and the prompts keep the prompt-template rule quiet so the config
    finding is the only failure the end-to-end tests report.
    """
    _write(root, "src/nucleus_check/release-ages.json", "{}\n")
    _write(
        root,
        "src/nucleus_utils/shell/update-probe.ps1",
        '_ra="src/nucleus_check/release-ages.json"\n',
    )
    _write(root, ".agents/prompts/one.prompt.md", "Do the thing with $1.\n")
    _write(
        root,
        "src/users/default/agents/prompts/two.prompt.md",
        "Do the thing with ${1:-default}.\n",
    )


def test_step_12_pins_the_release_ages_reference_as_a_fixture(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The reference is reported with the finding and wording the rule publishes."""
    _config_fixture(tmp_path)
    _stub_git(monkeypatch)
    context = make_context(tmp_path, number=12)

    code = repo_policy_pattern.run(context, ())

    captured = capsys.readouterr()
    assert code == 1
    assert captured.out == _expected_output(frozenset({"config method compliance"}))
    assert captured.err == (
        "check[12 repository policy pattern rules]: error: release-ages.json : referenced but no "
        "'# check-suppress:config-method' comment found on or before reference "
        "lines\n"
        "check[12 repository policy pattern rules]: error: config method compliance check failed, "
        "error count 1\n"
        "check[12 repository policy pattern rules]: error: repository policy (pattern-based) check failed\n"
    )


def test_step_12_checks_every_config_in_a_scoped_run(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A scoped run naming an unrelated file still answers every config."""
    _config_fixture(tmp_path)
    _write(tmp_path, "src/unrelated.sh", ":\n")
    _stub_git(monkeypatch)
    context = make_context(tmp_path, number=12, has_args=True)

    code = repo_policy_pattern.run(context, ("src/unrelated.sh",))

    captured = capsys.readouterr()
    assert code == 1
    assert "release-ages.json : referenced but no" in captured.err
    assert captured.out == _expected_output(frozenset({"config method compliance"}))


def test_step_12_passes_an_annotated_reference(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An annotation on the reference line turns the failure into a clean pass."""
    _config_fixture(tmp_path)
    _write(
        tmp_path,
        "src/nucleus_utils/shell/update-probe.ps1",
        '_ra="src/nucleus_check/release-ages.json"'
        " # check-suppress:config-method: method 1\n",
    )
    _stub_git(monkeypatch)
    context = make_context(tmp_path, number=12)

    code = repo_policy_pattern.run(context, ())

    captured = capsys.readouterr()
    assert code == 0
    assert captured.out == _expected_output()
    assert captured.err == ""


def test_step_12_registers_under_its_step_number_and_mode() -> None:
    """Step 12 keeps the number, display name, and ``any`` mode it declares."""
    step = next(step for step in registered() if step.number == 12)

    assert step.name == "repository policy pattern rules"
    assert step.mode is Mode.ANY


def test_the_rule_table_reports_rules_in_declared_order() -> None:
    """The rule table reports rules in the order the step declares them."""
    assert tuple(rule.title for rule in repo_policy_pattern._RULES) == tuple(
        title for title, _ in _EXPECTED
    )


def test_config_method_keeps_a_suppressed_reference_in_its_count(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A referenced config with an accepting annotation matched but did not report."""
    _write(tmp_path, "src/nucleus_svc/configs/probe/settings.json", "{}\n")
    _write(
        tmp_path,
        "src/deploy.sh",
        'deploy "src/nucleus_svc/configs/probe/settings.json"'
        " # check-suppress:config-method: method 1\n",
    )
    _stub_git(monkeypatch)

    scanned = repo_policy_pattern._config_method(_tree(tmp_path), False, ())

    assert scanned.report.findings == ()
    assert scanned.report.matched == 1
    assert scanned.report.totals.suppressed == 1


def test_config_method_accepts_a_config_annotated_at_one_reference(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """One annotated reference accepts the config even when another is unannotated."""
    _write(tmp_path, "src/nucleus_svc/configs/probe/settings.json", "{}\n")
    _write(
        tmp_path,
        "src/plain.sh",
        'deploy "src/nucleus_svc/configs/probe/settings.json"\n',
    )
    _write(
        tmp_path,
        "src/annotated.sh",
        'deploy "src/nucleus_svc/configs/probe/settings.json"'
        " # check-suppress:config-method: method 1\n",
    )
    _stub_git(monkeypatch)

    scanned = repo_policy_pattern._config_method(_tree(tmp_path), False, ())

    assert scanned.report.findings == ()
    assert scanned.report.matched == 1
    assert scanned.report.totals.suppressed == 1


def test_activation_naming_reports_a_kebab_case_name_and_stays_quiet_on_camel(
    tmp_path: Path,
) -> None:
    """A dotted definition is read by its last segment, and camelCase passes."""
    _write(
        tmp_path,
        "src/nucleus/bad.nix",
        'home.activation.bad-name = lib.mkAfter "";\n'
        'home.activation.goodName = lib.mkAfter "";\n',
    )

    scanned = repo_policy_pattern._activation_naming(
        _tree(tmp_path), True, ("src/nucleus/bad.nix",)
    )

    assert [finding.message for finding in scanned.report.findings] == [
        (
            "activation name 'bad-name' at src/nucleus/bad.nix:1 is not "
            "lowerCamelCase; kebab-case names are reserved for external and upstream "
            "entries (see .agents/instructions/activation-scripts.instructions.md)"
        )
    ]


def test_activation_naming_reports_a_macos_only_name_without_the_prefix(
    tmp_path: Path,
) -> None:
    """A macOS-only key needs the lowerCamelCase macos prefix unless shared."""
    _write(
        tmp_path,
        "src/nucleus_macos/platform/default.nix",
        'system.activationScripts.controlThing.text = lib.mkAfter "";\n',
    )

    scanned = repo_policy_pattern._activation_naming(
        _tree(tmp_path), True, ("src/nucleus_macos/platform/default.nix",)
    )

    assert [finding.message for finding in scanned.report.findings] == [
        (
            "macOS-only activation name 'controlThing' at "
            "src/nucleus_macos/platform/default.nix:1 lacks the lowerCamelCase macos prefix "
            "(see .agents/instructions/activation-scripts.instructions.md)"
        )
    ]


def test_logging_format_reports_ansi_tput_and_echo_dash_e(tmp_path: Path) -> None:
    """Each prohibited construct is reported once, with its line and its advice."""
    _write(
        tmp_path,
        "src/probe.sh",
        "printf '\\033[31m'\ntput cols\necho -e done\n",
    )

    scanned = repo_policy_pattern._logging_format(
        _tree(tmp_path), True, ("src/probe.sh",)
    )

    assert [finding.message for finding in scanned.report.findings] == [
        "src/probe.sh:1: raw ANSI escape literal (use shared color helpers)",
        "src/probe.sh:2: terminal capability query (use shared color helpers)",
        "src/probe.sh:3: echo dash-e flag (use printf with %b)",
    ]


def test_logging_format_reports_powershell_escape_literals(tmp_path: Path) -> None:
    """A PowerShell script's raw escape literals are reported too."""
    _write(
        tmp_path,
        "src/probe.ps1",
        "Write-Output '\\033[31m'\nWrite-Output \"`e[31m\"\n",
    )

    scanned = repo_policy_pattern._logging_format(
        _tree(tmp_path), True, ("src/probe.ps1",)
    )

    assert [finding.message for finding in scanned.report.findings] == [
        "src/probe.ps1:1: raw ANSI escape literal (use shared color helpers)",
        "src/probe.ps1:2: backtick-e escape literal (use PSStyle helpers)",
    ]


def test_logging_format_guards_every_colour_helper(tmp_path: Path) -> None:
    """A helper that stopped reading `NO_COLOR` is a finding."""
    for path, _ in repo_policy_pattern._COLOR_GUARDS:
        _write(tmp_path, path, "colour without the guard\n")

    scanned = repo_policy_pattern._logging_format(_tree(tmp_path), True, ())

    assert [finding.message for finding in scanned.report.findings] == [
        f"{path} does not read NO_COLOR (logging-format self-check)"
        for path, _ in repo_policy_pattern._COLOR_GUARDS
    ]


def test_logging_format_allows_only_the_colour_helper_allowlist(
    tmp_path: Path,
) -> None:
    """Allowlisted helpers carry raw ANSI while an unlisted script is reported."""
    _write(tmp_path, "src/probe.sh", "printf '\\033[31m'\n")
    paths: list[str] = ["src/probe.sh"]
    for path, guard in repo_policy_pattern._COLOR_GUARDS:
        _write(tmp_path, path, f"# {guard}\nprintf '\\033[31m'\n")
        paths.append(path)

    scanned = repo_policy_pattern._logging_format(_tree(tmp_path), True, tuple(paths))

    assert [finding.message for finding in scanned.report.findings] == [
        "src/probe.sh:1: raw ANSI escape literal (use shared color helpers)",
    ]


def test_logging_format_a_mention_in_prose_is_not_the_guard(tmp_path: Path) -> None:
    """Naming `NO_COLOR` in a comment must not stand in for reading it."""
    _write(
        tmp_path,
        repo_policy_pattern._PYTHON_COLOR_HELPER,
        "A docstring says NO_COLOR decides this, but the code never reads it.\n",
    )

    scanned = repo_policy_pattern._logging_format(_tree(tmp_path), True, ())

    assert [finding.message for finding in scanned.report.findings] == [
        (
            f"{repo_policy_pattern._PYTHON_COLOR_HELPER} does not read NO_COLOR "
            "(logging-format self-check)"
        )
    ]


def test_logging_format_reports_a_python_escape_literal(tmp_path: Path) -> None:
    """A Python module outside the renderer carrying a raw escape is reported."""
    _write(tmp_path, "src/nucleus_x/y.py", 'write("\\x1b[1mhi\\x1b[0m")\n')

    scanned = repo_policy_pattern._logging_format(
        _tree(tmp_path), True, ("src/nucleus_x/y.py",)
    )

    assert [finding.message for finding in scanned.report.findings] == [
        "src/nucleus_x/y.py:1: raw escape literal (use the shared renderer)"
    ]


def test_logging_format_reports_a_non_sgr_python_csi_literal(tmp_path: Path) -> None:
    """A Python CSI literal that is neither SGR nor erase is reported too."""
    _write(tmp_path, "src/nucleus_x/y.py", 'write("\\x1b[2J")\n')

    scanned = repo_policy_pattern._logging_format(
        _tree(tmp_path), True, ("src/nucleus_x/y.py",)
    )

    assert [finding.message for finding in scanned.report.findings] == [
        "src/nucleus_x/y.py:1: raw escape literal (use the shared renderer)"
    ]


def test_logging_format_allows_the_renderer_and_the_stream_erase(
    tmp_path: Path,
) -> None:
    """The renderer carries SGR while the stream may carry only the erase sequence."""
    _write(
        tmp_path,
        "src/nucleus/core/output.py",
        'NO_COLOR = environ.get("NO_COLOR")\n_ESC = "\\x1b[1m"\n',
    )
    _write(tmp_path, "src/nucleus/core/stream.py", '_ERASE = "\\x1b[K"\n')

    scanned = repo_policy_pattern._logging_format(
        _tree(tmp_path),
        True,
        ("src/nucleus/core/output.py", "src/nucleus/core/stream.py"),
    )

    assert scanned.report.findings == ()


def test_logging_format_reports_sgr_in_the_stream_outside_the_erase(
    tmp_path: Path,
) -> None:
    """The stream module is not allowed a raw SGR literal."""
    _write(tmp_path, "src/nucleus/core/stream.py", '_SGR = "\\x1b[1m"\n')

    scanned = repo_policy_pattern._logging_format(
        _tree(tmp_path), True, ("src/nucleus/core/stream.py",)
    )

    assert [finding.message for finding in scanned.report.findings] == [
        "src/nucleus/core/stream.py:1: raw escape literal (use the shared renderer)"
    ]


def test_logging_format_reports_an_unlisted_escape_in_an_allowance_file(
    tmp_path: Path,
) -> None:
    """An allowance grants only its named literals, never any escape in the file."""
    _write(
        tmp_path,
        "src/nucleus/core/terminal_state.py",
        '_AUTOWRAP_ON = "\\x1b[?7h"\n_CLEAR = "\\x1b[2J"\n',
    )

    scanned = repo_policy_pattern._logging_format(
        _tree(tmp_path), True, ("src/nucleus/core/terminal_state.py",)
    )

    assert [finding.message for finding in scanned.report.findings] == [
        (
            "src/nucleus/core/terminal_state.py:2: raw escape literal "
            "(use the shared renderer)"
        )
    ]


def test_logging_format_reports_an_integration_label_without_the_owner_token(
    tmp_path: Path,
) -> None:
    """A raw integration label assembled for a terminal line is reported."""
    _write(
        tmp_path,
        "src/nucleus_logs/activity.py",
        '    return f"{_label(integration)}: {_level_word(level)}{text}"\n',
    )

    scanned = repo_policy_pattern._logging_format(
        _tree(tmp_path), True, ("src/nucleus_logs/activity.py",)
    )

    assert [finding.message for finding in scanned.report.findings] == [
        (
            "src/nucleus_logs/activity.py:1: integration terminal label without "
            "the nucleus: owner token (use output.format_integration_line)"
        )
    ]


def test_logging_format_reports_an_unowned_shell_profile_literal(
    tmp_path: Path,
) -> None:
    """A PowerShell profile warning assembled without the owner token is reported."""
    _write(
        tmp_path,
        "src/nucleus_utils/shell/profile.ps1.in",
        '  Write-Warning "__NUCLEUS_SHELL_LABEL__: warning: $Message"\n',
    )

    scanned = repo_policy_pattern._logging_format(
        _tree(tmp_path), True, ("src/nucleus_utils/shell/profile.ps1.in",)
    )

    assert [finding.path for finding in scanned.report.findings] == [
        "src/nucleus_utils/shell/profile.ps1.in"
    ]


def test_logging_format_allows_the_owned_and_plain_integration_labels(
    tmp_path: Path,
) -> None:
    """An owned label, the dispatcher label, and the plain log line carry no finding."""
    _write(
        tmp_path,
        "src/nucleus_logs/activity.py",
        '    owned = f"nucleus: {_label(integration)}: {text}"\n'
        '    dispatch = f"{_PROGRAM}: error: {message}"\n'
        '    plain = f"{timestamp} {_label(integration)}: {text}"\n'
        '    prefix = f"{_label(integration)}: "\n',
    )
    _write(
        tmp_path,
        "src/nucleus_utils/shell/profile.ps1.in",
        '  Write-Warning "nucleus: __NUCLEUS_SHELL_LABEL__: warning: $Message"\n',
    )
    _write(
        tmp_path,
        "src/nucleus_utils/shell/default.nix",
        "        printf '%s\\n' 'nucleus: ${shellLabel.name}: warning: empty' >&2\n",
    )

    scanned = repo_policy_pattern._logging_format(
        _tree(tmp_path),
        True,
        (
            "src/nucleus_logs/activity.py",
            "src/nucleus_utils/shell/profile.ps1.in",
            "src/nucleus_utils/shell/default.nix",
        ),
    )

    assert scanned.report.findings == ()


def test_label_literal_reports_an_fstring_and_a_title_case_literal(
    tmp_path: Path,
) -> None:
    """Raw label f-strings and off-policy literals are findings; display names pass."""
    _write(
        tmp_path,
        "src/nucleus_x/y.py",
        'console.say("one", label=f"{stage}: still running")\n'
        'console.say("two", label="Caddy Trust")\n'
        'console.say("three", label="autostart")\n'
        'console.say("four", label="")\n',
    )

    scanned = repo_policy_pattern._label_literal(
        _tree(tmp_path), True, ("src/nucleus_x/y.py",)
    )

    assert [finding.message for finding in scanned.report.findings] == [
        "src/nucleus_x/y.py:1: raw label f-string (use an Identity display name)",
        "src/nucleus_x/y.py:2: label literal 'Caddy Trust' is not a display name",
    ]


def test_label_literal_reports_a_nucleus_prefixed_literal(tmp_path: Path) -> None:
    """A label literal starting with the nucleus prefix is reported."""
    _write(
        tmp_path,
        "src/nucleus_x/y.py",
        'console.say("one", label="nucleus: svc")\n',
    )

    scanned = repo_policy_pattern._label_literal(
        _tree(tmp_path), True, ("src/nucleus_x/y.py",)
    )

    assert [finding.message for finding in scanned.report.findings] == [
        (
            "src/nucleus_x/y.py:1: label literal 'nucleus: svc' starts with "
            "nucleus: (use the display name)"
        )
    ]


def test_label_literal_ignores_a_path_outside_the_nucleus_packages(
    tmp_path: Path,
) -> None:
    """A Python file outside the nucleus packages is not a label literal target."""
    _write(
        tmp_path,
        "tests/src/nucleus_x/y.py",
        'console.say("one", label=f"{stage}: still running")\n',
    )

    scanned = repo_policy_pattern._label_literal(
        _tree(tmp_path), True, ("tests/src/nucleus_x/y.py",)
    )

    assert scanned.report.findings == ()


def test_message_wording_reports_a_semicolon_and_a_parenthesis(
    tmp_path: Path,
) -> None:
    """A semicolon and a parenthesis each report their call once."""
    _write(
        tmp_path,
        "src/module.py",
        "from nucleus_apply import console\n"
        "console.say('a; b')\n"
        "console.warn('did not take (continuing)')\n",
    )

    scanned = repo_policy_pattern._message_wording(
        _tree(tmp_path), True, ("src/module.py",)
    )

    assert [finding.message for finding in scanned.report.findings] == [
        (
            "src/module.py:2: nucleus message contains a semicolon, "
            "split it into another line or drop it"
        ),
        (
            "src/module.py:3: nucleus message contains a parenthesis, "
            "split it into another line or drop it"
        ),
    ]


def test_message_wording_ignores_a_third_party_passthrough(tmp_path: Path) -> None:
    """A child runner call is not a nucleus message."""
    _write(
        tmp_path,
        "src/nix.py",
        "from nucleus.core import stream\n"
        "stream.run(argv, display=stream.Display.LIVE, label='apply')\n",
    )

    scanned = repo_policy_pattern._message_wording(
        _tree(tmp_path), True, ("src/nix.py",)
    )

    assert scanned.report.findings == ()
    assert scanned.report.matched == 0


def test_message_wording_accepts_the_suppression_marker(tmp_path: Path) -> None:
    """A marker on the line above the call exempts it from the rule."""
    _write(
        tmp_path,
        "src/module.py",
        "# check-suppress:message_wording: the quoted upstream message\n"
        "console.say('upstream says: failed (exit 1)')\n",
    )

    scanned = repo_policy_pattern._message_wording(
        _tree(tmp_path), True, ("src/module.py",)
    )

    assert scanned.report.findings == ()
    assert scanned.report.matched == 1
    assert scanned.report.totals.suppressed == 1


def test_message_wording_reports_a_powershell_writer_literal(tmp_path: Path) -> None:
    """A PowerShell F1 writer's literal follows the same two checks."""
    _write(
        tmp_path,
        "src/apply.ps1",
        "Write-Host 'a; b'\nWrite-Output \"did not take (continuing)\"\n",
    )

    scanned = repo_policy_pattern._message_wording(
        _tree(tmp_path), True, ("src/apply.ps1",)
    )

    assert [finding.line for finding in scanned.report.findings] == [1, 2]


def test_message_wording_reports_every_console_helper(tmp_path: Path) -> None:
    """The console helpers outside the original set are scanned too."""
    _write(
        tmp_path,
        "src/module.py",
        "console.error_line('first; second')\n"
        "console.dry_run('did (a thing)')\n"
        "console.info('notice; here')\n"
        "console.report('x; y')\n"
        "_fail_with_output('(failed)')\n"
        "_emit('message; text', None)\n"
        "fail('label', 'message (detail)')\n",
    )

    scanned = repo_policy_pattern._message_wording(
        _tree(tmp_path), True, ("src/module.py",)
    )

    assert [finding.line for finding in scanned.report.findings] == [
        1,
        2,
        3,
        4,
        5,
        6,
        7,
    ]


def test_message_wording_resolves_mapping_constant_values(tmp_path: Path) -> None:
    """Mapping and plain dict constants resolve to every string value they hold."""
    _write(
        tmp_path,
        "src/module.py",
        "from types import MappingProxyType\n"
        "_HINTS: Mapping[str, str] = MappingProxyType({'a': 'one (two)', 'b': 'clean'})\n"
        "_OTHER = {'x': 'clean; text'}\n"
        "console.say(_HINTS[state])\n"
        "console.warn(_OTHER[key])\n",
    )

    scanned = repo_policy_pattern._message_wording(
        _tree(tmp_path), True, ("src/module.py",)
    )

    assert [finding.line for finding in scanned.report.findings] == [4, 5]


def test_message_wording_reports_local_console_helpers(tmp_path: Path) -> None:
    """The watchdog and step-report emitters are scanned as console writers."""
    _write(
        tmp_path,
        "src/nucleus_svc/watchdog.py",
        "_notice('a; b')\n_info('did (x)')\n",
    )
    _write(
        tmp_path,
        "src/checks/step.py",
        "report.print_step_error(context, 'failed; hard')\n"
        "report.print_step_message(context, 'done (clean)')\n"
        "report.print_message('nix pinning: unpinned (now)')\n",
    )

    scanned = repo_policy_pattern._message_wording(
        _tree(tmp_path),
        True,
        ("src/nucleus_svc/watchdog.py", "src/checks/step.py"),
    )

    assert [finding.line for finding in scanned.report.findings] == [1, 2, 1, 2, 3]


def test_message_wording_reports_exception_and_direct_write_literals(
    tmp_path: Path,
) -> None:
    """Exception text, literal writes, and constants written to a stream are messages."""
    _write(
        tmp_path,
        "src/module.py",
        "def explode() -> None:\n"
        '    raise ValueError("bad (value)")\n'
        'sys.stderr.write("warning; detail\\n")\n'
        '_WARNING = "constant (line)"\n'
        'sys.stderr.write(_WARNING + "\\n")\n'
        'print("plain (text)")\n',
    )

    scanned = repo_policy_pattern._message_wording(
        _tree(tmp_path), True, ("src/module.py",)
    )

    assert [finding.line for finding in scanned.report.findings] == [2, 3, 5, 6]


def test_message_wording_scans_only_message_keywords(tmp_path: Path) -> None:
    """A keyword carrying message text is scanned while a label keyword is not."""
    _write(
        tmp_path,
        "src/module.py",
        'console.say(message="a; b")\nconsole.say("clean", label="label; (x)")\n',
    )

    scanned = repo_policy_pattern._message_wording(
        _tree(tmp_path), True, ("src/module.py",)
    )

    assert [finding.line for finding in scanned.report.findings] == [1]


def test_message_wording_skips_a_label_first_argument(tmp_path: Path) -> None:
    """A literal label is not a message, whether bare or on an activation helper."""
    _write(
        tmp_path,
        "src/module.py",
        'output.emit("cmd; (x)", "clean")\n'
        'emit("cmd", "message (x)")\n'
        'fail("label; (x)", "clean")\n'
        'macos_support.fail("label", "message; text")\n',
    )

    scanned = repo_policy_pattern._message_wording(
        _tree(tmp_path), True, ("src/module.py",)
    )

    assert [finding.line for finding in scanned.report.findings] == [2, 4]


def test_message_wording_scans_a_step_fail_detail(tmp_path: Path) -> None:
    """A step's failure detail is message text, so its punctuation is scanned."""
    _write(
        tmp_path,
        "src/module.py",
        'step.fail("detail; text")\n',
    )

    scanned = repo_policy_pattern._message_wording(
        _tree(tmp_path), True, ("src/module.py",)
    )

    assert [finding.line for finding in scanned.report.findings] == [1]


def test_message_wording_skips_a_definition_default(tmp_path: Path) -> None:
    """A default in a helper definition is not a call message."""
    _write(
        tmp_path,
        "src/module.py",
        'def say(message: str = "a; (b)") -> None:\n    pass\n',
    )

    scanned = repo_policy_pattern._message_wording(
        _tree(tmp_path), True, ("src/module.py",)
    )

    assert scanned.report.findings == ()


def test_message_wording_reads_a_dsc_file(tmp_path: Path) -> None:
    """A DSC configuration's literal writer is scanned."""
    _write(
        tmp_path,
        "src/nucleus_windows/host/task.dsc.yml",
        "Write-Output 'a; b'\n",
    )

    scanned = repo_policy_pattern._message_wording(
        _tree(tmp_path), True, ("src/nucleus_windows/host/task.dsc.yml",)
    )

    assert [finding.line for finding in scanned.report.findings] == [1]


def test_message_wording_reads_profile_templates_and_every_ps_verb(
    tmp_path: Path,
) -> None:
    """A profile template and its warning, error, and log writers are scanned."""
    _write(
        tmp_path,
        "src/nucleus_utils/shell/profile.ps1.in",
        'Write-Warning "a; b"\n'
        'Write-Error "did (x)"\n'
        'Write-NucleusShellError "x; y"\n'
        "Write-NucleusShellLog -Message 'log; text'\n",
    )

    scanned = repo_policy_pattern._message_wording(
        _tree(tmp_path), True, ("src/nucleus_utils/shell/profile.ps1.in",)
    )

    assert [finding.line for finding in scanned.report.findings] == [1, 2, 3, 4]


def test_message_wording_exempts_the_bootstrap_powershell_helper(
    tmp_path: Path,
) -> None:
    """The bootstrap PowerShell helper keeps its text verbatim."""
    path = "src/nucleus_utils/shell/bootstrap-output.ps1"
    _write(tmp_path, path, "Write-Output 'a; b'\n")

    scanned = repo_policy_pattern._message_wording(_tree(tmp_path), True, (path,))

    assert scanned.report.findings == ()


def test_message_wording_accepts_a_marker_on_the_same_line(tmp_path: Path) -> None:
    """A marker on the finding line exempts both a Python call and a PowerShell line."""
    _write(
        tmp_path,
        "src/module.py",
        "console.say('a; b')  # check-suppress:message_wording: quoted upstream text\n",
    )
    _write(
        tmp_path,
        "src/apply.ps1",
        "Write-Warning 'a; b'  # check-suppress:message_wording: quoted upstream text\n",
    )

    scanned = repo_policy_pattern._message_wording(
        _tree(tmp_path),
        True,
        ("src/module.py", "src/apply.ps1"),
    )

    assert scanned.report.findings == ()
    assert scanned.report.totals.suppressed == 2


def test_removed_skip_mechanism_reports_any_scoped_file(tmp_path: Path) -> None:
    """Every readable scoped file is scanned, whatever its name."""
    _write(tmp_path, "tests/probe.py", f"value = '{_SKIP_TOKEN}'\n")
    runner = "src/nucleus_utils/shell/12-repo-policy-pattern.sh"
    _write(tmp_path, runner, f"{_SKIP_TOKEN}\n")

    scanned = repo_policy_pattern._removed_skip_mechanism(
        _tree(tmp_path), True, ("tests/probe.py", runner)
    )

    assert [finding.message for finding in scanned.report.findings] == [
        "tests/probe.py:1: removed skip mechanism '" + _SKIP_TOKEN + "'; declare "
        "applicability at registration (-Platform/-Mode/-Requires)",
        f"{runner}:1: removed skip mechanism '" + _SKIP_TOKEN + "'; declare "
        "applicability at registration (-Platform/-Mode/-Requires)",
    ]


def test_removed_skip_mechanism_reports_the_harness_skip_tokens(
    tmp_path: Path,
) -> None:
    """The harness skip tokens are reported, and a clean shell file stays silent."""
    _write(
        tmp_path,
        "tests/probe.sh",
        f'{_SKIP_ASSERTION_TOKEN} case-name case-reason\necho "${_SKIP_TALLY_TOKEN}"\n',
    )
    _write(tmp_path, "tests/clean.sh", "plain_function() { :; }\n")

    scanned = repo_policy_pattern._removed_skip_mechanism(
        _tree(tmp_path),
        True,
        ("tests/probe.sh", "tests/clean.sh"),
    )

    assert [finding.message for finding in scanned.report.findings] == [
        "tests/probe.sh:1: removed skip mechanism '" + _SKIP_ASSERTION_TOKEN + "'; "
        "declare applicability at registration (-Platform/-Mode/-Requires)",
        "tests/probe.sh:2: removed skip mechanism '" + _SKIP_TALLY_TOKEN + "'; "
        "declare applicability at registration (-Platform/-Mode/-Requires)",
    ]


@pytest.mark.parametrize("path", _CONVERTED_SKIP_MODULES)
def test_removed_skip_mechanism_covers_converted_script_modules(
    tmp_path: Path, path: str
) -> None:
    """Both scan modes keep the skip check on every converted script helper."""
    assert path in policy_paths.REMOVED_SKIP_PATHS
    _write(tmp_path, path, f"value = '{_SKIP_TOKEN}'\n")

    scanned = repo_policy_pattern._removed_skip_mechanism(
        _tree(tmp_path), True, (path,)
    )

    assert [finding.path for finding in scanned.report.findings] == [path]


def test_config_method_reads_the_shared_release_ages_path() -> None:
    """The pattern rule checks the release-ages file at the shared policy path."""
    assert repo_policy_pattern._CONFIG_FILES == (policy_paths.RELEASE_AGES,)


def test_removed_skip_mechanism_uses_the_shared_inventory_in_both_modes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The whole-tree pathspecs and scoped prefixes come from one shared inventory."""
    scoped_paths = tuple(
        f"{entry}probe" if entry.endswith("/") else entry
        for entry in policy_paths.REMOVED_SKIP_PATHS
    )
    for path in scoped_paths:
        _write(tmp_path, path, f"value = '{_SKIP_TOKEN}'\n")
    outside = "src/outside.py"
    _write(tmp_path, outside, f"value = '{_SKIP_TOKEN}'\n")
    calls = _stub_git(monkeypatch, tracked=scoped_paths)

    scoped = repo_policy_pattern._removed_skip_mechanism(
        _tree(tmp_path), True, (*scoped_paths, outside)
    )
    full = repo_policy_pattern._removed_skip_mechanism(_tree(tmp_path), False, ())

    assert calls == [
        (
            "git",
            "-C",
            str(tmp_path),
            "ls-files",
            "--",
            *repo_policy_pattern._SKIP_PATHSPECS,
        )
    ]
    assert repo_policy_pattern._SKIP_PATHSPECS == tuple(
        entry.removesuffix("/") for entry in policy_paths.REMOVED_SKIP_PATHS
    )
    assert repo_policy_pattern._SKIP_SCOPED_PREFIXES == policy_paths.REMOVED_SKIP_PATHS
    assert [finding.path for finding in scoped.report.findings] == list(scoped_paths)
    assert [finding.path for finding in full.report.findings] == list(scoped_paths)


def test_removed_skip_mechanism_skips_a_tracked_symlink_to_a_directory(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A symlinked directory is not a file to read, so the scan skips it."""
    (tmp_path / "tests" / "default").mkdir(parents=True)
    (tmp_path / "tests" / "link").symlink_to("default")
    _stub_git(monkeypatch, ("tests/link",))

    scanned = repo_policy_pattern._removed_skip_mechanism(_tree(tmp_path), False, ())

    assert scanned.report.findings == ()


def test_nix_file_structure_reports_both_layout_violations(tmp_path: Path) -> None:
    """A file beside its directory and a file named after its parent both fail."""
    _write(tmp_path, "src/testmod.nix", "")
    (tmp_path / "src" / "testmod").mkdir()
    _write(tmp_path, "src/mymod/mymod.nix", "")

    scanned = repo_policy_pattern._nix_file_structure(
        _tree(tmp_path), True, ("src/testmod.nix", "src/mymod/mymod.nix")
    )

    assert [finding.message for finding in scanned.report.findings] == [
        (
            "nix file structure: 'src/testmod.nix' exists alongside directory "
            "'src/testmod/' — move to 'src/testmod/default.nix' "
            "(nix-authoring.instructions.md)"
        ),
        (
            "nix file structure: 'src/mymod/mymod.nix' has same name as parent "
            "directory — rename to 'default.nix' (nix-authoring.instructions.md)"
        ),
    ]


def test_log_capture_pair_reports_discard_then_merge_then_a_lone_stream(
    tmp_path: Path,
) -> None:
    """A file's findings keep the rule's order: discards, merges, alone streams."""
    _write(
        tmp_path,
        "src/service.nix",
        'merged = "*>>" + out;\n'
        'StandardOutPath = "/dev/null";\n'
        'StandardErrorPath = "/dev/null";\n',
    )
    _write(tmp_path, "src/lone.nix", 'StandardOutPath = "/tmp/out";\n')

    scanned = repo_policy_pattern._log_capture_pair(
        _tree(tmp_path), True, ("src/service.nix", "src/lone.nix")
    )

    messages = [finding.message for finding in scanned.report.findings]
    assert messages == [
        (
            "log capture pair: 'src/service.nix:2:StandardOutPath = \"/dev/null\";' "
            "discards a stream to /dev/null; capture stdout.log and stderr.log "
            "instead (output-handling.instructions.md)"
        ),
        (
            "log capture pair: 'src/service.nix:3:StandardErrorPath = "
            '"/dev/null";\' discards a stream to /dev/null; capture stdout.log and '
            "stderr.log instead (output-handling.instructions.md)"
        ),
        (
            "log capture pair: 'src/service.nix:1:merged = \"*>>\" + out;' merges "
            "stdout and stderr; use 1>> and 2>> into stdout.log and stderr.log"
        ),
        (
            "log capture pair: 'src/lone.nix' declares only one of "
            "StandardOutPath/StandardErrorPath; declare both or neither"
        ),
    ]


def test_envrc_ban_reports_root_and_nested_files_but_prunes_git(
    tmp_path: Path,
) -> None:
    """Every working-tree ``.envrc`` fails, except one inside the pruned ``.git``."""
    _write(tmp_path, ".envrc", "")
    _write(tmp_path, "sub/.envrc", "")
    _write(tmp_path, ".git/.envrc", "")

    scanned = repo_policy_pattern._envrc_ban(_tree(tmp_path), False, ())

    assert sorted(finding.path for finding in scanned.report.findings) == [
        ".envrc",
        "sub/.envrc",
    ]


def test_prompt_template_contract_reports_a_missing_slot_and_a_vscode_variable(
    tmp_path: Path,
) -> None:
    """A template without a slot discards typed text; ``${input:...}`` never expands."""
    _write(tmp_path, ".agents/prompts/slot.prompt.md", "Do the thing with $1.\n")
    _write(tmp_path, ".agents/prompts/plain.prompt.md", "Do the thing.\n")
    _write(tmp_path, ".agents/prompts/vscode.prompt.md", "Use ${input:target} now.\n")

    scanned = repo_policy_pattern._prompt_template_contract(
        _tree(tmp_path),
        True,
        (
            ".agents/prompts/slot.prompt.md",
            ".agents/prompts/plain.prompt.md",
            ".agents/prompts/vscode.prompt.md",
        ),
    )

    assert [finding.message for finding in scanned.report.findings] == [
        (
            ".agents/prompts/plain.prompt.md: no argument slot; text typed after the "
            "command is discarded"
        ),
        (
            ".agents/prompts/vscode.prompt.md: VS Code ${input:...} cannot expand; "
            "use $1, $@, or ${N:-default}"
        ),
        (
            ".agents/prompts/vscode.prompt.md: no argument slot; text typed after the "
            "command is discarded"
        ),
    ]


def test_prompt_template_contract_accepts_a_balanced_child_prompt_block(
    tmp_path: Path,
) -> None:
    """A balanced marker pair is not a violation, and the rule prints its pass line."""
    _write(tmp_path, ".agents/prompts/one.prompt.md", "Do the thing with $1.\n")
    _write(
        tmp_path,
        "src/users/default/agents/instructions/standing-orders.instructions.md",
        "<!-- child-prompt-block:begin -->\nblock\n<!-- child-prompt-block:end -->\n",
    )

    scanned = repo_policy_pattern._prompt_template_contract(
        _tree(tmp_path), True, (".agents/prompts/one.prompt.md",)
    )

    assert scanned.report.findings == ()
    assert scanned.passed == "prompt template contract passed."


def test_prompt_template_contract_reports_an_unbalanced_child_prompt_block(
    tmp_path: Path,
) -> None:
    """An opened block with no end marker fails and names the policy file."""
    _write(tmp_path, ".agents/prompts/one.prompt.md", "Do the thing with $@.\n")
    _write(
        tmp_path,
        "src/users/default/agents/instructions/standing-orders.instructions.md",
        "<!-- child-prompt-block:begin -->\nblock\n",
    )

    scanned = repo_policy_pattern._prompt_template_contract(
        _tree(tmp_path), True, (".agents/prompts/one.prompt.md",)
    )

    assert [finding.message for finding in scanned.report.findings] == [
        (
            "src/users/default/agents/instructions/standing-orders.instructions.md: "
            "child-prompt-block markers are unbalanced"
        )
    ]
    assert scanned.report.findings[0].path == (
        "src/users/default/agents/instructions/standing-orders.instructions.md"
    )


def test_prompt_template_contract_scans_the_user_prompts_directory(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A whole-tree run reads both directories, and a missing policy file passes."""
    _stub_git(monkeypatch)
    _write(tmp_path, ".agents/prompts/one.prompt.md", "Use $1.\n")
    _write(tmp_path, "src/users/default/agents/prompts/two.prompt.md", "No slot.\n")

    scanned = repo_policy_pattern._prompt_template_contract(_tree(tmp_path), False, ())

    assert [finding.message for finding in scanned.report.findings] == [
        (
            "src/users/default/agents/prompts/two.prompt.md: no argument slot; text "
            "typed after the command is discarded"
        )
    ]


def test_prompt_template_contract_needs_a_template_in_a_whole_tree_run(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A whole-tree run with neither directory fails instead of passing green."""
    _stub_git(monkeypatch)
    _write(
        tmp_path,
        "src/users/default/agents/instructions/standing-orders.instructions.md",
        "<!-- child-prompt-block:begin -->\nblock\n<!-- child-prompt-block:end -->\n",
    )

    scanned = repo_policy_pattern._prompt_template_contract(_tree(tmp_path), False, ())

    assert [finding.message for finding in scanned.report.findings] == [
        (
            "no prompt templates found under .agents/prompts or "
            "src/users/default/agents/prompts"
        )
    ]
    assert scanned.report.findings[0].path == ".agents/prompts"


def test_python_interpreter_policy_reports_a_python3_shebang(tmp_path: Path) -> None:
    """An extensionless script whose shebang names python3 fails the policy."""
    _write(tmp_path, "src/probe", "#!/usr/bin/env python3\nvalue = 1\n")

    scanned = repo_policy_pattern._python_interpreter_policy(
        _tree(tmp_path), True, ("src/probe",)
    )

    assert [finding.message for finding in scanned.report.findings] == [
        (
            "python interpreter policy: 'src/probe:1' uses a python3 shebang; use "
            "'#!/usr/bin/env python'"
        )
    ]


def test_python_interpreter_policy_needs_a_reason_for_the_future_import(
    tmp_path: Path,
) -> None:
    """The future import fails alone and passes when its line carries ``# WHY:``."""
    future = "from " + "__future__ import annotations\n"
    _write(tmp_path, "src/plain.py", future)
    _write(tmp_path, "src/reasoned.py", f"{future.rstrip()}  # WHY: forward ref\n")

    scanned = repo_policy_pattern._python_interpreter_policy(
        _tree(tmp_path), True, ("src/plain.py", "src/reasoned.py")
    )

    assert [finding.path for finding in scanned.report.findings] == ["src/plain.py"]


def test_python_interpreter_policy_scans_a_non_env_shebang(tmp_path: Path) -> None:
    """Any python shebang selects the script and a python3 shebang is reported."""
    future = "from " + "__future__ import annotations\n"
    _write(tmp_path, "src/probe", f"#!/usr/bin/python3\n{future}")

    scanned = repo_policy_pattern._python_interpreter_policy(
        _tree(tmp_path), True, ("src/probe",)
    )

    assert [finding.message for finding in scanned.report.findings] == [
        (
            "python interpreter policy: 'src/probe:1' uses a python3 shebang; use "
            "'#!/usr/bin/env python'"
        ),
        (
            "python interpreter policy: 'src/probe:2' imports annotations from "
            "__future__ without a '# WHY:' reason; remove the import or name the "
            "forward reference"
        ),
    ]


def test_python_interpreter_policy_reports_a_python3_invocation(
    tmp_path: Path,
) -> None:
    """A shipped script that runs python3 fails; probes and comments pass."""
    _write(
        tmp_path,
        "src/nucleus_utils/shell/probe.sh",
        "#!/usr/bin/env bash\n"
        "# python3 is mentioned here\n"
        "candidate=python3\n"
        "for name in python3 python; do :; done\n"
        "if command -v python3; then :; fi\n"
        "python3 -c 'print(1)'\n"
        'result="$(python3 helper.py)"\n',
    )
    _write(
        tmp_path,
        "scripts/bootstrap.sh",
        "for candidate in python3.14 python3 python; do :; done\n",
    )

    scanned = repo_policy_pattern._python_interpreter_policy(
        _tree(tmp_path),
        True,
        ("src/nucleus_utils/shell/probe.sh", "scripts/bootstrap.sh"),
    )

    assert [finding.message for finding in scanned.report.findings] == [
        (
            "python interpreter policy: 'src/nucleus_utils/shell/probe.sh:6' uses a python3 "
            "invocation; use 'python'"
        ),
        (
            "python interpreter policy: 'src/nucleus_utils/shell/probe.sh:7' uses a python3 "
            "invocation; use 'python'"
        ),
    ]


@pytest.mark.parametrize(
    ("path", "line"),
    [
        ("src/nucleus_utils/shell/probe.sh", "   python3 script.py"),
        ("src/nucleus_utils/shell/probe.sh", "xargs -0 python3 script.py"),
        ("src/nucleus_utils/shell/probe.sh", "find . -exec python3 {} +"),
        ("src/nucleus_utils/shell/probe.sh", "env -S 'python3 -c print(1)'"),
        ("src/nucleus_utils/shell/probe.sh", "sudo -u root python3 script.py"),
        ("src/nucleus_utils/shell/probe.sh", "command -p python3 script.py"),
        ("src/nucleus_utils/shell/probe.sh", "exec python3 script.py"),
        ("src/nucleus_utils/shell/probe.ps1", '& "python3.exe" script.py'),
        ("src/nucleus_windows/platform/Probe.psm1", "python3 script.py"),
        ("src/nucleus_utils/shell/probe.ps1.in", "python3 script.py"),
    ],
    ids=(
        "leading-whitespace",
        "xargs",
        "find-exec",
        "env-split-string",
        "sudo",
        "command-p",
        "exec",
        "powershell-exe",
        "psm1",
        "powershell-template",
    ),
)
def test_python_interpreter_policy_reports_a_wrapped_python3_invocation(
    tmp_path: Path, path: str, line: str
) -> None:
    """Every shipped command wrapper and PowerShell suffix reaches the policy."""
    _write(tmp_path, path, f"{line}\n")

    scanned = repo_policy_pattern._python_interpreter_policy(
        _tree(tmp_path), True, (path,)
    )

    assert [finding.message for finding in scanned.report.findings] == [
        f"python interpreter policy: '{path}:1' uses a python3 invocation; use 'python'"
    ]


def test_python_interpreter_policy_keeps_fixtures_and_shell_wrappers_unscanned(
    tmp_path: Path,
) -> None:
    """Fixture scripts and the deliberate PowerShell wrapper stay outside policy."""
    _write(tmp_path, "tests/fixtures/probe.sh", "python3 script.py\n")
    _write(tmp_path, "src/nucleus_utils/shell/profile.ps1.in", "python3 script.py\n")

    scanned = repo_policy_pattern._python_interpreter_policy(
        _tree(tmp_path),
        True,
        ("tests/fixtures/probe.sh", "src/nucleus_utils/shell/profile.ps1.in"),
    )

    assert not scanned.report.findings


def test_python_target_accepts_any_python_shebang(tmp_path: Path) -> None:
    """An extensionless script is a target whichever interpreter its shebang names."""
    _write(tmp_path, "src/bare", "#!/usr/bin/python\nvalue = 1\n")
    _write(tmp_path, "src/three", "#!/usr/bin/python3\nvalue = 1\n")
    _write(tmp_path, "src/env", "#!/usr/bin/env python3\nvalue = 1\n")
    _write(tmp_path, "src/shell", "#!/bin/sh\nvalue = 1\n")
    _write(tmp_path, "src/name.with.dots", "#!/usr/bin/env python3\nvalue = 1\n")
    tree = _tree(tmp_path)

    assert [
        repo_policy_pattern._python_target(tree, path)
        for path in ("src/bare", "src/three", "src/env")
    ] == [True, True, True]
    assert not repo_policy_pattern._python_target(tree, "src/shell")
    assert not repo_policy_pattern._python_target(tree, "src/name.with.dots")


def test_instruction_skill_scope_reads_only_the_top_level_instructions(
    tmp_path: Path,
) -> None:
    """A user-scope skill path fails at the top level and is unseen one level down."""
    _write(
        tmp_path,
        ".agents/instructions/top.instructions.md",
        "See src/users/default/agents/skills/probe/SKILL.md.\n",
    )
    _write(
        tmp_path,
        ".agents/instructions/sub/nested.instructions.md",
        "See src/users/default/agents/skills/probe/SKILL.md.\n",
    )

    scanned = repo_policy_pattern._instruction_skill_scope(_tree(tmp_path), False, ())

    assert [finding.message for finding in scanned.report.findings] == [
        (
            "instruction skill scope: '.agents/instructions/top.instructions.md:1' "
            "references src/users/default/agents/skills/; use .agents/skills/ instead "
            "(agents-and-skills.instructions.md)"
        )
    ]


def test_curl_provisioning_reports_a_fetch_command_but_not_a_comment(
    tmp_path: Path,
) -> None:
    """A token carrying ``curl`` is a fetch command; a comment only describes it."""
    _write(
        tmp_path,
        "src/nucleus_utils/shell/fetch.sh",
        "# curl is banned here\ncurl -fsSL https://example.com\n",
    )

    scanned = repo_policy_pattern._curl_artifact_provisioning(
        _tree(tmp_path), True, ("src/nucleus_utils/shell/fetch.sh",)
    )

    assert [finding.message for finding in scanned.report.findings] == [
        (
            "curl provisioning: 'src/nucleus_utils/shell/fetch.sh:2' invokes curl in "
            "src/nucleus_utils/shell/; use pkgs.fetchurl with a pinned SRI hash in "
            "src/lockfiles/lockfile.json (nix-authoring.instructions.md)"
        )
    ]


def test_yaml_extension_reports_repo_owned_yaml_and_exempts_sops_and_why(
    tmp_path: Path,
) -> None:
    """An upstream ``.yaml`` fails unless required or carrying a written reason."""
    _write(tmp_path, "src/plain.yaml", "value: 1\n")
    _write(tmp_path, "src/reasoned.yaml", "# WHY: upstream default\nvalue: 1\n")
    _write(tmp_path, ".sops.yaml", "creation_rules: []\n")

    scanned = repo_policy_pattern._yaml_extension(
        _tree(tmp_path),
        True,
        ("src/plain.yaml", "src/reasoned.yaml", ".sops.yaml"),
    )

    assert [finding.message for finding in scanned.report.findings] == [
        (
            "yaml extension policy: 'src/plain.yaml' is repo-owned .yaml; rename to "
            ".yml or add a # WHY: exception comment"
        )
    ]


def test_yaml_extension_reports_only_the_yaml_files_git_tracks(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A whole-tree run reads the index, so an untracked ``.yaml`` passes."""
    _write(tmp_path, "bad.yaml", "value: 1\n")
    calls = _stub_git(monkeypatch)

    untracked = repo_policy_pattern._yaml_extension(_tree(tmp_path), False, ())

    assert untracked.report.findings == ()
    assert calls == [("git", "-C", str(tmp_path), "ls-files", "--", "*.yaml")]

    _stub_git(monkeypatch, tracked=("bad.yaml",))
    tracked = repo_policy_pattern._yaml_extension(_tree(tmp_path), False, ())

    assert [finding.message for finding in tracked.report.findings] == [
        (
            "yaml extension policy: 'bad.yaml' is repo-owned .yaml; rename to "
            ".yml or add a # WHY: exception comment"
        )
    ]


def test_fixture_shape_reports_a_home_path_on_any_line(tmp_path: Path) -> None:
    """A home path on a later line fails as much as one on the first line."""
    _write(
        tmp_path,
        "tests/fixtures/home.txt",
        "relative/path\npath /Users/probe/file\n",
    )
    _write(
        tmp_path,
        "tests/fixtures/other-home.txt",
        "clean\nlast /home/probe/file\n",
    )
    _write(tmp_path, "tests/fixtures/first-line.txt", "path /Users/probe/file\n")
    _write(tmp_path, "tests/fixtures/clean.txt", "relative/path\n")

    scanned = repo_policy_pattern._fixture_shape(
        _tree(tmp_path),
        True,
        (
            "tests/fixtures/home.txt",
            "tests/fixtures/other-home.txt",
            "tests/fixtures/first-line.txt",
            "tests/fixtures/clean.txt",
        ),
    )

    assert [finding.message for finding in scanned.report.findings] == [
        (
            "tests/fixtures/home.txt: fixture contains an absolute home path; store a "
            "repo-relative form"
        ),
        (
            "tests/fixtures/other-home.txt: fixture contains an absolute home path; "
            "store a repo-relative form"
        ),
        (
            "tests/fixtures/first-line.txt: fixture contains an absolute home path; "
            "store a repo-relative form"
        ),
    ]


def test_fixture_shape_exempts_the_user_registry_home_directory_fixture(
    tmp_path: Path,
) -> None:
    """The user-registry fixture models host-keyed home directories as data."""
    fixture = "tests/fixtures/user-registry/src/users/test-user/profile.json"
    _write(
        tmp_path,
        fixture,
        '{\n  "homeDirectory": {\n    "MacBook": "/Users/test-user",\n'
        '    "NixOS": "/home/test-user"\n  }\n}\n',
    )

    scanned = repo_policy_pattern._fixture_shape(_tree(tmp_path), True, (fixture,))

    assert scanned.report.findings == ()


def test_fixture_shape_full_mode_scans_nested_fixtures_and_exempts_user_registry(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A whole-tree run scans every tracked nested fixture except the exempt subtree."""
    exempt = "tests/fixtures/user-registry/src/users/test-user/profile.json"
    nested = "tests/fixtures/nested/deep/profile.json"
    _write(
        tmp_path,
        exempt,
        '{"homeDirectory": {"MacBook": "/Users/test-user", "NixOS": "/home/test-user"}}\n',
    )
    _write(tmp_path, nested, '{\n  "home": "/home/probe/file"\n}\n')
    calls = _stub_git(monkeypatch, tracked=(exempt, nested))

    scanned = repo_policy_pattern._fixture_shape(_tree(tmp_path), False, ())

    assert calls == [("git", "-C", str(tmp_path), "ls-files", "--", "tests/fixtures/*")]
    assert [finding.message for finding in scanned.report.findings] == [
        (
            f"{nested}: fixture contains an absolute home path; store a "
            "repo-relative form"
        )
    ]


def test_fixture_shape_allows_an_equals_sign_in_a_fixture_name(
    tmp_path: Path,
) -> None:
    """A fixture basename with ``=`` is ordinary data when no consumer bans it."""
    _write(tmp_path, "tests/fixtures/probe=one.txt", "value\n")

    scanned = repo_policy_pattern._fixture_shape(
        _tree(tmp_path), True, ("tests/fixtures/probe=one.txt",)
    )

    assert scanned.report.findings == ()
