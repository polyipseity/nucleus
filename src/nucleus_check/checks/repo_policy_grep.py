"""Step 11: the grep-heavy repository policy rules.

Four sub-checks, in the order ``_POLICY_GREP_CHECKS`` declared them: the tool
resolution of the activation scripts, the suppression audit, the cloud-mount
invariants, and the service supervision invariants. The last two are greps with
a message attached, and the second is the pattern table its awk program held;
the first is that program ported rule by rule.

The section titles, the findings, and the pass lines are the shell step's. Two
awk dialects produced them and both read two of the program's patterns as
something other than their author meant: ``esac\\b`` is ``esac`` plus a
backspace, and the delimiter group ends in a ``^`` that is not an anchor. The
port reproduces what ran rather than what was meant, because resuming either
scan reports bare commands under ``src/scripts/vms/`` that the step has never
reported. Those blind spots are pinned by the tests, so widening the scan is a
deliberate change with a visible cost rather than an accident.
"""

import re
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from re import Pattern
from typing import cast

from nucleus.core import jsonio
from nucleus.core.pssa import POWERSHELL_PATHSPECS, POWERSHELL_SUFFIXES
from nucleus_check import report
from nucleus_check.policy import RuleReport, Tree, TreeError, collect
from nucleus_check.policy.findings import Finding
from nucleus_check.registration import StepContext

"""Public API of this module."""
__all__ = ("run",)

"""The step's own scan callable: the run's context and the caller's paths."""
type _Scan = Callable[[StepContext, tuple[str, ...]], _Scanned]


@dataclass(frozen=True, slots=True)
class _Scanned:
    """One sub-check's report and the line it prints when it reports nothing."""

    report: RuleReport
    passed: str


@dataclass(frozen=True, slots=True)
class _Rule:
    """One sub-check: its printed title, its scan, and its failure advice."""

    title: str
    scan: _Scan
    hint: str = ""


def run(context: StepContext, paths: tuple[str, ...]) -> int:
    """Run every sub-check in the shell step's order and return the verdict.

    Each sub-check prints its title first, then its findings, then either the
    advice that belongs to it or its pass line, exactly as ``run_policy_checks``
    did. The step fails when any sub-check reported a finding.
    """
    failed = False
    try:
        for rule in _RULES:
            report.print_step_message(context, f"--- {rule.title} ---")
            scanned = rule.scan(context, paths)
            findings = scanned.report.findings
            for finding in findings:
                report.print_step_error(context, finding.message)
            if findings:
                failed = True
                if rule.hint:
                    report.print_step_message(context, rule.hint)
            else:
                report.print_step_message(context, scanned.passed)
    except TreeError as error:
        report.print_step_error(context, str(error))
        return 1
    if failed:
        report.print_step_error(context, "repository policy (grep-heavy) check failed")
        return 1
    report.print_step_message(context, "repository policy (grep-heavy) passed.")
    return 0


# --- activation tool resolution -----------------------------------------------

"""The directories whose shell scripts must reach their tools by a stored path."""
_ACTIVATION_DIRS = (
    "src/scripts/agents",
    "src/scripts/ai",
    "src/scripts/configs",
    "src/scripts/editors",
    "src/scripts/secrets",
    "src/scripts/services",
    "src/scripts/shell",
)

"""The library whose function names a candidate file may call by bare name."""
_LIBRARY_DIR = "src/scripts/lib"

"""A POSIX function definition."""
_POSIX_DEFINITION = re.compile(r"\s*([A-Za-z_][A-Za-z0-9_]*)\s*\(\)")

"""A ``function`` keyword definition."""
_KEYWORD_DEFINITION = re.compile(r"\s*function\s+([A-Za-z_][A-Za-z0-9_]*)")

"""A heredoc opener whose delimiter is followed by more text on its line.

The awk program's delimiter group ended in ``^``, which awk reads as an ordinary
character, so ``cat <<EOF`` and ``cat <<'EOF'`` opened no heredoc and their
bodies were scanned as shell. Reproducing that keeps the scan's findings.
"""
_HEREDOC_START = re.compile(r"(?:^|[^<])<<-?\s*([A-Za-z_][A-Za-z0-9_]*)(?=\s)")

"""A comment or an empty line."""
_COMMENT_OR_BLANK = re.compile(r"\s*(#|$)")

"""The words that mark a line as passing program text to a resolved binary."""
_EMBEDDED_MARKER = re.compile(r"_bin|awk|jq")

"""A quote that starts a word: the shell's own quoting, not one inside a token."""
_QUOTE_START = re.compile(r"(^|\s)([`'\"])")

"""A ``case`` that opens an arm list on its own lines."""
_CASE_OPEN = re.compile(r"\s*case\s")

"""A ``case`` line that closes its own arm list, which needs no region."""
_CASE_INLINE_END = re.compile(r"(^|[^-A-Za-z0-9_])esac(\s|$)")

"""A ``PATH=`` assignment the script builds itself."""
_PATH_ASSIGNMENT = re.compile(r"\s*PATH=")

"""The ``export`` form, which assigns for children rather than this script."""
_PATH_EXPORTED = re.compile(r"\s*export\s")

"""A ``_<tool>_bin`` helper, the naming the activation scripts resolve with."""
_PATH_HELPER = re.compile(r"_[A-Za-z][A-Za-z0-9_]*_bin(?:_[A-Za-z0-9]+)?")

"""The helper's suffix, which names the tool before it."""
_PATH_HELPER_SUFFIX = re.compile(r"_bin(?:_[A-Za-z0-9]+)?$")

"""An assignment to a name, which is not a command."""
_ASSIGNMENT = re.compile(r"\s*[A-Za-z_][A-Za-z0-9_]*[+-]?=")

"""A line that opens with a quote, so its first word is data."""
_QUOTE_LINE = re.compile(r"\s*[\"']")

"""A line that is only shell structure."""
_STRUCTURAL_LINE = re.compile(r"[{});]")

"""The first word of a line, up to the first separator."""
_COMMAND = re.compile(r"^[^\s;|&()]+")

"""The command-word flags a ``command`` or ``enable`` builtin may carry."""
_COMMAND_FLAG = re.compile(r"^-\S+")

"""The compound-command keywords whose own word is not the line's command."""
_GUARD_WORDS = frozenset({"if", "while", "until", "elif"})

"""The words a line may start with without being a command invocation."""
_STRUCTURAL_WORDS = frozenset(
    {"{", "}", ")", ";;", "esac", "fi", "done", "then", "else", "do"}
)

"""The shell's own keywords and builtins."""
_SHELL_KEYWORDS = frozenset(
    [
        "set",
        "export",
        "local",
        "readonly",
        "declare",
        "if",
        "then",
        "else",
        "elif",
        "fi",
        "for",
        "while",
        "do",
        "done",
        "case",
        "esac",
        "function",
        "return",
        "exit",
        "trap",
        "shift",
        "source",
        ".",
        "eval",
        "exec",
        "cd",
        "pwd",
        "echo",
        "printf",
        "read",
        "test",
        "[",
        "[[",
        "true",
        "false",
        "break",
        "continue",
        "wait",
        "kill",
        "shopt",
        "type",
        "hash",
        "builtin",
        "command",
        "enable",
        "help",
        "let",
        "unset",
        "popd",
        "pushd",
        "dirs",
        "complete",
        "compgen",
        "compopt",
        "mapfile",
        "readarray",
        "caller",
        "times",
        "suspend",
    ]
)

"""The POSIX utilities a script may invoke by bare name."""
_POSIX_TOOLS = frozenset(
    [
        "cat",
        "chmod",
        "chown",
        "cp",
        "date",
        "dd",
        "du",
        "env",
        "expand",
        "expr",
        "factor",
        "fmt",
        "fold",
        "head",
        "id",
        "install",
        "join",
        "link",
        "ln",
        "logname",
        "ls",
        "md5sum",
        "mkdir",
        "mkfifo",
        "mknod",
        "mktemp",
        "mv",
        "nice",
        "nl",
        "nohup",
        "nproc",
        "od",
        "paste",
        "pathchk",
        "pinky",
        "pr",
        "printenv",
        "ptx",
        "readlink",
        "realpath",
        "rm",
        "rmdir",
        "sha1sum",
        "sha224sum",
        "sha256sum",
        "sha384sum",
        "sha512sum",
        "shred",
        "shuf",
        "sleep",
        "sort",
        "stat",
        "stty",
        "sum",
        "sync",
        "tac",
        "tail",
        "tee",
        "touch",
        "tr",
        "truncate",
        "tsort",
        "tty",
        "uname",
        "unexpand",
        "uniq",
        "unlink",
        "users",
        "vdir",
        "wc",
        "who",
        "whoami",
        "yes",
        "seq",
        "stdbuf",
    ]
)

"""The common tools the provisioning scripts may invoke by bare name."""
_COMMON_TOOLS = frozenset(
    [
        "grep",
        "sed",
        "awk",
        "find",
        "xargs",
        "cut",
        "diff",
        "file",
        "which",
        "man",
        "basename",
        "dirname",
        "timeout",
        "sudo",
        "curl",
        "tar",
        "gzip",
        "gunzip",
        "chmod",
        "kill",
        "rm",
        "ln",
        "cp",
        "mv",
        "mkdir",
        "touch",
        "chmod",
        "killall",
        "lsof",
        "fuser",
        "env",
        "time",
        "mktemp",
    ]
)

"""The build, package, and Nix tools the provisioning scripts may invoke."""
_SYSTEM_TOOLS = frozenset(
    [
        "nix",
        "nix-env",
        "nix-build",
        "nix-channel",
        "nix-shell",
        "nix-store",
        "nix-collect-garbage",
        "nix-instantiate",
        "nix-prefetch-url",
        "nix-store",
        "nix-hash",
        "nixos-rebuild",
        "darwin-rebuild",
        "systemctl",
        "launchctl",
        "sw_vers",
        "xcode-select",
        "brew",
        "nix-shell",
        "nix-build",
        "git",
        "ssh",
        "scp",
        "rsync",
        "tar",
        "unzip",
        "zip",
        "make",
        "cmake",
        "cargo",
        "rustup",
        "rustc",
        "bun",
        "node",
        "npm",
        "npx",
        "jq",
        "yq",
        "xmlstarlet",
        "xsltproc",
        "gawk",
        "getopt",
    ]
)

"""The nucleus commands an activation script reaches by name.

Each is installed with the profile beside the system tools above, and
``nucleus-utils`` is what every script prints through, so a call to one is a
resolved command rather than an unresolved bare binary.
"""
_MANAGED_COMMANDS = frozenset({"nucleus-utils"})


def _activation_tool_resolution(
    context: StepContext, paths: tuple[str, ...]
) -> _Scanned:
    """Report a bare external command an activation script never resolves."""
    title = "activation tool resolution"
    tree = Tree.of(context)
    candidates = _activation_candidates(tree, context.has_args, paths)
    if not candidates:
        return _Scanned(
            collect(title, ()), "0 activation scripts in scope — nothing to resolve."
        )
    allowed = _allowed_commands(tree, candidates)
    provided: set[str] = set()
    findings: list[Finding] = []
    for path in candidates:
        if not _readable(tree, path):
            continue
        for number, command in _shell_violations(tree.lines(path), allowed, provided):
            findings.append(
                Finding(
                    rule=title,
                    path=path,
                    line=number,
                    message=(
                        f"{path}:{number}: bare external command '{command}' not "
                        "resolved via store-path arg or PATH prepend"
                    ),
                )
            )
    return _Scanned(
        collect(title, findings), "all activation scripts use resolved tool paths."
    )


def _activation_candidates(
    tree: Tree, has_args: bool, paths: Sequence[str]
) -> tuple[str, ...]:
    """Return the activation scripts, in the order the scan reads them.

    A scoped run keeps the caller's own paths under an activation directory; a
    whole-tree run walks those directories, so it also sees untracked files and
    therefore filters the gitignore rules. ``find`` reported the walked list in
    filesystem order, so both modes are sorted here: the report must not depend
    on a directory's sibling order.
    """
    if has_args:
        return tuple(
            path
            for path in paths
            if path.endswith(".sh")
            and any(path.startswith(f"{directory}/") for directory in _ACTIVATION_DIRS)
        )
    found = tree.files(_ACTIVATION_DIRS, names=("*.sh",))
    return tuple(sorted(tree.gitignored(found)))


def _allowed_commands(tree: Tree, candidates: Sequence[str]) -> frozenset[str]:
    """Return every word the scan accepts as resolved, defined, or built in.

    The library's functions and the candidates' own functions are read before
    the scan, as the shell's ``LIB_FUNCS_FILE`` was, so a function defined in a
    later file is already known when an earlier one calls it.
    """
    names: set[str] = set(_SHELL_KEYWORDS)
    names.update(_POSIX_TOOLS)
    names.update(_COMMON_TOOLS)
    names.update(_SYSTEM_TOOLS)
    names.update(_MANAGED_COMMANDS)
    for path in tree.files((_LIBRARY_DIR,)):
        names.update(_defined_names(tree.lines(path)))
    for path in candidates:
        if _readable(tree, path):
            names.update(_defined_names(tree.lines(path)))
    return frozenset(names)


def _defined_names(lines: Sequence[str]) -> Iterator[str]:
    """Yield every function name ``lines`` define, in either definition form."""
    for line in lines:
        for definition in (_POSIX_DEFINITION, _KEYWORD_DEFINITION):
            match = definition.match(line)
            if match is not None:
                yield cast("str", match.group(1))
                break


def _shell_violations(
    lines: Sequence[str], allowed: frozenset[str], provided: set[str]
) -> list[tuple[int, str]]:
    """Return one file's bare commands, with the line each sits on.

    ``provided`` is the run's own set of tools a script resolved by prepending a
    ``_<tool>_bin`` helper to ``PATH``; the shell's scan carried it between
    files, so a file may rely on a resolution an earlier one made.
    """
    violations: list[tuple[int, str]] = []
    in_heredoc = False
    heredoc_delimiter = ""
    case_region = False
    embedded_close = ""
    pending = ""
    for number, line in enumerate(lines, start=1):
        if not in_heredoc:
            delimiter = _HEREDOC_START.search(line)
            if delimiter is not None:
                in_heredoc = True
                heredoc_delimiter = delimiter.group(1)
                continue
        if in_heredoc:
            if line.strip() == heredoc_delimiter:
                in_heredoc = False
                heredoc_delimiter = ""
            continue
        if _COMMENT_OR_BLANK.match(line):
            continue
        if embedded_close:
            if embedded_close in line:
                embedded_close = ""
            continue
        opener = _embedded_opener(line)
        if opener and _EMBEDDED_MARKER.search(line):
            embedded_close = opener
            continue
        # WHY: a multi-line `case` opens a region the shell's scan never left,
        #   because its terminator was `esac\b` and awk reads `\b` as a
        #   backspace. Closing the region would report `adb` calls under
        #   src/scripts/vms/ that the step has never reported.
        if _CASE_OPEN.match(line):
            if _CASE_INLINE_END.search(line) is None:
                case_region = True
            continue
        if case_region:
            continue
        if _PATH_ASSIGNMENT.match(line) and _PATH_EXPORTED.match(line) is None:
            _record_provided(line, provided)
            continue
        definition = _POSIX_DEFINITION.match(line) or _KEYWORD_DEFINITION.match(line)
        if definition is not None:
            continue
        if _ASSIGNMENT.match(line) or _QUOTE_LINE.match(line):
            continue
        command, rest, pending = _leading_command(line, pending)
        if command is None:
            continue
        if command in _GUARD_WORDS:
            # The guarded command is not the line's own command, so the shell
            # ended the record here rather than resolving it.
            continue
        if command in {"command", "enable"}:
            command = _builtin_target(rest)
            if command is None:
                continue
        command = command.rsplit("/", 1)[-1]
        if not command or command in _STRUCTURAL_WORDS:
            continue
        if re.fullmatch(r"[a-z_][a-z0-9_-]*", command) is None:
            continue
        if command in allowed or command in provided:
            continue
        violations.append((number, command))
    return violations


def _embedded_opener(line: str) -> str:
    """Return the quote that opens a multi-line argument, or an empty string.

    A quote inside a token belongs to that token, so the scan walks the quotes
    that start a word: the first one that does not close on its own line is the
    one that carries the argument onto the next lines, and it also closes them.
    """
    rest = line
    while True:
        match = _QUOTE_START.search(rest)
        if match is None:
            return ""
        quote = cast("str", match.group(2))
        after = rest[match.end() :]
        close = after.find(quote)
        if close < 0:
            return quote
        rest = after[close + 1 :]


def _record_provided(line: str, provided: set[str]) -> None:
    """Record the tools a ``PATH=`` line resolves through its helpers."""
    for helper in _PATH_HELPER.findall(line):
        name = _PATH_HELPER_SUFFIX.sub("", helper).removeprefix("_")
        tool = name.rsplit("_", 1)[-1]
        if tool:
            provided.add(tool)


def _leading_command(line: str, pending: str) -> tuple[str | None, str, str]:
    """Return a line's command word, its remainder, and any continuation text.

    A trailing backslash continues the command, so the continuation is joined to
    the next line instead of read on its own, where its leading redirect would
    be reported as a bare binary. A ``None`` command means the line is structure
    or a continuation with nothing to resolve.
    """
    current = line
    if pending:
        current = f"{pending} {current}"
        pending = ""
    if current.endswith("\\"):
        return None, "", current.removesuffix("\\")
    current = current.lstrip()
    if _STRUCTURAL_LINE.match(current):
        return None, "", pending
    match = _COMMAND.match(current)
    if match is None:
        return None, "", pending
    return match.group(0), current[match.end() :], pending


def _builtin_target(rest: str) -> str | None:
    """Return the command a ``command`` or ``enable`` builtin runs."""
    remainder = rest.lstrip()
    while remainder.startswith("-"):
        flag = _COMMAND_FLAG.match(remainder)
        if flag is None:
            return None
        remainder = remainder[flag.end() :].lstrip()
    match = _COMMAND.match(remainder)
    return None if match is None else match.group(0)


# --- suppression audit --------------------------------------------------------

"""The advice the audit prints under the findings it reported."""
_SUPPRESSION_HINT = (
    "  add '# check-suppress:suppression_doc: reason' comment to explain "
    "intentional suppressions."
)

"""A line that opens with a comment, which never carries a suppression."""
_SUPPRESSION_COMMENT = re.compile(r"[ \t]*#")

"""A documentation marker whose presence documents the line it sits on."""
_DOCUMENTED = re.compile(
    r"reason:|suppression_doc:|config-method|embedded-content|packer_validate"
    r"|SuppressMessageAttribute"
)

"""The marker an annotation on the line itself must carry."""
_ANNOTATION = re.compile(r"shellcheck disable=|check-suppress:")

"""A test-tree directory, whose files may suppress without documenting it."""
_TESTS_DIRECTORY = re.compile(r"(^|/)tests/")


@dataclass(frozen=True, slots=True)
class _Suppression:
    """One error-suppression pattern: how it matches and what documents it.

    ``check`` is the registered id an annotation must name, empty when no
    annotation can document the pattern; ``tests_exempt`` says the tests
    directory may suppress it freely, and ``powershell`` says the pattern
    belongs to the PowerShell half, which reads ``.ps1`` files only.
    """

    pattern: Pattern[str]
    label: str
    check: str
    tests_exempt: bool
    powershell: bool


"""The pattern table, in the order the awk program declared it."""
_SUPPRESSIONS = (
    _Suppression(re.compile(r"\|\| true"), "|| true", "suppression_doc", True, False),
    _Suppression(re.compile(r"2>\$null"), "2>$null", "suppression_doc", True, True),
    _Suppression(
        re.compile(r"-erroraction silentlycontinue"),
        "-ErrorAction SilentlyContinue",
        "suppression_doc",
        True,
        True,
    ),
    _Suppression(re.compile(r"catch\s*\{\s*\}"), "empty catch {}", "", False, True),
    _Suppression(re.compile(r"\| out-null"), "| Out-Null", "", False, True),
    _Suppression(
        re.compile(r"\$null\s*=\s*[^\s]"), "$null =", "suppression_doc", True, True
    ),
    _Suppression(re.compile(r"\[void\]"), "[void]", "suppression_doc", True, True),
    _Suppression(
        re.compile(r"suppressmessageattribute\("),
        "SuppressMessageAttribute",
        "SuppressMessageAttribute",
        False,
        True,
    ),
)


def _suppression_audit(context: StepContext, paths: tuple[str, ...]) -> _Scanned:
    """Report an error suppression no annotation or reason documents.

    The shell half reads shell and Nix files and prints the offending line after
    a pattern label, so a reader can fix it from the log; the PowerShell half
    reads every PowerShell source and names the pattern instead. One pass covers
    every file and the whole violation set is sorted and deduplicated, so the
    two halves may interleave differently without changing the report.

    ``.ps1.in`` templates count as PowerShell source: they carry documented
    suppressions, and an extension the audit skips is one its annotations stop
    covering while the run stays green.
    """
    title = "suppression audit"
    tree = Tree.of(context)
    scripts = (
        tuple(path for path in paths if path.endswith((".sh", ".nix")))
        if context.has_args
        else (*context.cached_nix_paths, *context.cached_shell_paths)
    )
    powershell = (
        tuple(path for path in paths if _is_powershell(path))
        if context.has_args
        else _walked_powershell(tree)
    )
    files = (*scripts, *powershell)
    if not files:
        return _Scanned(
            collect(title, ()), "0 script files in scope — nothing to audit."
        )
    reported: dict[str, Finding] = {}
    for path in files:
        if not _readable(tree, path):
            continue
        for message in _suppression_messages(tree, path):
            reported.setdefault(
                message, Finding(rule=title, path=path, message=message)
            )
    findings = tuple(reported[message] for message in sorted(reported))
    return _Scanned(
        collect(title, findings), "no undocumented error suppressions found."
    )


def _is_powershell(path: str) -> bool:
    """Return whether ``path`` is PowerShell source, template included."""
    return path.endswith(POWERSHELL_SUFFIXES)


def _walked_powershell(tree: Tree) -> tuple[str, ...]:
    """Return every PowerShell file in the working tree, in sorted order.

    ref: allow-and-deny-lists.instructions.md#B7 -- vendor/ is a structural
    invariant; the gitignore filter is applied on top.
    """
    found = tree.files((".",), names=POWERSHELL_PATHSPECS, exclude=("*/vendor/*",))
    return tuple(sorted(tree.gitignored(found)))


def _suppression_messages(tree: Tree, path: str) -> Iterator[str]:
    """Yield one file's findings, in the shell program's own message shapes."""
    under_tests = _under_tests(path, tree.root)
    is_powershell = _is_powershell(path)
    previous = ""
    for number, line in enumerate(tree.lines(path), start=1):
        lowered = line.lower()
        if _SUPPRESSION_COMMENT.match(line) is None:
            for suppression in _SUPPRESSIONS:
                message = _suppression_message(
                    suppression, number, line, lowered, previous, under_tests, path
                )
                if message is not None:
                    yield message
        if (
            not is_powershell
            and _ANNOTATION.search(line) is not None
            and _DOCUMENTED.search(line) is None
        ):
            yield f"undoc_supp:{path}:{number}:{line}"
        previous = lowered


def _suppression_message(
    suppression: _Suppression,
    number: int,
    line: str,
    lowered: str,
    previous: str,
    under_tests: bool,
    path: str,
) -> str | None:
    """Return the finding one pattern makes on a line, or ``None``.

    The registered id documents the line it sits on and the line below it, never
    a later one; an id nothing registered cannot document anything, so the
    pattern is reported whatever annotation accompanies it.
    """
    if suppression.powershell != _is_powershell(path):
        return None
    if suppression.tests_exempt and under_tests:
        return None
    if suppression.pattern.search(lowered) is None:
        return None
    if suppression.check:
        check = suppression.check.lower()
        if re.search(f"# check-suppress:{re.escape(check)}[ \t:]", lowered):
            return None
        if number > 1 and f"# check-suppress:{check}" in previous:
            return None
    if _is_powershell(path):
        return f"{path}:{number} ({suppression.label})"
    return f"undoc_supp:{path}:{number}:{suppression.label}: {line}"


def _under_tests(path: str, root: Path) -> bool:
    """Return whether ``path`` sits under a ``tests/`` directory of ``root``."""
    prefix = str(root)
    relative = path
    if prefix and relative.lower().startswith(prefix.lower()):
        relative = relative[len(prefix) :].lstrip("/\\")
    else:
        relative = relative.removeprefix("./")
    return _TESTS_DIRECTORY.search(relative) is not None


# --- cloud-mount invariants ---------------------------------------------------

"""The core cloud-mount files, which must stay backend-agnostic."""
_CLOUD_MOUNT_CORE = ("src/nucleus_svc/daemons.py",)

"""An OS-specific FUSE or supervisor backend name."""
_CLOUD_MOUNT_BACKENDS = re.compile(r"macfuse|fskit|WinFsp|fuse3|fuse-t", re.IGNORECASE)

"""The machine package surface that must declare the macOS FUSE dependency."""
_CLOUD_MOUNT_DECLARATION = "src/hosts/MacBook/homebrew.nix"

"""A FUSE library install call site, which the mount path must never add."""
_CLOUD_MOUNT_INSTALL = re.compile(
    r"macfuse install\b|brew install.*macfuse|fuse-t install\b|brew install.*fuse-t"
)

"""The directories whose scripts must not install a FUSE library themselves."""
_CLOUD_MOUNT_INSTALL_DIRS = (
    "src/nucleus_svc",
    "src/scripts/lib",
    "src/scripts/services",
)


def _cloud_mount_invariants(context: StepContext, _paths: tuple[str, ...]) -> _Scanned:
    """Report a cloud mount that names a backend or installs its own library."""
    title = "cloud-mount invariants"
    tree = Tree.of(context)
    findings: list[Finding] = []
    for path in _CLOUD_MOUNT_CORE:
        if not _readable(tree, path):
            continue
        if _CLOUD_MOUNT_BACKENDS.search(tree.text(path)) is None:
            continue
        findings.append(
            Finding(
                rule=title,
                path=path,
                message=(
                    f"{path} contains OS-specific FUSE/backend names "
                    f"(invariant violation: {_CLOUD_MOUNT_BACKENDS.pattern})"
                ),
            )
        )
    declarations = (
        0
        if not _readable(tree, _CLOUD_MOUNT_DECLARATION)
        else sum(
            1
            for line in tree.lines(_CLOUD_MOUNT_DECLARATION)
            if "fuse-t" in line.lower()
        )
    )
    if declarations < 1:
        findings.append(
            Finding(
                rule=title,
                path=_CLOUD_MOUNT_DECLARATION,
                message=(
                    f"no fuse-t declaration in {_CLOUD_MOUNT_DECLARATION}; macOS "
                    "cloud mounts need the cask"
                ),
            )
        )
    installs = tuple(
        path
        for path in tree.files(_CLOUD_MOUNT_INSTALL_DIRS)
        if _CLOUD_MOUNT_INSTALL.search(tree.text(path)) is not None
    )
    if installs:
        findings.append(
            Finding(
                rule=title,
                path=_CLOUD_MOUNT_INSTALL_DIRS[0],
                message=(
                    f"found {len(installs)} FUSE-library install call sites; the "
                    "mount path must install none (the cask is Nix-managed)"
                ),
            )
        )
    return _Scanned(
        collect(title, findings), "no cloud-mount invariant violations found."
    )


# --- service supervision invariants -------------------------------------------

"""The health library, which owns the loop thresholds on every host."""
_HEALTH_LIBRARY = "src/nucleus_svc/health.py"

"""The watchdog rule table, the only consumer of the loop predicate."""
_WATCHDOG = "src/nucleus_windows/watchdog.py"

"""The POSIX supervisor backends, which must never grow a PowerShell probe."""
_POSIX_SUPERVISORS = "src/nucleus_svc/supervisors.py"

"""This checker, which names the thresholds to enforce rather than reading them."""
_POLICY_CHECK = "src/nucleus_check/checks/repo_policy_grep.py"

"""The service registry, which must not grow a per-service loop policy."""
_SERVICES = "src/modules/services.json"

"""The cloud-mount directory provisioner, which must not retry on its own."""
_CLOUD_DRIVES_SETUP = "src/nucleus_cloud/directories.py"

"""The loop thresholds that have exactly one definition each."""
_LOOP_THRESHOLDS = (
    "_LOOP_RESTARTS",
    "_LOOP_CONSECUTIVE",
    "_WARN_RESTARTS",
)

"""One threshold's definition line, a module-level python assignment."""
_THRESHOLD_DEFINITIONS = tuple(
    (name, re.compile(rf"^{re.escape(name)}\s*=")) for name in _LOOP_THRESHOLDS
)

"""A comparison against a bare number instead of a threshold constant."""
_BARE_THRESHOLD = re.compile(r"-(ge|gt|le|lt)\s+\"?[0-9]+")

"""A reference to a loop threshold, which only the health library may make."""
_LOOP_REFERENCE = re.compile(r"(?<![A-Za-z0-9_.])_(LOOP|WARN)_(RESTARTS|CONSECUTIVE)\b")

"""A comment line, which describes a policy instead of making one."""
_COMMENT_LINE = re.compile(r"\s*#")

"""A per-service field name that the registry must not carry."""
_PER_SERVICE_FIELD = re.compile(r"loop|throttle|exempt", re.IGNORECASE)

"""PowerShell constructs the watchdog must not contain."""
_WATCHDOG_POWERSHELL = re.compile(
    r"ScheduledTask|schtask|ConvertTo-Json", re.IGNORECASE
)

"""A sleep call, which belongs to the platform manager's retry policy."""
_SLEEP = re.compile(r"(^|[^A-Za-z0-9_])sleep([^A-Za-z0-9_]|$)")

"""A service script calling the loop predicate, which only the watchdog may do."""
_LOOP_CALL = re.compile(r"is_looping\(")


def _service_supervision_invariants(
    context: StepContext, _paths: tuple[str, ...]
) -> _Scanned:
    """Report a second loop policy, threshold source, or retry owner."""
    title = "service supervision invariants"
    tree = Tree.of(context)
    findings: list[Finding] = []
    if _readable(tree, _HEALTH_LIBRARY):
        findings.extend(_threshold_findings(tree, title))
    if _readable(tree, _SERVICES):
        findings.extend(_loop_field_findings(tree, title))
    if _readable(tree, _POSIX_SUPERVISORS) and _WATCHDOG_POWERSHELL.search(
        tree.text(_POSIX_SUPERVISORS)
    ):
        findings.append(
            Finding(
                rule=title,
                path=_POSIX_SUPERVISORS,
                message=(
                    f"{_POSIX_SUPERVISORS} contains PowerShell; the POSIX "
                    "supervisor backends run on POSIX hosts only"
                ),
            )
        )
    if _readable(tree, _CLOUD_DRIVES_SETUP) and any(
        _SLEEP.search(line) is not None for line in tree.lines(_CLOUD_DRIVES_SETUP)
    ):
        findings.append(
            Finding(
                rule=title,
                path=_CLOUD_DRIVES_SETUP,
                message=(
                    f"{_CLOUD_DRIVES_SETUP} sleeps; retry/backoff is owned by the "
                    "platform manager (launchd KeepAlive, systemd Restart=always, "
                    "the Windows task loop)"
                ),
            )
        )
    findings.extend(_loop_caller_findings(tree, title))
    return _Scanned(
        collect(title, findings), "no service supervision invariant violations found."
    )


def _threshold_findings(tree: Tree, title: str) -> list[Finding]:
    """Report a threshold defined twice, compared bare, or read from elsewhere."""
    findings: list[Finding] = []
    lines = tree.lines(_HEALTH_LIBRARY)
    for name, definition in _THRESHOLD_DEFINITIONS:
        count = sum(1 for line in lines if definition.match(line) is not None)
        if count == 1:
            continue
        findings.append(
            Finding(
                rule=title,
                path=_HEALTH_LIBRARY,
                message=(
                    f"{_HEALTH_LIBRARY} defines {name} {count} times; loop "
                    "thresholds must have exactly one source"
                ),
            )
        )
    elsewhere = False
    for path in tree.files(("src", "scripts"), names=("*.sh", "*.ps1", "*.py")):
        if path in (_HEALTH_LIBRARY, _POLICY_CHECK):
            continue
        for line in tree.lines(path):
            if _LOOP_REFERENCE.search(line) is None or _COMMENT_LINE.match(line):
                continue
            elsewhere = True
            break
        if elsewhere:
            break
    if elsewhere:
        findings.append(
            Finding(
                rule=title,
                path=_HEALTH_LIBRARY,
                message=(
                    f"the loop thresholds are referenced outside {_HEALTH_LIBRARY}; "
                    "they have one definition and one owner"
                ),
            )
        )
    return findings


def _loop_field_findings(tree: Tree, title: str) -> list[Finding]:
    """Report a service entry that declares its own loop policy."""
    try:
        document = jsonio.loads(tree.text(_SERVICES), source=_SERVICES)
    except ValueError:
        return [
            Finding(
                rule=title,
                path=_SERVICES,
                message=(
                    f"{_SERVICES} is not valid JSON; cannot verify the loop-policy "
                    "invariants"
                ),
            )
        ]
    fields = _per_service_fields(document)
    if not fields:
        return []
    return [
        Finding(
            rule=title,
            path=_SERVICES,
            message=(
                f"{_SERVICES} declares a per-service loop/throttle/exempt field: "
                f"{';'.join(fields)}"
            ),
        ),
        Finding(
            rule=title,
            path=_SERVICES,
            message=(
                "loop protection is uniform for every service; it must not become "
                "a per-service field"
            ),
        ),
    ]


def _per_service_fields(document: jsonio.JSON) -> list[str]:
    """Return ``<service>: <field>`` for every per-service loop policy field.

    Only a service entry's own keys count: the registry's ``$schema`` key and
    any block whose value is not an object, such as the cloud drive's lifecycle
    settings, are outside the policy. The keys are read in sorted order, the
    order ``jq``'s ``keys`` reports them in.
    """
    if not isinstance(document, Mapping):
        return []
    # WHY: narrowing the recursive `JSON` alias drops the type arguments of its
    # `Mapping` member, so restore what `isinstance` just proved.
    entries = cast("Mapping[str, jsonio.JSON]", document)
    fields: list[str] = []
    for name, value in entries.items():
        if name.startswith("$") or not isinstance(value, Mapping):
            continue
        # WHY: the same narrowing applies to the entry's own object.
        service = cast("Mapping[str, jsonio.JSON]", value)
        for key in sorted(service):
            if _PER_SERVICE_FIELD.search(key) is not None:
                fields.append(f"{name}: {key}")
    return fields


def _loop_caller_findings(tree: Tree, title: str) -> list[Finding]:
    """Report a shell script that calls the loop predicate itself.

    Shell is scanned because the predicate has no shell owner: the watchdog
    decides every loop verdict, so a script that reads a record and decides for
    itself splits the policy in two.
    """
    return [
        Finding(
            rule=title,
            path=path,
            message=(
                f"{path} calls the loop predicate; the watchdog is the only "
                "loop-policy consumer"
            ),
        )
        for path in sorted(tree.files(("src/scripts", "scripts"), names=("*.sh",)))
        if any(
            _LOOP_CALL.search(line) is not None and _COMMENT_LINE.match(line) is None
            for line in tree.lines(path)
        )
    ]


# --- the shell step's sub-check table -----------------------------------------

"""Every sub-check, in the order ``_POLICY_GREP_CHECKS`` declared them."""
_RULES = (
    _Rule("activation tool resolution", _activation_tool_resolution),
    _Rule("suppression audit", _suppression_audit, _SUPPRESSION_HINT),
    _Rule("cloud-mount invariants", _cloud_mount_invariants),
    _Rule("service supervision invariants", _service_supervision_invariants),
)


def _readable(tree: Tree, path: str) -> bool:
    """Return whether ``path`` is a regular file a line scan may read.

    ``find`` also reports a symbolic link, and one may point at a directory;
    ``grep`` skipped such an operand instead of failing, so the scans skip it
    too. A symlink to a file still reads through, which is what ``grep`` did.
    """
    return (tree.root / path).is_file()


def _basename(path: str) -> str:
    """Return the last component of ``path``, whichever separator it uses."""
    return path.replace("\\", "/").rsplit("/", 1)[-1]
