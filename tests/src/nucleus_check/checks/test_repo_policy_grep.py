"""Tests for step 11: the grep-heavy repository policy rules.

Each test builds a ``tmp_path`` tree and drives one sub-check, so the
repository's own files never decide a result. The regression pins cover the
two-character command, the per-file reset of the case state, the embedded awk
body, the continuation line, and the acceptance rules of the suppression audit.
"""

from collections.abc import Mapping
from pathlib import Path

import pytest

from nucleus.core import stream
from nucleus.core.process import Completed
from nucleus.core.steps import Mode
from nucleus_check.checks import registered, repo_policy_grep
from nucleus_check.registration import StepContext
from tests.src.nucleus_check.checks._steps import completed, make_context

"""Public API of this test module (empty)."""
__all__ = ()

"""The sub-checks in the step's declared order, with their pass lines."""
_EXPECTED = (
    (
        "activation tool resolution",
        "all activation scripts use resolved tool paths.",
    ),
    ("suppression audit", "0 script files in scope — nothing to audit."),
    ("cloud-mount invariants", "no cloud-mount invariant violations found."),
    (
        "service supervision invariants",
        "no service supervision invariant violations found.",
    ),
)

"""The three thresholds a clean health library defines."""
_CLEAN_HEALTH_LIBRARY = (
    "_LOOP_RESTARTS = 3\n_LOOP_CONSECUTIVE = 2\n_WARN_RESTARTS = 1\n"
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


def _clean_tree(root: Path) -> None:
    """Create the smallest tree every sub-check reports nothing on."""
    _write(root, "src/nucleus_svc/daemons.py", '"""The mount daemons."""\n')
    _write(root, "src/nucleus_utils/shell/daemon.sh", "#!/usr/bin/env bash\n:\n")
    _write(root, "src/nucleus_macos/host/homebrew.nix", 'casks = [ "fuse-t" ];\n')
    _write(root, "src/nucleus_svc/health_records.py", _CLEAN_HEALTH_LIBRARY)


def _stub_git(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, ...]]:
    """Answer git from an empty index and report the root as outside a work tree.

    A stub keeps the walked file lists independent of the fixture's own git
    state: ``rev-parse`` reading false makes the ignore filter pass every path
    through, which is the deny list's contract outside a work tree.
    """
    calls: list[tuple[str, ...]] = []

    def fake_run(
        argv: tuple[str, ...],
        **_options: Mapping[str, str] | Path | float | bool | None,
    ) -> Completed:
        """Record ``argv`` and answer the git queries the scans make."""
        recorded = tuple(argv)
        calls.append(recorded)
        if "rev-parse" in recorded:
            return completed(stdout="false\n")
        if "ls-files" in recorded:
            return completed(stdout="")
        raise AssertionError(f"unexpected child: {recorded}")

    monkeypatch.setattr(stream, "run", fake_run)
    return calls


def _full(tmp_path: Path) -> tuple[StepContext, tuple[str, ...]]:
    """Return a whole-tree context and no caller paths."""
    return make_context(tmp_path, number=11), ()


def _scoped(tmp_path: Path, *paths: str) -> tuple[StepContext, tuple[str, ...]]:
    """Return a scoped context naming ``paths``."""
    return make_context(tmp_path, number=11, has_args=True), paths


def _messages(scanned: repo_policy_grep._Scanned) -> tuple[str, ...]:
    """Return one scan's reported messages."""
    return tuple(finding.message for finding in scanned.report.findings)


# --- the step as a whole ------------------------------------------------------


def test_a_clean_tree_passes_every_sub_check(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Every sub-check prints its title and its pass line, then the verdict."""
    _clean_tree(tmp_path)
    _stub_git(monkeypatch)
    context, paths = _full(tmp_path)

    code = repo_policy_grep.run(context, paths)

    captured = capsys.readouterr()
    assert code == 0
    assert captured.err == ""
    lines: list[str] = []
    for title, passed in _EXPECTED:
        lines.append(f"check[11 Repository policy (grep-heavy)]: --- {title} ---")
        lines.append(f"check[11 Repository policy (grep-heavy)]: {passed}")
    lines.append(
        "check[11 Repository policy (grep-heavy)]: repository policy (grep-heavy) passed."
    )
    assert captured.out == "".join(f"{line}\n" for line in lines)


def test_a_finding_fails_the_whole_step(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """One sub-check's finding keeps the step red and prints its advice."""
    _clean_tree(tmp_path)
    _write(
        tmp_path,
        "src/probe.ps1",
        "$a = Get-Item 'p' -ErrorAction SilentlyContinue\n",
    )
    _stub_git(monkeypatch)
    context, paths = _full(tmp_path)

    code = repo_policy_grep.run(context, paths)

    captured = capsys.readouterr()
    assert code == 1
    assert captured.err == (
        "check[11 Repository policy (grep-heavy)]: error: ./src/probe.ps1:1 (-ErrorAction SilentlyContinue)\n"
        "check[11 Repository policy (grep-heavy)]: error: repository policy (grep-heavy) check failed\n"
    )
    assert (
        "check[11 Repository policy (grep-heavy)]:   add '# check-suppress:suppression_doc: reason' comment "
        "to explain intentional suppressions.\n" in captured.out
    )


def test_step_11_registers_under_its_step_number_and_mode() -> None:
    """Step 11 is registered with its number, display name, and ``any`` mode."""
    step = next(step for step in registered() if step.number == 11)

    assert step.name == "Repository policy (grep-heavy)"
    assert step.mode is Mode.ANY


def test_the_rule_table_is_the_declared_order() -> None:
    """The sub-checks report in the order the rule table declares them."""
    assert tuple(rule.title for rule in repo_policy_grep._RULES) == tuple(
        title for title, _ in _EXPECTED
    )


# --- activation tool resolution -----------------------------------------------


def test_activation_resolution_reports_a_two_character_command(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A bare two-character command is reported; nothing is too short to check."""
    _write(
        tmp_path, "src/nucleus_utils/shell/probe.sh", "#!/usr/bin/env bash\n  ip link\n"
    )
    _stub_git(monkeypatch)
    context, paths = _full(tmp_path)

    scanned = repo_policy_grep._activation_tool_resolution(context, paths)

    assert _messages(scanned) == (
        (
            "src/nucleus_utils/shell/probe.sh:2: bare external command 'ip' not resolved "
            "via store-path arg or PATH prepend"
        ),
    )


def test_activation_resolution_accepts_the_managed_nucleus_command(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The single nucleus binary sits beside the system tools, so it resolves."""
    _write(
        tmp_path,
        "src/nucleus_utils/shell/probe.sh",
        "#!/usr/bin/env bash\nnucleus apply\n",
    )
    _stub_git(monkeypatch)
    context, paths = _full(tmp_path)

    scanned = repo_policy_grep._activation_tool_resolution(context, paths)

    assert _messages(scanned) == ()
    assert scanned.passed == "all activation scripts use resolved tool paths."


def test_activation_resolution_rejects_a_bare_nucleus_utils_call(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A bare nucleus-utils call is not a managed command, so it is rejected."""
    _write(
        tmp_path,
        "src/nucleus_utils/shell/probe.sh",
        "#!/usr/bin/env bash\nnucleus-utils output say hi\n",
    )
    _stub_git(monkeypatch)
    context, paths = _full(tmp_path)

    scanned = repo_policy_grep._activation_tool_resolution(context, paths)

    assert _messages(scanned) == (
        (
            "src/nucleus_utils/shell/probe.sh:2: bare external command 'nucleus-utils' "
            "not resolved via store-path arg or PATH prepend"
        ),
    )


def test_activation_resolution_accepts_a_path_provided_tool(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A tool the script resolves by prepending its helper needs no store path."""
    _write(
        tmp_path,
        "src/nucleus_utils/shell/probe.sh",
        '#!/usr/bin/env bash\nPATH="${_ip_bin}:$PATH"\nip link\n',
    )
    _stub_git(monkeypatch)
    context, paths = _full(tmp_path)

    scanned = repo_policy_grep._activation_tool_resolution(context, paths)

    assert _messages(scanned) == ()
    assert scanned.passed == "all activation scripts use resolved tool paths."


def test_activation_resolution_resets_the_case_state_between_files(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """An unclosed case in one file must not blind the next file.

    The candidates are sorted by path, so the leaking file lives in ``agents/``,
    which precedes ``configs/``. Without the per-file reset the second file is
    skipped wholesale and the bare command disappears from the report.
    """
    _write(
        tmp_path,
        "src/nucleus_utils/shell/aaa-leak.sh",
        '#!/usr/bin/env bash\ncase "$_y" in\n  a) : ;;\n',
    )
    _write(
        tmp_path, "src/nucleus_utils/shell/probe.sh", "#!/usr/bin/env bash\n  ip link\n"
    )
    _stub_git(monkeypatch)
    context, paths = _full(tmp_path)

    scanned = repo_policy_grep._activation_tool_resolution(context, paths)

    assert _messages(scanned) == (
        (
            "src/nucleus_utils/shell/probe.sh:2: bare external command 'ip' not resolved "
            "via store-path arg or PATH prepend"
        ),
    )


def test_activation_resolution_survives_a_one_line_case(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A ``case ... esac`` on one line closes itself, so the next line is read."""
    _write(
        tmp_path,
        "src/nucleus_utils/shell/probe.sh",
        '#!/usr/bin/env bash\n  case "$_x" in a) _x=0 ;; esac\n  ip link\n',
    )
    _stub_git(monkeypatch)
    context, paths = _full(tmp_path)

    scanned = repo_policy_grep._activation_tool_resolution(context, paths)

    assert _messages(scanned) == (
        (
            "src/nucleus_utils/shell/probe.sh:3: bare external command 'ip' not resolved "
            "via store-path arg or PATH prepend"
        ),
    )


def test_activation_resolution_stops_at_an_unclosed_case(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A multi-line case keeps the rest of its file out of the scan.

    Once a line opens a multi-line ``case``, the scan enters a region it never
    leaves, so the bare command after ``esac`` is never read. Widening the scan
    belongs to a policy change, and this test is what makes that change visible.
    """
    _write(
        tmp_path,
        "src/nucleus_utils/shell/probe.sh",
        '#!/usr/bin/env bash\ncase "$_x" in\n  a) : ;;\nesac\nip link\n',
    )
    _stub_git(monkeypatch)
    context, paths = _full(tmp_path)

    scanned = repo_policy_grep._activation_tool_resolution(context, paths)

    assert _messages(scanned) == ()
    assert scanned.passed == "all activation scripts use resolved tool paths."


def test_activation_resolution_ignores_an_embedded_awk_body(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """An awk body passed to a resolved binary is program text, not shell.

    ``some_bare_tool`` is the positive control: an empty report would otherwise
    mean the scan read nothing rather than that the keywords were skipped.
    """
    _write(
        tmp_path,
        "src/nucleus_utils/shell/probe.sh",
        "#!/usr/bin/env bash\nsome_bare_tool /dev/null\n"
        '"$_t_awk_bin" \'\n'
        '  BEGIN { section = "" }\n'
        "  /x/ { next }\n"
        '  pos = index($0, "=")\n'
        '  sub(/^[^=]*/, "", $0)\n'
        "  print section\n"
        '\' "$_in"\n',
    )
    _stub_git(monkeypatch)
    context, paths = _full(tmp_path)

    scanned = repo_policy_grep._activation_tool_resolution(context, paths)

    messages = _messages(scanned)
    assert len(messages) == 1
    assert "bare external command 'some_bare_tool'" in messages[0]
    for token in ("sub", "print", "pos"):
        assert not any(f"'{token}'" in message for message in messages)


def test_activation_resolution_ignores_a_continuation_line(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A continued line is one command; its redirect is not a bare binary."""
    _write(
        tmp_path,
        "src/nucleus_utils/shell/probe.sh",
        "#!/usr/bin/env bash\n  some_tool arg1 \\\n"
        '    2>/dev/null || warn "no output"\n',
    )
    _stub_git(monkeypatch)
    context, paths = _full(tmp_path)

    scanned = repo_policy_grep._activation_tool_resolution(context, paths)

    messages = _messages(scanned)
    assert len(messages) == 1
    assert "bare external command 'some_tool'" in messages[0]
    assert not any("'null'" in message for message in messages)


def test_activation_resolution_reports_nothing_with_an_empty_scope(
    tmp_path: Path,
) -> None:
    """A scoped run with no shell script reports the empty scope it saw."""
    _write(tmp_path, "src/notes.md", "no scripts here\n")
    context, paths = _scoped(tmp_path, "src/notes.md")

    scanned = repo_policy_grep._activation_tool_resolution(context, paths)

    assert _messages(scanned) == ()
    assert scanned.passed == "0 activation scripts in scope — nothing to resolve."


# --- suppression audit --------------------------------------------------------


def test_suppression_audit_reports_an_undocumented_powershell_suppression(
    tmp_path: Path,
) -> None:
    """A PowerShell file names the pattern instead of echoing the line."""
    _write(
        tmp_path, "src/probe.ps1", "$a = Get-Item 'p' -ErrorAction SilentlyContinue\n"
    )
    context, paths = _scoped(tmp_path, "src/probe.ps1")

    scanned = repo_policy_grep._suppression_audit(context, paths)

    assert _messages(scanned) == ("src/probe.ps1:1 (-ErrorAction SilentlyContinue)",)


@pytest.mark.parametrize(
    "lines",
    (
        (
            "$a = Get-Item 'p' -ErrorAction SilentlyContinue # check-suppress:suppression_doc: probe",
        ),
        (
            "# check-suppress:suppression_doc: probe",
            "$a = Get-Item 'p' -ErrorAction SilentlyContinue",
        ),
    ),
)
def test_suppression_audit_accepts_an_annotated_site(
    tmp_path: Path, lines: tuple[str, ...]
) -> None:
    """The registered id documents its own line and the line below it."""
    _write(tmp_path, "src/probe.ps1", "".join(f"{line}\n" for line in lines))
    context, paths = _scoped(tmp_path, "src/probe.ps1")

    scanned = repo_policy_grep._suppression_audit(context, paths)

    assert _messages(scanned) == ()
    assert scanned.passed == "no undocumented error suppressions found."


def test_suppression_audit_ignores_a_comment_naming_the_pattern(
    tmp_path: Path,
) -> None:
    """A comment that explains a suppression it does not perform is not a site."""
    _write(
        tmp_path,
        "tests/probe.ps1",
        "# callers pass -ErrorAction SilentlyContinue deliberately\nGet-Item 'p'\n",
    )
    context, paths = _scoped(tmp_path, "tests/probe.ps1")

    scanned = repo_policy_grep._suppression_audit(context, paths)

    assert _messages(scanned) == ()


def test_suppression_audit_reports_the_annotation_that_documents_nothing(
    tmp_path: Path,
) -> None:
    """``| Out-Null`` has no registered id, so its annotation cannot accept it."""
    _write(
        tmp_path,
        "tests/probe.ps1",
        "Get-Item 'z' | Out-Null # check-suppress:suppression_doc: discarded\n",
    )
    context, paths = _scoped(tmp_path, "tests/probe.ps1")

    scanned = repo_policy_grep._suppression_audit(context, paths)

    assert _messages(scanned) == ("tests/probe.ps1:1 (| Out-Null)",)


def test_suppression_audit_reports_a_directive_without_a_reason(
    tmp_path: Path,
) -> None:
    """A shellcheck directive is documented by ``reason:``, not by a check id."""
    _write(
        tmp_path,
        "src/probe.sh",
        "#!/usr/bin/env bash\n"
        "# shellcheck disable=SC2086 # reason: word splitting is intended\n"
        "# shellcheck disable=SC2086\n",
    )
    context, paths = _scoped(tmp_path, "src/probe.sh")

    scanned = repo_policy_grep._suppression_audit(context, paths)

    assert _messages(scanned) == (
        "undoc_supp:src/probe.sh:3:# shellcheck disable=SC2086",
    )


def test_suppression_audit_keeps_the_shell_chain_out_of_powershell(
    tmp_path: Path,
) -> None:
    """``|| true`` is a shell suppression, not a PowerShell 7 chain operator."""
    _write(tmp_path, "src/probe.ps1", "Get-Item 'p' || true\n")
    context, paths = _scoped(tmp_path, "src/probe.ps1")

    scanned = repo_policy_grep._suppression_audit(context, paths)

    assert _messages(scanned) == ()


def test_suppression_audit_does_not_carry_an_annotation_between_files(
    tmp_path: Path,
) -> None:
    """An annotation documents the line below it in its own file, never another."""
    _write(
        tmp_path,
        "src/first.sh",
        "#!/usr/bin/env bash\n# check-suppress:suppression_doc: probe\n",
    )
    _write(tmp_path, "src/second.sh", "  probe_cmd || true\n")
    context, paths = _scoped(tmp_path, "src/first.sh", "src/second.sh")

    scanned = repo_policy_grep._suppression_audit(context, paths)

    assert _messages(scanned) == (
        "undoc_supp:src/second.sh:1:|| true:   probe_cmd || true",
    )


def test_suppression_audit_reports_a_shell_file_line(tmp_path: Path) -> None:
    """A shell file prints the label and then the line as written."""
    _write(tmp_path, "src/probe.sh", "#!/usr/bin/env bash\n  probe_cmd || true\n")
    context, paths = _scoped(tmp_path, "src/probe.sh")

    scanned = repo_policy_grep._suppression_audit(context, paths)

    assert _messages(scanned) == (
        "undoc_supp:src/probe.sh:2:|| true:   probe_cmd || true",
    )


def test_suppression_audit_reports_an_unregistered_annotation(tmp_path: Path) -> None:
    """A comment carrying an id nothing registered is exactly what it audits."""
    _write(tmp_path, "src/probe.sh", "#!/usr/bin/env bash\n# check-suppress:probe: x\n")
    context, paths = _scoped(tmp_path, "src/probe.sh")

    scanned = repo_policy_grep._suppression_audit(context, paths)

    assert _messages(scanned) == (
        "undoc_supp:src/probe.sh:2:# check-suppress:probe: x",
    )


def test_suppression_audit_exempts_only_four_patterns_under_tests(
    tmp_path: Path,
) -> None:
    """Four patterns may suppress freely under ``tests/``; three may not."""
    _write(
        tmp_path,
        "tests/probe.ps1",
        "$a = Get-Item 'p' -ErrorAction SilentlyContinue\n"
        "$b = & cmd /c ver 2>$null\n"
        "$null = Get-Item 'r'\n"
        "[void](Get-Item 'u')\n"
        "try { Get-Item 's' } catch {}\n"
        "Get-Item 'z' | Out-Null\n",
    )
    context, paths = _scoped(tmp_path, "tests/probe.ps1")

    scanned = repo_policy_grep._suppression_audit(context, paths)

    assert _messages(scanned) == (
        "tests/probe.ps1:5 (empty catch {})",
        "tests/probe.ps1:6 (| Out-Null)",
    )


# --- cloud-mount invariants ---------------------------------------------------


def test_cloud_mount_reports_a_backend_name_and_a_missing_declaration(
    tmp_path: Path,
) -> None:
    """A core file naming a backend and an undeclared cask are both violations."""
    _write(
        tmp_path,
        "src/nucleus_svc/daemons.py",
        '"""The mount daemons."""\n# macOS uses fuse-t here\n',
    )
    context, paths = _full(tmp_path)

    scanned = repo_policy_grep._cloud_mount_invariants(context, paths)

    assert _messages(scanned) == (
        (
            "src/nucleus_svc/daemons.py contains OS-specific FUSE/backend "
            "names (invariant violation: macfuse|fskit|WinFsp|fuse3|fuse-t)"
        ),
        (
            "no fuse-t declaration in src/nucleus_macos/host/homebrew.nix; macOS cloud "
            "mounts need the cask"
        ),
    )


def test_cloud_mount_reports_an_install_site(tmp_path: Path) -> None:
    """The mount path installs nothing: the cask is Nix-managed."""
    _clean_tree(tmp_path)
    _write(
        tmp_path,
        "src/nucleus_utils/shell/mount.sh",
        "#!/usr/bin/env bash\nbrew install --cask macfuse\n",
    )
    context, paths = _full(tmp_path)

    scanned = repo_policy_grep._cloud_mount_invariants(context, paths)

    assert _messages(scanned) == (
        (
            "found 1 FUSE-library install call sites; the mount path must install "
            "none (the cask is Nix-managed)"
        ),
    )


def test_cloud_mount_accepts_a_declared_and_backend_free_tree(tmp_path: Path) -> None:
    """A clean core file and a declared cask pass."""
    _clean_tree(tmp_path)
    context, paths = _full(tmp_path)

    scanned = repo_policy_grep._cloud_mount_invariants(context, paths)

    assert _messages(scanned) == ()
    assert scanned.passed == "no cloud-mount invariant violations found."


# --- service supervision invariants -------------------------------------------


def test_supervision_reports_a_second_threshold_definition(tmp_path: Path) -> None:
    """A threshold defined twice is a policy that can drift from the watchdog's."""
    _write(
        tmp_path,
        "src/nucleus_svc/health_records.py",
        _CLEAN_HEALTH_LIBRARY + "_LOOP_RESTARTS = 1\n",
    )
    context, paths = _full(tmp_path)

    scanned = repo_policy_grep._service_supervision_invariants(context, paths)

    assert _messages(scanned) == (
        (
            "src/nucleus_svc/health_records.py defines _LOOP_RESTARTS 2 "
            "times; loop thresholds must have exactly one source"
        ),
    )


def test_supervision_reports_an_outside_threshold_reference(tmp_path: Path) -> None:
    """A second reader of a threshold breaks the single owner."""
    _write(tmp_path, "src/nucleus_svc/health_records.py", _CLEAN_HEALTH_LIBRARY)
    _write(
        tmp_path,
        "src/nucleus_utils/shell/other.sh",
        "#!/usr/bin/env bash\necho $_LOOP_RESTARTS\n",
    )
    context, paths = _full(tmp_path)

    scanned = repo_policy_grep._service_supervision_invariants(context, paths)

    assert _messages(scanned) == (
        (
            "the loop thresholds are referenced outside "
            "src/nucleus_svc/health_records.py; they have one definition and one owner"
        ),
    )


def test_supervision_reports_a_per_service_loop_field(tmp_path: Path) -> None:
    """Loop protection is a property of the health record, never a service field."""
    _write(
        tmp_path,
        "src/nucleus_svc/services.json",
        '{\n  "$schema": "services.schema.json",\n'
        '  "probe": { "kind": "daemon", "loopLimit": 2 }\n}\n',
    )
    context, paths = _full(tmp_path)

    scanned = repo_policy_grep._service_supervision_invariants(context, paths)

    assert _messages(scanned) == (
        (
            "src/nucleus_svc/services.json declares a per-service loop/throttle/exempt "
            "field: probe: loopLimit"
        ),
        (
            "loop protection is uniform for every service; it must not become a "
            "per-service field"
        ),
    )


def test_supervision_reports_invalid_registry_json(tmp_path: Path) -> None:
    """An unreadable registry cannot prove the loop-policy invariants."""
    _write(tmp_path, "src/nucleus_svc/services.json", "{ not json\n")
    context, paths = _full(tmp_path)

    scanned = repo_policy_grep._service_supervision_invariants(context, paths)

    assert _messages(scanned) == (
        (
            "src/nucleus_svc/services.json is not valid JSON; cannot verify the "
            "loop-policy invariants"
        ),
    )


def test_supervision_reports_sleep_in_the_setup_script(tmp_path: Path) -> None:
    """A setup step that sleeps is a second retry owner."""
    _write(
        tmp_path,
        "src/nucleus_cloud/directories.py",
        "#!/usr/bin/env python\ntime.sleep(5)\n",
    )
    context, paths = _full(tmp_path)

    scanned = repo_policy_grep._service_supervision_invariants(context, paths)

    assert _messages(scanned) == (
        (
            "src/nucleus_cloud/directories.py sleeps; retry/backoff is "
            "owned by the platform manager (launchd KeepAlive, systemd "
            "Restart=always, the Windows task loop)"
        ),
    )


def test_supervision_accepts_a_single_owner(tmp_path: Path) -> None:
    """One library, one watchdog, and no per-service field pass."""
    _clean_tree(tmp_path)
    _write(
        tmp_path,
        "src/nucleus_svc/services.json",
        '{\n  "$schema": "services.schema.json",\n  "probe": { "kind": "daemon" }\n}\n',
    )
    context, paths = _full(tmp_path)

    scanned = repo_policy_grep._service_supervision_invariants(context, paths)

    assert _messages(scanned) == ()
    assert scanned.passed == "no service supervision invariant violations found."
