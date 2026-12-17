"""Step 13: the data-driven repository policy rules.

The shell step ran nine sub-checks and printed one ``--- <label> ---`` line per
rule, then the rule's findings, then either its own pass line or its failure
summary. Every rule keeps the shell function's file selection and its wording,
because the printed text is that step's output byte for byte. What the rules
share is the policy engine, :mod:`nucleus_check.policy`: the tree supplies the
file lists, the finding carries the located message, and the annotation reader
supplies the here-string citation window.

Two rules read the tree through git: the dummy-key scan reads ``git ls-files``,
and every pattern scan filters a working-tree walk through the gitignore rules,
which is what ``filter_gitignored`` did. The instruction byte cap stays a child,
because ``src/scripts/lib/instruction-byte-cap.py`` is the validator's single
source of truth and the PowerShell twin calls the same file.

The awk engine that carried the two pattern scans is gone: the 30-line heredoc
cap and the 10-line here-string cap (25 for a C# interop block) live in this
module now.
"""

import os
import re
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import cast

from nucleus.core import jsonio, process, roots
from nucleus.core.jsonio import JSON
from nucleus.core.platform_ import current_host
from nucleus.core.pssa import POWERSHELL_PATHSPECS
from nucleus.core.tree import split_lines
from nucleus_check import report
from nucleus_check.policy import (
    Finding,
    RuleReport,
    Suppressions,
    Tree,
    TreeError,
    collect,
)
from nucleus_check.registration import StepContext

"""Public API of this module."""
__all__ = ("run",)

"""One sub-check's printed title and its body, in the shell's declared order."""
type _Body = Callable[[StepContext, Tree, tuple[str, ...]], bool]


class _DataError(Exception):
    """A data file the rule must read is missing the shape the rule requires."""


"""The policy step files that carry a rule's own pattern text.

ref: allow-and-deny-lists.instructions.md#C5 -- self-references are dynamic
"""
_SELF_LEAVES = frozenset({Path(__file__).name})


def run(context: StepContext, paths: tuple[str, ...]) -> int:
    """Run every data-driven rule in the shell step's order and return the verdict.

    Each rule prints its title first, then its findings, then its own pass line
    or failure summary, exactly as ``run_policy_checks`` did. A rule that fails
    never stops the next one: the shell loop set a flag and continued, which is
    what keeps a run's findings complete. An input the rule cannot read is a
    failure of that rule alone, whether it is data of the wrong shape or a file
    the tree will not hand over.
    """
    tree = Tree.of(context)
    failed = False
    try:
        for title, body in _RULES:
            report.print_step_message(context, f"--- {title} ---")
            try:
                failed = body(context, tree, paths) or failed
            except (_DataError, TreeError) as error:
                report.print_step_error(context, str(error))
                failed = True
    except TreeError as error:
        report.print_step_error(context, str(error))
        return 1
    if failed:
        report.print_step_error(context, "repository policy (data-driven) check failed")
        return 1
    report.print_step_message(context, "repository policy (data-driven) passed.")
    return 0


# --- dummy key uniformity -----------------------------------------------------

"""The registry every hard-coded ``sk-`` literal must be declared in."""
_DUMMY_REGISTRY = "src/modules/dummy-keys.json"

"""A hard-coded API key literal, which may only be a registered dummy value.

WHY the length floor: the instructions teach a key's *shape* as `sk-nuc-`
followed by `<64 chars base64>`, and a bare prefix is four characters, so a
floor under that would read the documentation as five unregistered keys. Every
literal the rule exists for is longer: the registered test fixture is fifteen
characters past the prefix and a real key is sixty-four.
"""
_DUMMY_LITERAL = re.compile(r"\bsk-[A-Za-z0-9+/_-]{8,}")

"""The path prefixes whose files are not policy targets."""
_DUMMY_EXCLUDED_PREFIXES = ("src/secrets/", "vendor/", "tests/fixtures/")


def _dummy_key_uniformity(
    context: StepContext, tree: Tree, paths: tuple[str, ...]
) -> bool:
    """Report a hard-coded key literal that the registry does not declare."""
    if not (tree.root / _DUMMY_REGISTRY).is_file():
        report.print_step_error(
            context, f"dummy-key registry not found at {_DUMMY_REGISTRY}"
        )
        return True
    try:
        registered = _registered_dummy_values(tree)
    except _DataError:
        report.print_step_error(
            context, f"failed to read dummy-key registry {_DUMMY_REGISTRY}"
        )
        return True
    findings = _dummy_findings(tree, registered, _dummy_files(context, tree, paths))
    if findings:
        for finding in findings:
            report.print_step_error(context, finding.message)
        report.print_step_error(
            context,
            f"dummy key uniformity check failed with {len(findings)} error(s)",
        )
        return True
    report.print_step_message(context, "dummy key uniformity policy passed.")
    return False


def _registered_dummy_values(tree: Tree) -> frozenset[str]:
    """Return the ``dummyKeys`` values the registry declares."""
    payload = _load_object(tree, _DUMMY_REGISTRY)
    entries = payload.get("dummyKeys")
    if not isinstance(entries, Mapping):
        raise _DataError(f"{_DUMMY_REGISTRY}: missing the dummyKeys object")
    values: list[str] = []
    for name, entry in _object(entries, where=f"{_DUMMY_REGISTRY}: dummyKeys").items():
        value = _object(entry, where=f"{_DUMMY_REGISTRY}: {name}").get("value")
        if not isinstance(value, str):
            raise _DataError(f"{_DUMMY_REGISTRY}: {name} has no string value")
        values.append(value)
    return frozenset(values)


def _dummy_files(context: StepContext, tree: Tree, paths: tuple[str, ...]) -> list[str]:
    """Return the files whose key literals the registry must declare.

    A scoped run reads the caller's paths, and a whole-tree run reads the index
    the way ``git ls-files`` and the gitignore filter did.
    """
    if context.has_args:
        candidates = paths
    else:
        candidates = tree.tracked()
    return [
        path
        for path in candidates
        if not path.startswith(_DUMMY_EXCLUDED_PREFIXES)
        and not path.endswith(".schema.json")
        and _leaf(path) not in _SELF_LEAVES
    ]


def _dummy_findings(
    tree: Tree, registered: frozenset[str], files: Sequence[str]
) -> tuple[Finding, ...]:
    """Return one finding per unregistered literal, in file and line order."""
    findings: list[Finding] = []
    for path in files:
        location = tree.root / path
        if not location.exists():
            findings.append(_absent_listed("dummy key uniformity", path))
            continue
        if not location.is_file():
            continue
        for number, line in enumerate(tree.lines(path), start=1):
            for match in _DUMMY_LITERAL.finditer(line):
                literal = match.group(0)
                if literal in registered:
                    continue
                findings.append(
                    Finding(
                        rule="dummy key uniformity",
                        path=path,
                        line=number,
                        message=(
                            f"unregistered dummy API key literal '{literal}' at "
                            f"{path}:{number} (register it in "
                            f"{_DUMMY_REGISTRY} or use a registered value)"
                        ),
                    )
                )
    return tuple(findings)


# --- preflight install command policy ----------------------------------------

"""A preflight probe that offers an install command instead of failing hard."""
_PREFLIGHT_INSTALL = re.compile(r"Assert-ToolAvailable.*-InstallCommand")


def _preflight_install_commands(
    context: StepContext, tree: Tree, _paths: tuple[str, ...]
) -> bool:
    """Report a preflight probe that carries an install hint."""
    files = _powershell_files(context, tree)
    findings: list[Finding] = []
    for path in files:
        location = tree.root / path
        if not location.exists():
            findings.append(_absent_listed("preflight install command policy", path))
            continue
        if not location.is_file():
            continue
        for number, line in enumerate(tree.lines(path), start=1):
            if _PREFLIGHT_INSTALL.search(line) is None:
                continue
            findings.append(
                Finding(
                    rule="preflight install command policy",
                    path=path,
                    line=number,
                    message=f"{path}:{number}:{line}",
                )
            )
    if findings:
        for finding in findings:
            report.print_step_error(context, finding.message)
        report.print_step_message(
            context,
            "  Remove -InstallCommand parameters from Assert-ToolAvailable "
            "calls — preflight checks must hard-fail, not suggest install.",
        )
        return True
    report.print_step_message(context, "no preflight InstallCommand violations found.")
    return False


# --- agents policy ------------------------------------------------------------

"""The project instruction directory whose files owe valid frontmatter."""
_AGENTS_DIR = ".agents/instructions"

"""The instruction file suffix."""
_AGENTS_SUFFIX = "*.instructions.md"

"""The repository index that must link every instruction file."""
_AGENTS_MD = "AGENTS.md"

"""An instruction link in ``AGENTS.md``, in the shell's own pattern."""
_AGENTS_LINK = re.compile(r"\.agents/instructions/[a-z0-9-]+\.instructions\.md")

"""A frontmatter delimiter, which opens and closes the block by turn."""
_FRONTMATTER = re.compile(r"^---$")

"""A frontmatter field, which the awk reader matched at line start."""
_FIELD = re.compile(r"^(description|name|applyTo): *")


def _agents_policy(context: StepContext, tree: Tree, _paths: tuple[str, ...]) -> bool:
    """Report invalid frontmatter and dangling instruction links, index included."""
    errors: list[str] = []
    for path in tree.files((_AGENTS_DIR,), names=(_AGENTS_SUFFIX,)):
        lines = tree.lines(path)
        if not lines or _FRONTMATTER.search(lines[0]) is None:
            errors.append(f"{path}: missing YAML frontmatter opener")
            continue
        description = _frontmatter_field(lines, "description")
        name = _frontmatter_field(lines, "name")
        applies = _frontmatter_field(lines, "applyTo")
        if not description.startswith("Use when"):
            errors.append(f'{path}: description must start with "Use when"')
        if not name:
            errors.append(f"{path}: missing name frontmatter field")
        if not applies:
            errors.append(f"{path}: missing applyTo frontmatter field")
    present = (tree.root / _AGENTS_MD).is_file()
    missing = _missing_instruction_links(tree) if present else ()
    if not present:
        errors.append(f"{_AGENTS_MD}: not found")
    for message in errors:
        report.print_step_error(context, message)
    if missing:
        report.print_step_error(
            context, f"{_AGENTS_MD} references missing instruction files:"
        )
        for link in missing:
            report.print_step_error(context, f"  {link}")
    elif present:
        report.print_step_message(context, f"{_AGENTS_MD} instruction links resolve.")
    if errors or missing:
        count = len(errors) + (1 if missing else 0)
        report.print_step_error(
            context, f"agents policy check failed with {count} error(s)"
        )
        return True
    report.print_step_message(context, "agents policy passed.")
    return False


def _frontmatter_field(lines: Sequence[str], field: str) -> str:
    """Return one frontmatter field's value, read as the shell's awk read it.

    Only the first ``---`` block counts, the value is what follows the colon
    without its leading spaces, and one leading and one trailing double quote
    are removed. A field the block does not carry is empty.
    """
    block = 0
    for line in lines:
        if _FRONTMATTER.search(line) is not None:
            block += 1
            continue
        if block != 1:
            continue
        match = _FIELD.match(line)
        if match is None or match.group(1) != field:
            continue
        return line[match.end() :].strip('"')
    return ""


def _missing_instruction_links(tree: Tree) -> tuple[str, ...]:
    """Return the sorted instruction links ``AGENTS.md`` names but the tree lacks.

    The caller checks that the index exists first: an absent ``AGENTS.md`` is its
    own error, never an empty link set that would read as a pass.
    """
    links = sorted(set(cast("list[str]", _AGENTS_LINK.findall(tree.text(_AGENTS_MD)))))
    return tuple(link for link in links if not (tree.root / link).is_file())


# --- instruction byte cap -----------------------------------------------------

"""The shared validator, which both check twins call."""
_CAP_VALIDATOR = "src/scripts/lib/instruction-byte-cap.py"


def _instruction_byte_cap(
    context: StepContext, _tree: Tree, _paths: tuple[str, ...]
) -> bool:
    """Report the shared validator's verdict, which owns the 100000-byte cap."""
    completed = process.run(
        (
            sys.executable,
            str(context.repo_root / _CAP_VALIDATOR),
            str(context.repo_root),
        ),
        cwd=context.repo_root,
        env=context.environment(),
        timeout=context.remaining(),
        check=False,
        new_session=True,
    )
    if not completed.ok:
        for line in (*completed.stdout.splitlines(), *completed.stderr.splitlines()):
            if line:
                report.print_step_error(context, line)
        report.print_step_error(context, "instruction byte cap failed.")
        return True
    for line in completed.stdout.splitlines():
        if line:
            report.print_step_message(context, line)
    return False


# --- embedded content enforcement ---------------------------------------------

"""The directory whose shell scripts owe no oversized heredoc."""
_EMBEDDED_DIR = "src/scripts"

"""The shell step that carries heredoc pattern text of its own.

ref: allow-and-deny-lists.instructions.md#C5 -- self-references are dynamic
"""
_EMBEDDED_LEAVES = frozenset({"11-repo-policy-grep.sh"})

"""The heredoc content-line cap."""
_HEREDOC_LIMIT = 30

"""A heredoc opener, exactly the awk engine's pattern."""
_HEREDOC_OPENER = re.compile(r"""<<-?[ \t]*["'\\]?[A-Za-z_][A-Za-z0-9_]*""")

"""The opener's shape, which the engine stripped to leave the tag."""
_HEREDOC_PREFIX = re.compile(r"""^<<-?[ \t]*["'\\]?""")

"""The here-string content-line cap for a written value."""
_HERE_STRING_LIMIT = 10

"""The here-string content-line cap for a C# interop block."""
_INTEROP_LIMIT = 25

"""A here-string opener, which ends the line."""
_HERE_STRING_OPENER = re.compile(r"""@["'][ \t]*$""")

"""A command that writes here-string text to disk."""
_HERE_STRING_WRITE = re.compile(
    r"Set-Content|Add-Content|Out-File|Tee-Object|WriteAll|AppendAll"
)

"""A C# interop marker, which raises the cap to the interop limit."""
_HERE_STRING_INTEROP = re.compile(r"Add-Type|-TypeDefinition|-MemberDefinition")

"""The annotation id a here-string citation carries."""
_HERE_STRING_RULE = "embedded-content"

"""How many lines above an opener a citation may sit."""
_HERE_STRING_WINDOW = 10


def _embedded_content(context: StepContext, tree: Tree, paths: tuple[str, ...]) -> bool:
    """Report a heredoc whose body is longer than the embedded-content cap."""
    findings = _heredoc_findings(tree, _shell_scripts(context, tree, paths))
    if findings:
        for finding in findings:
            report.print_step_error(context, finding.message)
        report.print_step_message(
            context,
            "  Extract heredocs above 30 content lines to shared files — see "
            ".agents/instructions/embedded-content.instructions.md.",
        )
        return True
    report.print_step_message(context, "no embedded-content heredoc violations found.")
    return False


def _shell_scripts(
    context: StepContext, tree: Tree, paths: tuple[str, ...]
) -> tuple[str, ...]:
    """Return the shell scripts the heredoc scan reads.

    A scoped run keeps the caller's paths under ``src/scripts``; a whole-tree run
    walks that directory and applies the gitignore filter, as the shell walk did.
    The policy step that carries the pattern text is never a target.
    """
    if context.has_args:
        return tuple(
            path
            for path in paths
            if path.startswith(f"{_EMBEDDED_DIR}/")
            and path.endswith(".sh")
            and _leaf(path) not in _EMBEDDED_LEAVES
        )
    walked = tree.gitignored(
        tree.files((_EMBEDDED_DIR,), names=("*.sh",), exclude=("*/vendor/*",))
    )
    # WHY: the shell walk resolved from the checkout root, so its operands, and
    #   with them the awk engine's `$FILENAME`, were absolute paths. The scoped
    #   list keeps the caller's relative paths, as the shell's did.
    return tuple(
        f"{tree.root}/{path}" for path in walked if _leaf(path) not in _EMBEDDED_LEAVES
    )


def _heredoc_findings(tree: Tree, files: Sequence[str]) -> tuple[Finding, ...]:
    """Return one finding per heredoc over the cap, in file and line order.

    The scan is the awk engine's, state machine included: an opener is the first
    ``<<`` construct on a line, the body counts every line up to the closer, and
    a closer only closes the heredoc that is already open. The opener's tag is
    the matched construct with its ``<<``, dashes, spaces, and one optional
    quote removed, so a quoted delimiter is read by the bare word.
    """
    findings: list[Finding] = []
    for path in files:
        location = tree.root / path
        if not location.exists():
            findings.append(_absent_listed("embedded content enforcement", path))
            continue
        if not location.is_file():
            continue
        tag = ""
        dash = False
        start = 0
        body = 0
        inside = False
        for number, line in enumerate(tree.lines(path), start=1):
            if inside:
                if _heredoc_closes(line, tag, dash=dash):
                    inside = False
                    if body > _HEREDOC_LIMIT:
                        findings.append(
                            Finding(
                                rule="embedded content enforcement",
                                path=path,
                                line=start,
                                message=(
                                    f"{path}:{start}: heredoc {tag} has {body} "
                                    f"content lines (limit {_HEREDOC_LIMIT})"
                                ),
                            )
                        )
                else:
                    body += 1
                continue
            opener = _HEREDOC_OPENER.search(line)
            if opener is None:
                continue
            construct = opener.group(0)
            tag = _HEREDOC_PREFIX.sub("", construct)
            dash = construct[2:3] == "-"
            inside = True
            start = number
            body = 0
    return tuple(findings)


def _heredoc_closes(line: str, tag: str, *, dash: bool) -> bool:
    """Return whether ``line`` is the closer for ``tag``."""
    indent = r"[ \t]*" if dash else ""
    return re.fullmatch(rf"{indent}{re.escape(tag)}[ \t]*", line) is not None


def _here_string(context: StepContext, tree: Tree, _paths: tuple[str, ...]) -> bool:
    """Report a here-string over its cap that no policy citation accepts."""
    files = _powershell_files(context, tree)
    collected = _here_string_report(tree, files)
    if collected.findings:
        for finding in collected.findings:
            report.print_step_error(context, finding.message)
        report.print_step_message(
            context,
            "  Extract here-strings above 10 content lines to shared files — see "
            ".agents/instructions/embedded-content.instructions.md.",
        )
        return True
    report.print_step_message(context, "no PowerShell here-string violations found.")
    return False


def _powershell_files(context: StepContext, tree: Tree) -> tuple[str, ...]:
    """Return the PowerShell source files a scan reads.

    A scoped run reads the caller's PowerShell paths, which is what ``PS1_FILES``
    held; a whole-tree run walks every one outside ``vendor`` and ``.git`` and
    applies the gitignore filter. The selector is :data:`POWERSHELL_PATHSPECS`,
    so a ``.ps1.in`` template is read here rather than skipped.
    """
    if context.has_args:
        return context.powershell_paths
    walked = tree.gitignored(
        tree.files(
            (".",),
            names=POWERSHELL_PATHSPECS,
            exclude=("./vendor/*", "./.git/*"),
            prune=(".git",),
        )
    )
    return walked


def _here_string_report(tree: Tree, files: Sequence[str]) -> RuleReport:
    """Return the here-string findings, with the citations applied.

    A here-string counts as file content when it is a C# interop block (cap 25)
    or is written to disk through ``Set-Content``, ``Add-Content``, ``Out-File``,
    ``Tee-Object``, or an ``[IO.File]::WriteAll*``/``AppendAll*`` member call
    (cap 10); a script handed to a subprocess is skipped. The annotation sits
    within ten lines above the opener, which is the window the PowerShell twin
    applies, and a match it accepts stays counted. A listed file the tree does
    not hold is a finding of its own, and it has no annotation to read.
    """
    findings: list[Finding] = []
    present: list[str] = []
    for path in files:
        location = tree.root / path
        if not location.exists():
            findings.append(_absent_listed("PowerShell here-string enforcement", path))
            continue
        if not location.is_file():
            continue
        present.append(path)
        findings.extend(_here_string_findings(path, tree.lines(path)))
    suppressions = Suppressions.read(_HERE_STRING_RULE, present, tree=tree)
    return collect(
        "PowerShell here-string enforcement",
        findings,
        suppressions=suppressions,
        window=_HERE_STRING_WINDOW,
    )


def _here_string_findings(path: str, lines: Sequence[str]) -> list[Finding]:
    """Return one file's oversized here-strings, in opener order."""
    findings: list[Finding] = []
    previous = ""
    opener_line = 0
    body = 0
    closer = ""
    interop = False
    written = False
    inside = False
    for number, raw in enumerate(lines, start=1):
        line = raw.removesuffix("\r")
        if inside:
            if not line.startswith(closer):
                body += 1
                continue
            inside = False
            if _HERE_STRING_WRITE.search(line) is not None:
                written = True
            limit = _INTEROP_LIMIT if interop else _HERE_STRING_LIMIT
            if (interop or written) and body > limit:
                findings.append(
                    Finding(
                        rule="PowerShell here-string enforcement",
                        path=path,
                        line=opener_line,
                        message=(
                            f"{path}:{opener_line}: here-string with {body} "
                            f"content lines (limit {limit}) — extract to a "
                            "shared file per the embedded-content policy"
                        ),
                    )
                )
            previous = line
            continue
        opener = _HERE_STRING_OPENER.search(line)
        if opener is not None:
            opener_line = number
            body = 0
            closer = line[opener.start() + 1] + "@"
            interop = (
                _HERE_STRING_INTEROP.search(line) is not None
                or _HERE_STRING_INTEROP.search(previous) is not None
            )
            written = _HERE_STRING_WRITE.search(line) is not None
            inside = True
            previous = line
            continue
        previous = line
    return findings


# --- method-1 symlink resolution ----------------------------------------------

"""The deployed manifest, under the user root, that lists the method-1 trees."""
_MANIFEST = "method1-symlink-manifest.txt"

"""The link directory the manifest deliberately leaves out of a walked tree."""
_MANIFEST_SKIP = "extensions"

"""The store prefix a deployed link must never resolve into."""
_STORE = "/nix/store/"

"""The read-only source snapshot name suffix the store prefix is checked against."""
_SNAPSHOT = "-source"


def _method1_symlinks(
    context: StepContext, _tree: Tree, _paths: tuple[str, ...]
) -> bool:
    """Report a deployed method-1 symlink that resolves to a store snapshot."""
    manifest = _user_root() / _MANIFEST
    if not manifest.is_file():
        report.print_step_message(
            context, "no method-1 symlink manifest found — skipping."
        )
        return False
    repo_root = str(context.repo_root)
    checked = 0
    violations = 0
    for entry in split_lines(_read(manifest)):
        if not entry or entry.startswith("#"):
            continue
        if not entry.startswith("/"):
            report.print_step_error(
                context, f"method-1 manifest entry '{entry}' is not an absolute path"
            )
            violations += 1
            continue
        links, origin = _manifest_links(entry)
        for link in links:
            target = _readlink(link)
            checked += 1
            if target.startswith(f"{repo_root}/"):
                continue
            if _store_snapshot(target):
                report.print_step_error(
                    context,
                    f"method-1 symlink '{link}' resolves to read-only store "
                    f"snapshot: {target}",
                )
                violations += 1
            elif target.startswith(_STORE):
                report.print_step_warning(
                    context,
                    f"method-1 symlink '{link}' resolves into the Nix store: {target}",
                )
            elif origin == "explicit":
                report.print_step_warning(
                    context,
                    f"method-1 symlink '{link}' resolves outside live repo root: "
                    f"{target}",
                )
    if checked == 0:
        report.print_step_message(
            context,
            "0 deployed method-1 symlinks among the manifest entries — nothing to "
            "verify.",
        )
        return False
    if violations > 0:
        report.print_step_error(
            context,
            f"{violations} method-1 symlink(s) resolve to a read-only store "
            "snapshot instead of the live repo root",
        )
        return True
    report.print_step_message(
        context,
        f"verified {checked} method-1 symlink(s) resolve to live repo root "
        f"({repo_root})",
    )
    return False


def _store_snapshot(target: str) -> bool:
    """Return whether ``target`` is a store path whose first component is a snapshot.

    The shell matched ``/nix/store/*-source/*``, and a glob ``*`` never crosses a
    separator, so the ``-source`` suffix must end the first component.
    """
    if not target.startswith(_STORE):
        return False
    head, followed, _tail = target[len(_STORE) :].partition("/")
    return bool(followed) and head.endswith(_SNAPSHOT)


def _readlink(link: str) -> str:
    """Return what ``link`` points at, failing with the link when it cannot be read."""
    try:
        return os.readlink(link)
    except OSError as error:
        raise _DataError(f"{link}: cannot be read: {error}") from error


def _manifest_links(entry: str) -> tuple[list[str], str]:
    """Return the symlinks one manifest entry contributes, and how it was found.

    An entry that is itself a symlink is one explicit link. A directory entry is
    walked one level, as ``find -mindepth 1 -maxdepth 1 -type l`` did, and its
    ``extensions`` link is skipped.
    """
    path = Path(entry)
    if path.is_symlink():
        return [entry], "explicit"
    if not path.is_dir():
        return [], ""
    try:
        children = tuple(os.scandir(path))
    except OSError as error:
        raise _DataError(f"{entry}: cannot be listed: {error}") from error
    links = [
        f"{entry}/{child.name}"
        for child in children
        if child.name != _MANIFEST_SKIP and child.is_symlink()
    ]
    return links, "walked"


def _user_root() -> Path:
    """Return the nucleus USER root, derived the way the shell's helper derives it.

    ``derive_nucleus_user_root`` reads ``$HOME`` and the platform, not
    ``NUCLEUS_USER_ROOT``, so a host with that override still resolves the
    deployed manifest under the root activation wrote it to.
    """
    return roots.defaults(current_host()).user


# --- release age uniformity ---------------------------------------------------

# check-suppress:config-method: read at runtime by the check that compares the
# declared ages against the package managers' own settings; nothing is deployed
# to a host path, so there is no symlink, merge or writable-copy decision here.
"""The declarative release ages both package managers are checked against."""
_RELEASE_AGES = "src/modules/configs/release-ages.json"

"""The bun configurations that enforce ``minimumReleaseAge``."""
_BUN_FILES = (
    "src/users/default/bun/bunfig.toml",
    "src/users/default/pi/bunfig.toml",
)

"""The uv configuration that enforces its own release age."""
_UV_FILE = "src/users/default/uv/uv.toml"

"""The pi settings that pin the harness packages."""
_PI_SETTINGS = "src/users/default/pi/settings.json"

"""The lockfile whose presence gates the pi pin rule."""
_LOCKFILE = "src/lockfiles/lockfile.json"


def _release_age_uniformity(
    context: StepContext, tree: Tree, _paths: tuple[str, ...]
) -> bool:
    """Report a release age, or a pi pin set, that disagrees with its declaration."""
    if not (tree.root / _RELEASE_AGES).is_file():
        report.print_step_error(context, "release-ages.json not found")
        return True
    payload = _load_object(tree, _RELEASE_AGES)
    failed = False
    declared_bun = _declared(payload, "bun", "minimumReleaseAge")
    for name in _BUN_FILES:
        if not (tree.root / name).is_file():
            continue
        value = _numeric_assignment(tree, name, "minimumReleaseAge")
        if value != declared_bun:
            report.print_step_error(
                context,
                f"release age mismatch: {name} has "
                f"minimumReleaseAge={value}, declaration has {declared_bun}",
            )
            failed = True
    declared_uv = _declared(payload, "uv", "minimumReleaseAge")
    if declared_uv not in {"", "null"} and (tree.root / _UV_FILE).is_file():
        expected = f"P{_seconds(declared_uv) // 86400}D"
        value = _quoted_assignment(tree, _UV_FILE, "exclude-newer")
        if value != expected:
            report.print_step_error(
                context,
                f"release age mismatch: uv.toml has exclude-newer={value}, "
                f"declaration converts to {expected}",
            )
            failed = True
    if _pi_pins_differ(tree):
        report.print_step_error(
            context,
            "pi parity: settings.json packages do not match lockfile.json pi pins",
        )
        failed = True
    if context.online:
        report.print_step_message(
            context,
            "release age pin check (online mode) - skipped: requires network "
            "access to npm registry",
        )
    return failed


def _declared(payload: Mapping[str, JSON], section: str, key: str) -> str:
    """Return one declaration as ``jq -r`` printed it.

    A section or key the payload lacks printed ``null``, which is how a missing
    declaration reached the comparisons; a scalar prints itself.
    """
    declared = payload.get(section)
    if not isinstance(declared, Mapping):
        return "null"
    return _jq_text(_object(declared, where=section).get(key))


def _jq_text(value: JSON) -> str:
    """Return the value the way ``jq -r`` prints a scalar."""
    match value:
        case None:
            return "null"
        case bool():
            return "true" if value else "false"
        case str():
            return value
        case int() | float():
            return str(value)
        case _:
            raise _DataError("a release age declaration must be a scalar")


def _seconds(value: str) -> int:
    """Return the seconds a declaration states, or fail naming the value."""
    try:
        return int(value)
    except ValueError as error:
        raise _DataError(
            f"release age declaration is not whole seconds: {value}"
        ) from error


def _numeric_assignment(tree: Tree, path: str, key: str) -> str:
    """Return the first assignment's number, as the shell's ``sed`` read it."""
    line = _first_assignment(tree, path, key)
    if not line:
        return ""
    match = re.match(r"[0-9]+", _after_last_equals(line).lstrip(" \t"))
    return line if match is None else match.group(0)


def _quoted_assignment(tree: Tree, path: str, key: str) -> str:
    """Return the first assignment's quoted value, as the shell's ``sed`` read it."""
    line = _first_assignment(tree, path, key)
    if not line:
        return ""
    tail = _after_last_equals(line).lstrip(" \t")
    if not tail.startswith('"'):
        return line
    end = tail.find('"', 1)
    return line if end < 0 else tail[1:end]


def _first_assignment(tree: Tree, path: str, key: str) -> str:
    """Return the first line that assigns ``key``, or an empty string."""
    pattern = re.compile(rf"^\s*{re.escape(key)}\s*=")
    for line in tree.lines(path):
        if pattern.search(line) is not None:
            return line
    return ""


def _after_last_equals(line: str) -> str:
    """Return everything after the last ``=``, which the greedy ``sed`` kept."""
    index = line.rfind("=")
    return "" if index < 0 else line[index + 1 :]


def _pi_pins_differ(tree: Tree) -> bool:
    """Return whether the two ``npm:`` pin lists disagree.

    The shell compared two sorted pin lists, and only the first one was read. The
    second came from ``jq -r '.pi // {} | to_entries[] | "npm:\\.key@\\.value"'``
    run against ``lockfile.json``, and that program never compiled: ``\\.`` is not
    a jq escape, so jq exited 3 and printed nothing. The lock side was empty on
    every run, so the comparison held only when ``settings.json`` declared no
    ``npm:`` package at all. Both files still gate the rule, because the shell
    compared nothing without them, and both sides are read now that the shell and
    its PowerShell twin are gone.
    """
    if not (tree.root / _PI_SETTINGS).is_file():
        return False
    if not (tree.root / _LOCKFILE).is_file():
        return False
    settings = _load_object(tree, _PI_SETTINGS)
    declared = settings.get("packages")
    # WHY: the shell's jq program defaulted a missing or null packages key to
    #   an empty array with `// []`, so a settings file without the key takes
    #   part in the comparison as the empty pin set.
    packages: Sequence[JSON] = (
        () if declared is None else _array(declared, where=_PI_SETTINGS)
    )
    pinned = sorted(
        package
        for package in packages
        if isinstance(package, str) and package.startswith("npm:")
    )
    # WHY the lock side is read now: the shell never read it, because its `jq`
    #   program carried an escape jq rejects, and the port reproduced that while
    #   the PowerShell twin still held the third lane. That twin is gone, so the
    #   rule can finally compare the two lists the files actually carry.
    locked = sorted(_pi_lockfile_pins(tree))
    return tuple(pinned) != tuple(locked)


def _pi_lockfile_pins(tree: Tree) -> tuple[str, ...]:
    """Return the ``npm:`` pins ``lockfile.json`` declares for pi."""
    payload = _load_object(tree, _LOCKFILE)
    entries = payload.get("pi")
    if entries is None:
        return ()
    if not isinstance(entries, Mapping):
        raise _DataError(f"{_LOCKFILE}: pi is not an object")
    pins: list[str] = []
    for name, version in _object(entries, where=f"{_LOCKFILE}: pi").items():
        if not isinstance(version, str):
            raise _DataError(f"{_LOCKFILE}: pi {name} has no string version")
        pins.append(f"npm:{name}@{version}")
    return tuple(pins)


# --- upstream workaround staleness --------------------------------------------

"""The registry whose rows name the workarounds and their locations."""
_UPSTREAM = ".agents/skills/nucleus-platform/references/upstream-workarounds.md"

"""A repository path a registry row may name."""
_UPSTREAM_PATH = re.compile(r"(src|scripts|\.agents)/[A-Za-z0-9_./-]+")


def _upstream_workarounds(
    context: StepContext, tree: Tree, _paths: tuple[str, ...]
) -> bool:
    """Report a registry row whose location no longer exists."""
    if not (tree.root / _UPSTREAM).is_file():
        report.print_step_error(
            context, f"upstream workarounds registry not found: {_UPSTREAM}"
        )
        return True
    # WHY: the shell's ``grep -oE`` printed the whole match, while ``findall``
    #   on a pattern with a group would return only the alternative.
    paths = sorted(
        {match.group(0) for match in _UPSTREAM_PATH.finditer(tree.text(_UPSTREAM))}
    )
    findings = [
        Finding(
            rule="upstream workaround staleness",
            path=path.removesuffix("."),
            message=(
                "upstream workarounds registry references missing path: "
                f"{path.removesuffix('.')}"
            ),
        )
        for path in paths
        if not (tree.root / path.removesuffix(".")).exists()
    ]
    if findings:
        for finding in findings:
            report.print_step_error(context, finding.message)
        return True
    return False


# --- shared readers -----------------------------------------------------------


def _absent_listed(rule: str, path: str) -> Finding:
    """Return the finding for a listed name the tree does not hold.

    The shell piped each rule's list into ``grep``, which printed its own error
    for a name it could not open and went on with the rest, so a missing entry is
    that rule's finding rather than a silent skip. A name that is present but is
    not a file, such as the tracked symlink to a directory ``git ls-files``
    reports at ``.opencode/agents``, is not this helper's case: the scan skips it,
    and the shell step's captured output carries no directory error either.
    """
    return Finding(rule=rule, path=path, message=f"{path}: listed file does not exist")


def _load_object(tree: Tree, path: str) -> Mapping[str, JSON]:
    """Return ``path`` parsed as a JSON object."""
    try:
        payload = jsonio.loads(tree.text(path), source=path)
    except ValueError as error:
        raise _DataError(str(error)) from error
    return _object(payload, where=path)


def _object(value: JSON, *, where: str) -> Mapping[str, JSON]:
    """Return ``value`` as a JSON object, or fail naming ``where``."""
    if not isinstance(value, Mapping):
        raise _DataError(f"{where}: expected a JSON object")
    # WHY: narrowing the recursive `JSON` alias drops its type arguments.
    return cast("Mapping[str, JSON]", value)


def _array(value: JSON, *, where: str) -> Sequence[JSON]:
    """Return ``value`` as a JSON array, or fail naming ``where``."""
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        raise _DataError(f"{where}: expected a JSON array")
    return cast("Sequence[JSON]", value)


def _read(path: Path) -> str:
    """Return the text of ``path``, failing with the path when it cannot be read."""
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError as error:
        raise _DataError(f"{path}: cannot be read: {error}") from error


def _leaf(path: str) -> str:
    """Return the last component of ``path``, whichever separator it uses."""
    return path.replace("\\", "/").rsplit("/", 1)[-1]


# --- the shell step's rule table ----------------------------------------------

"""Every sub-check, in the order ``_POLICY_DATA_CHECKS`` declared them."""
_RULES: tuple[tuple[str, _Body], ...] = (
    ("dummy key uniformity", _dummy_key_uniformity),
    ("preflight install command policy", _preflight_install_commands),
    ("agents policy", _agents_policy),
    ("instruction byte cap", _instruction_byte_cap),
    ("embedded content enforcement", _embedded_content),
    ("PowerShell here-string enforcement", _here_string),
    ("method-1 symlink resolution", _method1_symlinks),
    ("release age uniformity", _release_age_uniformity),
    ("upstream workaround staleness", _upstream_workarounds),
)
