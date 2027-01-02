"""Step 12: the pattern-based repository policy rules.

Fifteen sub-checks run in ``_RULES`` order and print one finding line per
finding, a per-rule count, and a final verdict. Each rule keeps its own file selection and
its own reading of the tree, because those differ: the config-method rule scans
the whole repository in both modes, three rules walk the working tree, and the
rest read ``git ls-files``. What the rules share is the policy engine,
:mod:`nucleus_check.policy`, which supplies the located finding, the annotation
reader, and the file lists.

The message wording rule's emitter names form a closed list. When a new local
console writer is introduced, add its function name to ``_MESSAGE_HELPERS`` in
this module and cover it in the message wording tests; keep the set to names the
tree actually defines as message emitters.

The printed text is the check's public output: the report lines, the helper
messages, and the per-rule summaries. A rule whose matches all carry an
accepting annotation reports nothing but still counts them, which is what keeps
"nothing to report" and "nothing matched" apart.
"""

import ast
import io
import re
import tokenize
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from fnmatch import fnmatchcase
from types import MappingProxyType

from nucleus.core.identity import IdentityError, validate_name
from nucleus.core.pssa import POWERSHELL_PATHSPECS, POWERSHELL_SUFFIXES
from nucleus_check import report
from nucleus_check.checks.policy_paths import RELEASE_AGES, REMOVED_SKIP_PATHS
from nucleus_check.policy import (
    RuleReport,
    Suppressions,
    Tree,
    TreeError,
    collect,
    scan_target,
)
from nucleus_check.policy.findings import Finding, Report
from nucleus_check.policy.tree import POLICY_STEP_LEAVES, SCAN_EXCLUDED_PREFIXES
from nucleus_check.registration import StepContext

"""Public API of this module."""
__all__ = ("run",)

"""The step's own scan callable: the tree, the run's scope, and its paths."""
type _Scan = Callable[[Tree, bool, tuple[str, ...]], _Scanned]


@dataclass(frozen=True, slots=True)
class _Scanned:
    """One rule's report and the line it prints when it reports nothing."""

    report: RuleReport
    passed: str


@dataclass(frozen=True, slots=True)
class _Rule:
    """One sub-check: its printed title, its scan, and its failure summary."""

    title: str
    scan: _Scan
    failed: str

    def failure(self, count: int) -> str:
        """Return the summary line for ``count`` reported findings."""
        return self.failed.format(count=count)


def run(context: StepContext, paths: tuple[str, ...]) -> int:
    """Run every pattern rule in ``_RULES`` order and return the verdict.

    Each rule prints its title first, then its findings, then either its failure
    summary or its pass line. The step fails when any rule reported a finding,
    so a single finding keeps the step red.
    """
    tree = Tree.of(context)
    scans: list[RuleReport] = []
    try:
        for rule in _RULES:
            report.print_step_message(context, f"--- {rule.title} ---")
            scanned = rule.scan(tree, context.has_args, paths)
            scans.append(scanned.report)
            findings = scanned.report.findings
            for finding in findings:
                report.print_step_error(context, finding.message)
            if findings:
                report.print_step_error(context, rule.failure(len(findings)))
            else:
                report.print_step_message(context, scanned.passed)
    except TreeError as error:
        report.print_step_error(context, str(error))
        return 1
    if Report(tuple(scans)).findings():
        report.print_step_error(
            context, "repository policy (pattern-based) check failed"
        )
        return 1
    report.print_step_message(context, "repository policy (pattern-based) passed.")
    return 0


# --- activation naming policy -------------------------------------------------

"""A dotted activation definition, including the character before the namespace."""
_ACTIVATION_DOTTED = re.compile(
    r"([^a-zA-Z0-9_.]|^)(home\.activation|system\.activationScripts)"
    r"\.[a-zA-Z0-9_-]+"
)

"""The attrset form that opens a region: ``<namespace> = { ... };``."""
_ACTIVATION_REGION = re.compile(
    r"(home\.activation|system\.activationScripts)\s*=[^;]*[{]"
)

"""An entry inside a region: a wrapped value, or a value continued below."""
_ACTIVATION_ENTRY = re.compile(
    r"^\s*[A-Za-z0-9_-]+(\.[A-Za-z0-9_-]+)?\s*=\s*"
    r"(lib\.(mkIf|mkAfter|mkBefore|mkForce|mkOverride|mkOrder"
    r"|hm\.dag\.entry(A|Before|Order|After))|\s*$)"
)

"""The leading name of an entry line, which stops at the first other character."""
_ACTIVATION_NAME = re.compile(r"[A-Za-z0-9_-]*")

"""A comment line, which never opens a region, carries an entry, or moves depth."""
_COMMENT = re.compile(r"^\s*#")

"""The activation names that are not nucleus-owned and carry their own casing."""
_ACTIVATION_EXEMPT = frozenset(
    {
        "linkGeneration",
        "writeBoundary",
        "checkLinkTargets",
        "setupLaunchAgents",
        "installPackages",
        "preActivation",
        "extraActivation",
        "postActivation",
        "checkFilesChanged",
        "onFilesChange",
        "hermesAgentSetup",
        "sops-nix",
    }
)

"""Name prefixes that upstream and config-utils generate, so they are exempt."""
_ACTIVATION_EXEMPT_PREFIXES = (
    "unprotectSymlink_",
    "protectSymlink_",
    "mergeConfig_",
)

"""The casing a nucleus-owned activation name must have."""
_LOWER_CAMEL = re.compile(r"[a-z][a-zA-Z0-9]*")

"""The macOS-only paths whose names need the ``macos`` prefix unless shared."""
_MACOS_PREFIXES = ("src/nucleus_macos/platform/", "src/nucleus_macos/host/")

"""The records under macOS paths that already carry a lowerCamelCase macos prefix."""
_MACOS_PREFIXED = re.compile(r":macos[A-Z]")

"""The canonical registry that makes a macOS-only name cross-platform."""
_ACTIVATION_DAG = "src/nucleus/config/activation-dag.nix"

"""The activation names declared in the DAG registry."""
_ACTIVATION_DAG_NAME = re.compile(r'"([a-zA-Z0-9_-]+)"')


def _activation_naming(tree: Tree, has_args: bool, paths: tuple[str, ...]) -> _Scanned:
    """Report activation names that break the casing, prefix, or macOS rule."""
    title = "activation naming policy"
    files = _scoped(paths, "src/", ".nix") if has_args else _walked_nix(tree, ("src",))
    records: set[str] = set()
    for path in files:
        if not _readable(tree, path):
            continue
        lines = tree.lines(path)
        for number, line in enumerate(lines, start=1):
            for match in _ACTIVATION_DOTTED.finditer(line):
                records.add(f"{path}:{number}:{match.group(0).rsplit('.', 1)[-1]}")
        records.update(_activation_region_records(path, lines))
    ordered = sorted(records)
    shared = {
        record.rsplit(":", 1)[-1]
        for record in ordered
        if not record.startswith(_MACOS_PREFIXES)
    }
    if (tree.root / _ACTIVATION_DAG).is_file():
        shared.update(_ACTIVATION_DAG_NAME.findall(tree.text(_ACTIVATION_DAG)))
    findings: list[Finding] = []
    for record in ordered:
        path, number, name = _record(record)
        if _activation_exempt(name):
            continue
        if _LOWER_CAMEL.fullmatch(name) is None:
            findings.append(
                Finding(
                    rule=title,
                    path=path,
                    line=number,
                    message=(
                        f"activation name '{name}' at {path}:{number} is not "
                        "lowerCamelCase; kebab-case names are reserved for "
                        "external and upstream entries (see "
                        ".agents/instructions/activation-scripts.instructions.md)"
                    ),
                )
            )
        if name.startswith("nucleus-"):
            findings.append(
                Finding(
                    rule=title,
                    path=path,
                    line=number,
                    message=(
                        f"activation name '{name}' at {path}:{number} uses the "
                        "forbidden nucleus- prefix (see "
                        ".agents/instructions/activation-scripts.instructions.md)"
                    ),
                )
            )
    for record in ordered:
        if not record.startswith(_MACOS_PREFIXES) or _MACOS_PREFIXED.search(record):
            continue
        path, number, name = _record(record)
        if _activation_exempt(name) or name in shared:
            continue
        findings.append(
            Finding(
                rule=title,
                path=path,
                line=number,
                message=(
                    f"macOS-only activation name '{name}' at {path}:{number} "
                    "lacks the lowerCamelCase macos prefix (see "
                    ".agents/instructions/activation-scripts.instructions.md)"
                ),
            )
        )
    return _Scanned(collect(title, findings), "activation naming policy passed.")


def _activation_region_records(path: str, lines: Sequence[str]) -> list[str]:
    """Return the entry records the attrset regions of one file define.

    The region opens on a namespace attrset line and closes when the brace depth
    returns to zero, so a nested attrset stays inside it. Depth counts braces in
    strings too, and comment lines are skipped before either the region or the
    entry rule sees them.
    """
    records: list[str] = []
    block = False
    depth = 0
    for number, line in enumerate(lines, start=1):
        if _COMMENT.search(line):
            continue
        if not block and _ACTIVATION_REGION.search(line):
            block = True
            depth = 0
        if not block:
            continue
        if _ACTIVATION_ENTRY.search(line):
            name = _ACTIVATION_NAME.match(line.lstrip())
            if name is not None:
                records.append(f"{path}:{number}:{name.group(0)}")
        depth += line.count("{") - line.count("}")
        if depth <= 0:
            block = False
            depth = 0
    return records


def _activation_exempt(name: str) -> bool:
    """Return whether ``name`` is upstream-owned or generated, so not policy's."""
    return name in _ACTIVATION_EXEMPT or name.startswith(_ACTIVATION_EXEMPT_PREFIXES)


def _record(record: str) -> tuple[str, int, str]:
    """Split a ``path:line:name`` record into its three fields."""
    path, number, name = record.split(":", 2)
    return path, int(number), name


def _walked_nix(tree: Tree, directories: Sequence[str]) -> tuple[str, ...]:
    """Return the working-tree Nix files under ``directories``, in ``find`` order.

    The walk reads the working tree, so it also sees untracked files, and it
    therefore filters those paths through the gitignore rules.
    """
    return tree.gitignored(
        tree.files(directories, names=("*.nix",), exclude=("*/vendor/*",))
    )


# --- config method compliance -------------------------------------------------

"""The config directories whose files must be annotated where they are consumed."""
_CONFIG_DIRS = (
    "src/nucleus/config/git",
    "src/nucleus/config/nix",
    "src/nucleus/config/ssh",
    "src/nucleus_ai/configs",
    "src/nucleus_svc/configs",
    "src/nucleus_utils/configs",
)

"""The lone config file outside the package config directories."""
_CONFIG_FILES = (RELEASE_AGES,)

"""The id the config-method annotation carries."""
_CONFIG_RULE = "config-method"

"""The annotation that documents how a config is deployed."""
_CONFIG_ANNOTATION = f"# check-suppress:{_CONFIG_RULE}"

"""How many lines above a reference line the annotation may sit."""
_CONFIG_WINDOW = 10

"""The config basenames that are infrastructure rather than deployment config."""
_CONFIG_INFRASTRUCTURE = frozenset(
    {
        "harness-capabilities.json",
        "harness-models.json",
        "ollama/models.json",
        "trust-paths.json",
    }
)

"""Config subtrees that hold template payloads rather than deployed configs."""
_CONFIG_TEMPLATE_PREFIXES = ("neovim/",)


@dataclass(frozen=True, slots=True)
class _IndexEntry:
    """One matching source line: the grep-shaped text and its location."""

    formatted: str
    path: str
    line: int


def _config_method(tree: Tree, _has_args: bool, _paths: tuple[str, ...]) -> _Scanned:
    """Report every referenced config without an accepting annotation.

    The rule is whole-repository in both modes: a reference can live in any
    ``src/`` file, so a scoped subset cannot prove an annotation absent. A
    config is matched when any line references it; the tiers replace each other
    (relative path, then basename, then the ``${hostName}`` template), so only
    one tier's reference lines decide whether the annotation is present.
    """
    title = "config method compliance"
    pass_line = "config method compliance passed."
    sources = tree.gitignored(
        tree.files(
            ("src",),
            names=("*.nix", *POWERSHELL_PATHSPECS, "*.py", "*.sh"),
            exclude=("*/vendor/*", "*/configs/*"),
        )
    )
    located: list[tuple[str, str]] = []
    for root in _CONFIG_DIRS:
        located.extend(
            (root, path)
            for path in tree.files((root,))
            if _config_is_checked(root, path)
        )
    for root in _CONFIG_FILES:
        if (tree.root / root).is_file():
            directory = root.rsplit("/", 1)[0]
            located.append((directory, root))
    if not located:
        return _Scanned(
            collect(title, ()), "config method compliance passed (0 configs)."
        )
    relative = tuple(path.removeprefix(f"{root}/") for root, path in located)
    bases = tuple(relative_entry.rsplit("/", 1)[-1] for relative_entry in relative)
    templates = tuple(_template(base) for base in bases)
    base_needles = tuple(base.lower() for base in bases)
    template_needles = tuple(template.lower() for template in templates if template)
    suppressions = Suppressions.read(_CONFIG_RULE, sources, tree=tree)
    reference_index: list[_IndexEntry] = []
    template_index: list[_IndexEntry] = []
    for path in sources:
        for number, line in enumerate(tree.lines(path), start=1):
            lowered = line.lower()
            formatted = f"{path}:{number}:{line}"
            if any(needle in lowered for needle in base_needles):
                reference_index.append(_IndexEntry(formatted, path, number))
            if template_needles and any(
                needle in lowered for needle in template_needles
            ):
                template_index.append(_IndexEntry(formatted, path, number))
    findings: list[Finding] = []
    matched = 0
    for rel, base, template in zip(relative, bases, templates, strict=True):
        references = _tier(reference_index, rel)
        if not references:
            references = _tier(reference_index, base)
        if not references and template and template_index:
            references = _tier(template_index, template)
        if not references:
            continue
        matched += 1
        message = (
            f"{rel} : referenced but no '{_CONFIG_ANNOTATION}' comment "
            "found on or before reference lines"
        )
        # WHY: the finding is per config, while the annotation is read per
        #   reference line and accepts the config as soon as one reference
        #   carries it. The collector counts the references an annotation
        #   covers, so the config is reported only when none is.
        uncovered = collect(
            title,
            (
                Finding(
                    rule=title,
                    path=entry.path,
                    line=entry.line,
                    message=message,
                )
                for entry in references
            ),
            suppressions=suppressions,
            window=_CONFIG_WINDOW,
        )
        if not uncovered.totals.suppressed:
            findings.append(Finding(rule=title, path=rel, message=message))
    # WHY: matched counts every referenced config, including one an annotation
    #   accepted, so the report is built here rather than collected from the
    #   findings above.
    return _Scanned(
        RuleReport(rule=title, findings=tuple(findings), matched=matched),
        pass_line,
    )


def _config_is_checked(root: str, path: str) -> bool:
    """Return whether ``path`` under a config root is deployment config."""
    name = path.rsplit("/", 1)[-1]
    if name in {".gitkeep", ".gitignore"}:
        return False
    if fnmatchcase(name, "*.schema.json") or fnmatchcase(name, "*.nix"):
        return False
    rel = path.removeprefix(f"{root}/")
    if rel in _CONFIG_INFRASTRUCTURE or rel.startswith(_CONFIG_TEMPLATE_PREFIXES):
        return False
    return not fnmatchcase(rel, "agents/*")


def _template(base: str) -> str:
    """Return the ``${hostName}`` template form of ``base``, or an empty string.

    A dot-prefixed or extensionless basename has no stem to template.
    """
    stem, dot, extension = base.partition(".")
    if not stem or not dot:
        return ""
    return "${hostName}." + extension


def _tier(index: Sequence[_IndexEntry], needle: str) -> list[_IndexEntry]:
    """Return the index entries whose grep-shaped text contains ``needle``."""
    lowered = needle.lower()
    return [entry for entry in index if lowered in entry.formatted.lower()]


# --- logging format policy ----------------------------------------------------

"""The file extensions the logging scan reads."""
_LOGGING_EXTENSION = re.compile(r"\.(sh|zsh|py|ps1|psm1|ps1\.in)$")

"""The subtree whose Python sources the logging scan reads."""
_LOGGING_PYTHON_PREFIX = "src/"

"""A raw CSI escape literal in a Python source line."""
_LOGGING_PYTHON_ESCAPE = re.compile(r"\\x1b\[")

"""The exact raw CSI literals each Python file outside the renderer may still carry.

Each entry names the whole literal, so the allowance covers that one sequence and
never any other escape the same file might add: the stream helper carries only the
erase sequence, ``terminal_state`` only the two machine modes it switches back on,
and the two svc log readers only the OSC and DCS introducers their regexes match.
"""
_PYTHON_ESCAPE_ALLOWANCE: Mapping[str, tuple[str, ...]] = MappingProxyType(
    {
        "src/nucleus/core/stream.py": ("\\x1b[K",),
        "src/nucleus/core/terminal_state.py": ("\\x1b[?7h", "\\x1b[?25h"),
        "src/nucleus_svc/log_management.py": ("\\x1b[PX^_]",),
        "src/nucleus_svc/logview.py": ("\\x1b[PX^_]",),
    }
)

"""A raw ANSI escape spelled out instead of going through the colour helpers."""
_LOGGING_ANSI = re.compile(r"\\033\[|\\e\[|\\x1b\[")

"""A terminal capability query, which only the shared helpers may issue."""
_LOGGING_TPUT = re.compile(r"(^|[^A-Za-z0-9_])tput([^A-Za-z0-9_]|$)")

"""The ``echo -e`` flag, which is not portable and hides a format string."""
_LOGGING_ECHO = re.compile(r"(^|[^A-Za-z0-9_])echo[ \t]+-e([^A-Za-z0-9_]|$)")

"""A backtick-e escape that ends its token."""
_LOGGING_BACKTICK = re.compile(r"`e([^A-Za-z0-9_]|$)")

"""The Python helper that must reference ``NO_COLOR``."""
_PYTHON_COLOR_HELPER = "src/nucleus/core/output.py"

"""The integration emitters whose terminal label must carry the owner token."""
_INTEGRATION_OWNER_FILES = (
    "src/nucleus_logs/activity.py",
    "src/nucleus_utils/shell_startup.py",
    "src/nucleus_utils/shell/profile.ps1.in",
    "src/nucleus_utils/shell/default.nix",
)

"""The owner token every integration terminal line carries ahead of its label."""
_OWNER_TOKEN = "nucleus: "

"""The plain activity log forms whose label stays unprefixed.

A plain log line places the timestamp placeholder ahead of its label, and the
decoder reads the label prefix from its own assignment, so neither carries the
owner token a terminal line does.
"""
_PLAIN_LABEL_FORMS = ("{timestamp} ", 'prefix = f"')

"""The top-level dispatcher label, whose owner token is its own name."""
_DISPATCHER_LABEL = "{_PROGRAM}"

"""An integration label expression a terminal emitter may assemble a line from."""
_INTEGRATION_LABEL = re.compile(
    r"__NUCLEUS_SHELL_LABEL__"
    r"|\{_PROGRAM\}"
    r"|\$\{shellLabel\.name\}"
    r"|\{identity\.SHELL\.name\}"
    r"|\{_label\([A-Za-z_][A-Za-z0-9_]*\)\}"
)


def _logging_target(path: str) -> bool:
    """Return whether the logging scan reads ``path``."""
    if not scan_target(path, _LOGGING_EXTENSION):
        return False
    if path.endswith(".py"):
        return path.startswith(_LOGGING_PYTHON_PREFIX)
    return True


def _logging_format(tree: Tree, has_args: bool, paths: tuple[str, ...]) -> _Scanned:
    """Report raw colour handling in shell, PowerShell, and Python sources."""
    title = "logging format policy"
    if has_args:
        files = tuple(path for path in paths if _logging_target(path))
    else:
        files = tuple(path for path in tree.tracked() if _logging_target(path))
    findings: list[Finding] = []
    for path in files:
        if not _readable(tree, path):
            continue
        for number, line in enumerate(tree.lines(path), start=1):
            for message in _logging_messages(path, line):
                findings.append(
                    Finding(
                        rule=title,
                        path=path,
                        line=number,
                        message=f"{path}:{number}: {message}",
                    )
                )
    findings.extend(_logging_self_checks(tree, title))
    findings.extend(
        _integration_owner_findings(
            tree, title, _integration_owner_files(tree, has_args, paths)
        )
    )
    return _Scanned(collect(title, findings), "logging format policy passed.")


def _logging_messages(path: str, line: str) -> list[str]:
    """Return the logging findings one line carries, in check order."""
    if path in _COLOR_HELPER_PATHS:
        return []
    if path.endswith(".py"):
        return _python_logging_messages(path, line)
    messages: list[str] = []
    if _LOGGING_ANSI.search(line):
        messages.append("raw ANSI escape literal (use shared color helpers)")
    if _LOGGING_TPUT.search(line):
        messages.append("terminal capability query (use shared color helpers)")
    if path.endswith(".sh") and _LOGGING_ECHO.search(line):
        messages.append("echo dash-e flag (use printf with %b)")
    if path.endswith((*POWERSHELL_SUFFIXES, ".psm1")):
        if "[char]27" in line:
            messages.append("char-27 escape literal (use PSStyle helpers)")
        if _LOGGING_BACKTICK.search(line):
            messages.append("backtick-e escape literal (use PSStyle helpers)")
    return messages


"""The colour helpers and the code form of the guard each one must keep.

The bootstrap-only shell helpers carry the bootstrap ``bootstrap`` prefix and
error marker styling; the Python helper is ``nucleus.core.output``. The exact
guard expression is checked, not the bare ``NO_COLOR`` substring, because a
substring can occur in comments or documentation.
"""
_COLOR_GUARDS = (
    (_PYTHON_COLOR_HELPER, 'environ.get("NO_COLOR")'),
    (
        "src/nucleus_utils/shell/bootstrap-output.sh",
        'if [ -n "${NO_COLOR:-}" ]',
    ),
    (
        "src/nucleus_utils/shell/bootstrap-output.ps1",
        "if (-not [string]::IsNullOrEmpty($env:NO_COLOR))",
    ),
)

"""The paths allowed to carry raw colour handling."""
_COLOR_HELPER_PATHS = frozenset(path for path, _ in _COLOR_GUARDS)


def _python_logging_messages(path: str, line: str) -> list[str]:
    """Return the raw escape findings one Python line carries."""
    checked = line
    for literal in _PYTHON_ESCAPE_ALLOWANCE.get(path, ()):
        checked = checked.replace(literal, "")
    if _LOGGING_PYTHON_ESCAPE.search(checked):
        return ["raw escape literal (use the shared renderer)"]
    return []


def _logging_self_checks(tree: Tree, title: str) -> list[Finding]:
    """Return the findings for colour helpers that lost their ``NO_COLOR`` guard."""
    findings: list[Finding] = []
    for path, guard in _COLOR_GUARDS:
        if not (tree.root / path).is_file():
            continue
        if guard in tree.text(path):
            continue
        findings.append(
            Finding(
                rule=title,
                path=path,
                message=f"{path} does not read NO_COLOR (logging-format self-check)",
            )
        )
    return findings


def _integration_owner_files(
    tree: Tree, has_args: bool, paths: tuple[str, ...]
) -> tuple[str, ...]:
    """Return the integration emitters the owner-token scan reads."""
    if has_args:
        named = set(paths)
        return tuple(path for path in _INTEGRATION_OWNER_FILES if path in named)
    return tuple(
        path for path in _INTEGRATION_OWNER_FILES if (tree.root / path).is_file()
    )


def _integration_owner_findings(
    tree: Tree, title: str, files: tuple[str, ...]
) -> list[Finding]:
    """Return the findings for integration emitters that rebuild a terminal label."""
    findings: list[Finding] = []
    for path in files:
        if not _readable(tree, path):
            continue
        for number, line in enumerate(tree.lines(path), start=1):
            for message in _integration_owner_messages(line):
                findings.append(
                    Finding(
                        rule=title,
                        path=path,
                        line=number,
                        message=f"{path}:{number}: {message}",
                    )
                )
    return findings


def _integration_owner_messages(line: str) -> list[str]:
    """Return the owner-token finding one integration emitter line carries.

    A label that opens a terminal line carries the ``nucleus: `` owner token
    ahead of it, or is the top-level dispatcher label that already names
    nucleus. A plain activity log line keeps its timestamp placeholder before
    the label, so it needs no token.
    """
    match = _INTEGRATION_LABEL.search(line)
    if match is None or not line[match.end() :].startswith(": "):
        return []
    if match.group(0) == _DISPATCHER_LABEL:
        return []
    before = line[: match.start()]
    if _OWNER_TOKEN in before or before.endswith(_PLAIN_LABEL_FORMS):
        return []
    return [
        (
            "integration terminal label without the nucleus: owner token "
            "(use output.format_integration_line)"
        )
    ]


# --- label literal policy -----------------------------------------------------

"""The roots whose Python label literals the label rule governs."""
_LABEL_SCOPES = ("src/nucleus/", "src/nucleus_")

"""The keyword argument that carries a console label."""
_LABEL_KEYWORD = "label"

"""The leading pair flag that carries a console label positionally."""
_LABEL_FLAG = "-l"

"""The printer methods whose ``-l`` argument pair carries a label."""
_LABEL_PRINTER_METHODS = frozenset(
    {"done", "dry_run", "error", "notice", "say", "warn"}
)

"""The command prefix a label literal must never carry."""
_NUCLEUS_PREFIX = "nucleus:"

"""The module that owns the display-name grammar the label rule reuses."""
_LABEL_VALIDATOR = "src/nucleus/core/identity.py"

"""The validator the label rule must keep calling for the display-name grammar."""
_LABEL_VALIDATOR_DEF = "def validate_name("


def _label_in_scope(path: str) -> bool:
    """Return whether ``path`` is a Python source the label rule governs."""
    if not path.endswith(".py"):
        return False
    return any(path.startswith(scope) for scope in _LABEL_SCOPES)


def _label_literal(tree: Tree, has_args: bool, paths: tuple[str, ...]) -> _Scanned:
    """Report raw label assembly and off-policy label literals in the nucleus packages."""
    title = "label literal policy"
    if has_args:
        files = tuple(path for path in paths if _label_in_scope(path))
    else:
        files = tuple(path for path in tree.tracked() if _label_in_scope(path))
    findings: list[Finding] = []
    for path in files:
        if not _readable(tree, path):
            continue
        findings.extend(_label_findings(tree, path, title))
    findings.extend(_label_self_checks(tree, title))
    return _Scanned(collect(title, findings), "label literal policy passed.")


def _label_findings(tree: Tree, path: str, title: str) -> list[Finding]:
    """Return the label findings in one Python file, in source order."""
    try:
        module = ast.parse(tree.text(path), filename=path)
    except SyntaxError as error:
        raise TreeError(f"{path}: cannot parse: {error}") from error
    problems: list[tuple[int, str]] = []
    for node in ast.walk(module):
        if isinstance(node, ast.keyword) and node.arg == _LABEL_KEYWORD:
            problem = _label_value_problem(node.value)
            if problem is not None:
                problems.append((node.lineno, problem))
        elif isinstance(node, ast.Call):
            problems.extend(_label_pair_problems(node))
    problems.sort()
    return [
        Finding(
            rule=title,
            path=path,
            line=line,
            message=f"{path}:{line}: {problem}",
        )
        for line, problem in problems
    ]


def _label_value_problem(value: ast.expr) -> str | None:
    """Return the policy problem one label value carries, or ``None``."""
    if isinstance(value, ast.JoinedStr):
        return "raw label f-string (use an Identity display name)"
    if isinstance(value, ast.Constant) and isinstance(value.value, str):
        literal = value.value
        if literal == "":
            return None
        if literal.startswith(_NUCLEUS_PREFIX):
            return (
                f"label literal {literal!r} starts with {_NUCLEUS_PREFIX} "
                "(use the display name)"
            )
        try:
            validate_name(literal)
        except IdentityError:
            return f"label literal {literal!r} is not a display name"
    return None


def _label_pair_problems(call: ast.Call) -> list[tuple[int, str]]:
    """Return the label findings for one ``-l <label>`` printer argument pair."""
    if (
        not isinstance(call.func, ast.Attribute)
        or call.func.attr not in _LABEL_PRINTER_METHODS
    ):
        return []
    problems: list[tuple[int, str]] = []
    for index, argument in enumerate(call.args[:-1]):
        if isinstance(argument, ast.Constant) and argument.value == _LABEL_FLAG:
            problem = _label_value_problem(call.args[index + 1])
            if problem is not None:
                problems.append((argument.lineno, problem))
    return problems


def _label_self_checks(tree: Tree, title: str) -> list[Finding]:
    """Return the findings for a missing shared display-name validator."""
    target = tree.root / _LABEL_VALIDATOR
    if not target.is_file() or _LABEL_VALIDATOR_DEF in tree.text(_LABEL_VALIDATOR):
        return []
    return [
        Finding(
            rule=title,
            path=_LABEL_VALIDATOR,
            message=(
                f"{_LABEL_VALIDATOR} does not define validate_name "
                "(label-literal self-check)"
            ),
        )
    ]


# --- message wording policy ---------------------------------------------------

"""The Python files the message wording scan reads."""
_MESSAGE_PYTHON = re.compile(r"\.py$")

"""The PowerShell and DSC files the message wording scan reads."""
_MESSAGE_POWERSHELL = re.compile(r"\.(ps1|ps1\.in|psm1|dsc\.yml)$")

"""The repository subtree whose messages the wording rule governs."""
_MESSAGE_PREFIX = "src/"

"""The emit helpers whose message text is nucleus-owned."""
_MESSAGE_HELPERS = frozenset(
    {
        "_console_error",
        "_diagnostic",
        "_emit",
        "_error",
        "_fail",
        "_fail_with_output",
        "_info",
        "_log",
        "_notice",
        "_report",
        "_require_command",
        "_say",
        "_status",
        "_usage_error",
        "_warn",
        "_write_error",
        "die",
        "done",
        "dry_run",
        "emit",
        "error",
        "error_line",
        "fail",
        "info",
        "notice",
        "print_error",
        "print_message",
        "print_notice",
        "print_step_error",
        "print_step_message",
        "print_step_notice",
        "print_step_warning",
        "report",
        "say",
        "warn",
    }
)

"""The exception class name endings whose constructor text is nucleus-owned."""
_MESSAGE_EXCEPTION_SUFFIXES = ("Error", "Exception")

"""The keyword arguments that carry something other than message text."""
_MESSAGE_NON_TEXT_KEYWORDS = frozenset(
    {
        "code",
        "command",
        "end",
        "file",
        "flush",
        "label",
        "level",
        "output_format",
        "paint",
        "palette",
        "sep",
        "stderr",
        "stdout",
    }
)

"""The activation helper names whose first positional argument is a label."""
_MESSAGE_LABEL_FIRST = frozenset({"error", "fail", "_emit", "notice", "say", "warn"})

"""The files whose bare activation helpers take the label first."""
_MESSAGE_LABEL_FIRST_PATHS = frozenset(
    {
        "src/nucleus/core/activation.py",
        "src/nucleus_macos/_support.py",
        "src/nucleus_nixos/_support.py",
    }
)

"""The stream names whose ``write`` call carries direct message text."""
_MESSAGE_STREAMS = frozenset({"stderr", "stdout"})

"""The marker that exempts one call from the wording rule."""
_MESSAGE_SUPPRESS = "message_wording"

"""The token kinds that carry literal text inside a message."""
_MESSAGE_TEXT_TOKENS = frozenset({tokenize.STRING, tokenize.FSTRING_MIDDLE})

"""The token kinds that do not count as a token's significant neighbour."""
_MESSAGE_IGNORED_TOKENS = frozenset(
    {
        tokenize.COMMENT,
        tokenize.INDENT,
        tokenize.DEDENT,
        tokenize.NL,
        tokenize.NEWLINE,
        tokenize.ENDMARKER,
    }
)

"""The punctuation a nucleus message may not carry, paired with its name."""
_MESSAGE_FORBIDDEN = ((";", "semicolon"), ("(", "parenthesis"), (")", "parenthesis"))

"""The PowerShell writers whose string literals are nucleus messages."""
_MESSAGE_WRITERS = re.compile(
    r"(?:Write-(?:Host|Output|Warning|Error|Information|Verbose|Debug|NucleusShell[A-Za-z]+)"
    r"|\[Console\]::(?:Out|Error)\.Write(?:Line)?)\b"
)

"""A PowerShell string literal a writer line may carry."""
_MESSAGE_PS_STRING = re.compile(r"'[^']*'|\"[^\"]*\"")

"""The bootstrap PowerShell helper whose text stays verbatim."""
_MESSAGE_POWERSHELL_EXEMPT = "src/nucleus_utils/shell/bootstrap-output.ps1"


def _message_wording(tree: Tree, has_args: bool, paths: tuple[str, ...]) -> _Scanned:
    """Report nucleus messages holding a semicolon or a parenthesis."""
    title = "message wording policy"
    if has_args:
        python_files = tuple(
            path
            for path in paths
            if path.startswith(_MESSAGE_PREFIX)
            and scan_target(path, _MESSAGE_PYTHON)
            and _readable(tree, path)
        )
        powershell_files = tuple(
            path
            for path in paths
            if path.startswith(_MESSAGE_PREFIX)
            and scan_target(path, _MESSAGE_POWERSHELL)
            and path != _MESSAGE_POWERSHELL_EXEMPT
            and _readable(tree, path)
        )
    else:
        tracked = tree.tracked()
        python_files = tuple(
            path
            for path in tracked
            if path.startswith(_MESSAGE_PREFIX)
            and scan_target(path, _MESSAGE_PYTHON)
            and _readable(tree, path)
        )
        powershell_files = tuple(
            path
            for path in tracked
            if path.startswith(_MESSAGE_PREFIX)
            and scan_target(path, _MESSAGE_POWERSHELL)
            and path != _MESSAGE_POWERSHELL_EXEMPT
            and _readable(tree, path)
        )
    findings: list[Finding] = []
    for path in python_files:
        findings.extend(_message_python_findings(tree, path, title))
    for path in powershell_files:
        findings.extend(_message_powershell_findings(tree, path, title))
    suppressions = Suppressions.read(
        _MESSAGE_SUPPRESS, (*python_files, *powershell_files), tree=tree
    )
    return _Scanned(
        collect(title, findings, suppressions=suppressions, window=1),
        "message wording policy passed.",
    )


def _message_python_findings(tree: Tree, path: str, title: str) -> list[Finding]:
    """Return the wording findings in one Python file, in token order."""
    text = tree.text(path)
    try:
        tokens = tuple(tokenize.generate_tokens(io.StringIO(text).readline))
    except (tokenize.TokenError, IndentationError) as error:
        raise TreeError(f"{path}: cannot tokenize: {error}") from error
    constants = _module_string_constants(tokens)
    findings: list[Finding] = []
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if token.type != tokenize.NAME:
            index += 1
            continue
        receiver = _message_receiver(tokens, index)
        if not _is_message_call(tokens, index, token.string, receiver):
            index += 1
            continue
        opening = _next_significant_index(tokens, index + 1)
        if (
            opening < 0
            or tokens[opening].type != tokenize.OP
            or tokens[opening].string != "("
        ):
            index += 1
            continue
        closing = _call_end(tokens, opening)
        literals = _call_message_literals(
            tokens,
            opening,
            closing,
            token.string,
            receiver,
            path,
            constants,
        )
        for kind in _forbidden_kinds(literals):
            findings.append(
                Finding(
                    rule=title,
                    path=path,
                    line=token.start[0],
                    message=_wording_message(path, token.start[0], kind),
                )
            )
        index = closing + 1
    return findings


def _message_powershell_findings(tree: Tree, path: str, title: str) -> list[Finding]:
    """Return the wording findings in one PowerShell or DSC file, in line order."""
    findings: list[Finding] = []
    for number, line in enumerate(tree.lines(path), start=1):
        if _MESSAGE_WRITERS.search(line) is None:
            continue
        literals = tuple(match.group(0) for match in _MESSAGE_PS_STRING.finditer(line))
        for kind in _forbidden_kinds(literals):
            findings.append(
                Finding(
                    rule=title,
                    path=path,
                    line=number,
                    message=_wording_message(path, number, kind),
                )
            )
    return findings


def _is_message_call(
    tokens: Sequence[tokenize.TokenInfo],
    index: int,
    name: str,
    receiver: str | None,
) -> bool:
    """Return whether the name at ``index`` is a nucleus message call."""
    previous = _previous_significant(tokens, index)
    if previous in {"class", "def", "except", "from", "import"}:
        return False
    if name in _MESSAGE_HELPERS or name == "print":
        return True
    if name == "write":
        return receiver in _MESSAGE_STREAMS
    if _in_raise_statement(tokens, index):
        return True
    return name.endswith(_MESSAGE_EXCEPTION_SUFFIXES)


def _in_raise_statement(tokens: Sequence[tokenize.TokenInfo], index: int) -> bool:
    """Return whether the token at ``index`` sits in a ``raise`` statement."""
    position = index - 1
    while position >= 0:
        token = tokens[position]
        if token.type == tokenize.NEWLINE:
            return False
        if token.type not in _MESSAGE_IGNORED_TOKENS and token.string == "raise":
            return True
        position -= 1
    return False


def _message_receiver(tokens: Sequence[tokenize.TokenInfo], index: int) -> str | None:
    """Return the attribute receiver before ``index``, or ``None``."""
    previous = _previous_significant_index(tokens, index)
    if previous < 0 or tokens[previous].string != ".":
        return None
    owner = _previous_significant_index(tokens, previous)
    if owner >= 0 and tokens[owner].type == tokenize.NAME:
        return tokens[owner].string
    return None


def _previous_significant(
    tokens: Sequence[tokenize.TokenInfo], index: int
) -> str | None:
    """Return the nearest significant token before ``index``, or ``None``."""
    previous = _previous_significant_index(tokens, index)
    return None if previous < 0 else tokens[previous].string


def _previous_significant_index(
    tokens: Sequence[tokenize.TokenInfo], index: int
) -> int:
    """Return the index of the nearest significant token before ``index``."""
    position = index - 1
    while position >= 0:
        if tokens[position].type not in _MESSAGE_IGNORED_TOKENS:
            return position
        position -= 1
    return -1


def _next_significant_index(tokens: Sequence[tokenize.TokenInfo], index: int) -> int:
    """Return the index of the nearest significant token at or after ``index``."""
    position = index
    while position < len(tokens):
        if tokens[position].type not in _MESSAGE_IGNORED_TOKENS:
            return position
        position += 1
    return -1


def _module_string_constants(
    tokens: Sequence[tokenize.TokenInfo],
) -> Mapping[str, tuple[str, ...]]:
    """Return the module-level pure-string and mapping assignments by name."""
    constants: dict[str, tuple[str, ...]] = {}
    indentation = 0
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if token.type == tokenize.INDENT:
            indentation += 1
            index += 1
            continue
        if token.type == tokenize.DEDENT:
            indentation = max(0, indentation - 1)
            index += 1
            continue
        if indentation != 0 or token.type != tokenize.NAME:
            index += 1
            continue
        equals = _assignment_equals(tokens, index)
        if equals < 0:
            index += 1
            continue
        end, values = _constant_values(tokens, equals + 1)
        if values is not None:
            constants[token.string] = values
        index = max(index + 1, end)
    return MappingProxyType(constants)


def _assignment_equals(tokens: Sequence[tokenize.TokenInfo], index: int) -> int:
    """Return the ``=`` index of the module assignment at ``index``, or -1."""
    position = index + 1
    while position < len(tokens) and tokens[position].type in {
        tokenize.COMMENT,
        tokenize.NL,
    }:
        position += 1
    if position >= len(tokens):
        return -1
    token = tokens[position]
    if token.type == tokenize.OP and token.string == "=":
        return position
    if not (token.type == tokenize.OP and token.string == ":"):
        return -1
    depth = 0
    position += 1
    while position < len(tokens):
        current = tokens[position]
        if current.type == tokenize.NEWLINE and depth == 0:
            return -1
        if current.type == tokenize.OP:
            if current.string in "([{":
                depth += 1
            elif current.string in ")]}":
                depth = max(0, depth - 1)
            elif current.string == "=" and depth == 0:
                return position
        position += 1
    return -1


def _constant_values(
    tokens: Sequence[tokenize.TokenInfo], start: int
) -> tuple[int, tuple[str, ...] | None]:
    """Return the statement end and pure string values of one constant RHS."""
    position = _next_significant_index(tokens, start)
    if position < 0:
        return len(tokens) - 1, None
    token = tokens[position]
    if token.type == tokenize.OP and token.string == "{":
        end, values = _dict_string_values(tokens, position)
        if values is None:
            return end, None
        return _statement_end(tokens, end + 1), values
    if token.type == tokenize.NAME and token.string == "MappingProxyType":
        opening = _next_significant_index(tokens, position + 1)
        brace = _next_significant_index(tokens, opening + 1) if opening >= 0 else -1
        if (
            opening >= 0
            and tokens[opening].string == "("
            and brace >= 0
            and tokens[brace].string == "{"
        ):
            end, values = _dict_string_values(tokens, brace)
            if values is not None:
                closing = _next_significant_index(tokens, end + 1)
                if closing >= 0 and tokens[closing].string == ")":
                    return _statement_end(tokens, closing + 1), values
    end, value = _constant_string_value(tokens, start)
    if value is None:
        return end, None
    return end, (value,)


def _dict_string_values(
    tokens: Sequence[tokenize.TokenInfo], brace: int
) -> tuple[int, tuple[str, ...] | None]:
    """Return the index of a dict literal's closing brace and its string values."""
    values: list[str] = []
    depth = 0
    entry_start = brace + 1
    position = brace
    while position < len(tokens):
        token = tokens[position]
        if token.type == tokenize.OP:
            if token.string in "([{":
                depth += 1
            elif token.string in ")]}":
                depth -= 1
                if depth == 0:
                    if entry_start < position:
                        value = _dict_entry_value(tokens, entry_start, position)
                        if value is not None:
                            values.append(value)
                    return position, tuple(values)
            elif token.string == "," and depth == 1:
                value = _dict_entry_value(tokens, entry_start, position)
                if value is not None:
                    values.append(value)
                entry_start = position + 1
        elif token.type == tokenize.NEWLINE and depth == 0:
            return position, None
        position += 1
    return position, None


def _dict_entry_value(
    tokens: Sequence[tokenize.TokenInfo], start: int, end: int
) -> str | None:
    """Return one dict entry's pure string value, or ``None``."""
    depth = 0
    position = start
    while position < end:
        token = tokens[position]
        if token.type == tokenize.OP:
            if token.string in "([{":
                depth += 1
            elif token.string in ")]}":
                depth -= 1
            elif token.string == ":" and depth == 0:
                return _pure_string_value(tokens, position + 1, end)
        position += 1
    return None


def _pure_string_value(
    tokens: Sequence[tokenize.TokenInfo], start: int, end: int
) -> str | None:
    """Return the text of a pure string expression in ``start:end``, or ``None``."""
    parts: list[str] = []
    has_text = False
    for token in tokens[start:end]:
        if token.type in _MESSAGE_TEXT_TOKENS:
            parts.append(token.string)
            has_text = True
        elif (
            token.type
            in {
                tokenize.COMMENT,
                tokenize.FSTRING_END,
                tokenize.FSTRING_START,
                tokenize.NL,
            }
            or token.type == tokenize.OP
            and token.string in {"(", ")", "+"}
        ):
            pass
        else:
            return None
    if not has_text:
        return None
    return "".join(parts)


def _statement_end(tokens: Sequence[tokenize.TokenInfo], start: int) -> int:
    """Return the index of the NEWLINE ending the statement at ``start``."""
    depth = 0
    for position in range(start, len(tokens)):
        token = tokens[position]
        if token.type == tokenize.OP:
            if token.string in "([{":
                depth += 1
            elif token.string in ")]}":
                depth = max(0, depth - 1)
        elif token.type == tokenize.NEWLINE and depth == 0:
            return position
    return len(tokens) - 1


def _constant_string_value(
    tokens: Sequence[tokenize.TokenInfo], start: int
) -> tuple[int, str | None]:
    """Return the statement end and the pure string value of one assignment."""
    depth = 0
    parts: list[str] = []
    position = start
    while position < len(tokens):
        token = tokens[position]
        if token.type == tokenize.OP:
            if token.string in "([{":
                depth += 1
            elif token.string in ")]}":
                depth -= 1
            elif (
                token.string == ";"
                and depth == 0
                or token.string not in {",", "+"}
                or depth != 0
            ):
                return position, None
        elif token.type in _MESSAGE_TEXT_TOKENS:
            parts.append(token.string)
        elif (
            token.type
            in {
                tokenize.FSTRING_END,
                tokenize.FSTRING_START,
                tokenize.NL,
            }
            or token.type == tokenize.COMMENT
        ):
            pass
        elif token.type == tokenize.NEWLINE:
            if depth == 0:
                return position, "".join(parts)
        else:
            return position, None
        position += 1
    return position, None


def _call_message_literals(
    tokens: Sequence[tokenize.TokenInfo],
    opening: int,
    closing: int,
    name: str,
    receiver: str | None,
    path: str,
    constants: Mapping[str, tuple[str, ...]],
) -> tuple[str, ...]:
    """Return the literal text of one call's message arguments.

    Only keywords that carry non-message data such as ``label=`` are skipped.
    The activation helpers and ``emit`` take a label first, so their first
    positional argument is skipped as well.
    """
    literals: list[str] = []
    positional = 0
    for start, end in _argument_ranges(tokens, opening, closing):
        keyword = _keyword_name(tokens, start, end)
        if keyword is not None:
            if keyword in _MESSAGE_NON_TEXT_KEYWORDS:
                continue
            literals.extend(_literal_text(tokens, start, end, constants))
            continue
        positional += 1
        if _message_label_first(name, receiver, path) and positional == 1:
            continue
        literals.extend(_literal_text(tokens, start, end, constants))
    return tuple(literals)


def _argument_ranges(
    tokens: Sequence[tokenize.TokenInfo], opening: int, closing: int
) -> tuple[tuple[int, int], ...]:
    """Return the token index ranges of one call's comma-separated arguments."""
    ranges: list[tuple[int, int]] = []
    depth = 0
    start = opening + 1
    for position in range(opening + 1, closing):
        token = tokens[position]
        if token.type != tokenize.OP:
            continue
        if token.string in "([{":
            depth += 1
        elif token.string in ")]}":
            depth -= 1
        elif token.string == "," and depth == 0:
            ranges.append((start, position))
            start = position + 1
    if start < closing:
        ranges.append((start, closing))
    return tuple(ranges)


def _keyword_name(
    tokens: Sequence[tokenize.TokenInfo], start: int, end: int
) -> str | None:
    """Return the keyword name of an argument range, or ``None``."""
    significant = [
        token
        for token in tokens[start:end]
        if token.type not in _MESSAGE_IGNORED_TOKENS
    ]
    if (
        len(significant) >= 2
        and significant[0].type == tokenize.NAME
        and significant[1].type == tokenize.OP
        and significant[1].string == "="
    ):
        return significant[0].string
    return None


def _literal_text(
    tokens: Sequence[tokenize.TokenInfo],
    start: int,
    end: int,
    constants: Mapping[str, tuple[str, ...]],
) -> tuple[str, ...]:
    """Return the literal text and known constant text in one argument range."""
    parts: list[str] = []
    for part in tokens[start:end]:
        if part.type in _MESSAGE_TEXT_TOKENS:
            parts.append(part.string)
        elif part.type == tokenize.NAME and part.string in constants:
            parts.extend(constants[part.string])
    return tuple(parts)


def _message_label_first(name: str, receiver: str | None, path: str) -> bool:
    """Return whether the first positional argument of the call is a label."""
    if name == "emit":
        return True
    if name == "fail" and receiver is None:
        return True
    return name in _MESSAGE_LABEL_FIRST and (
        (receiver is not None and receiver.endswith("support"))
        or path in _MESSAGE_LABEL_FIRST_PATHS
    )


def _call_end(tokens: Sequence[tokenize.TokenInfo], opening: int) -> int:
    """Return the index of the close parenthesis matching ``opening``."""
    depth = 0
    for position in range(opening, len(tokens)):
        token = tokens[position]
        if token.type != tokenize.OP:
            continue
        if token.string in "([{":
            depth += 1
        elif token.string in ")]}":
            depth -= 1
            if depth == 0:
                return position
    return len(tokens) - 1


def _forbidden_kinds(literals: Sequence[str]) -> tuple[str, ...]:
    """Return the forbidden punctuation names present in ``literals``."""
    joined = "".join(literals)
    kinds: list[str] = []
    for character, kind in _MESSAGE_FORBIDDEN:
        if character in joined and kind not in kinds:
            kinds.append(kind)
    return tuple(kinds)


def _wording_message(path: str, line: int, kind: str) -> str:
    """Return the located finding message for one forbidden punctuation kind."""
    return (
        f"{path}:{line}: nucleus message contains a {kind}, "
        "split it into another line or drop it"
    )


# --- removed skip mechanism ---------------------------------------------------

"""The paths whose files the skip scan reads, as git pathspecs."""
_SKIP_PATHSPECS = tuple(path.removesuffix("/") for path in REMOVED_SKIP_PATHS)

"""The paths a scoped skip scan may name."""
_SKIP_SCOPED_PREFIXES = REMOVED_SKIP_PATHS

"""Each removed construct and the pattern that finds it, in check order."""
_SKIP_CONSTRUCTS = (
    ("skip_step", re.compile(r"(^|[^A-Za-z0-9_])skip_step([^A-Za-z0-9_]|$)")),
    ("Skip-Step", re.compile(r"Skip-Step")),
    ("Invoke-SkippedStep", re.compile(r"Invoke-SkippedStep")),
    ("--skip-steps", re.compile(r"--skip-steps")),
    ("-SkipStep", re.compile(r"-SkipStep")),
    ("return 2", re.compile(r"(^|[^A-Za-z0-9_])return[ \t]+2([^0-9]|$)")),
    ("SKIPPED", re.compile(r"(^|[^A-Za-z0-9_])SKIPPED([^A-Za-z0-9_]|$)")),
    ("-SkipMessage", re.compile(r"-SkipMessage")),
    (
        "assert_skip",
        re.compile(r"(^|[^A-Za-z0-9_])assert_skip([^A-Za-z0-9_]|$)"),
    ),
    (
        "TESTS_SKIPPED",
        re.compile(r"(^|[^A-Za-z0-9_])TESTS_SKIPPED([^A-Za-z0-9_]|$)"),
    ),
)


def _removed_skip_mechanism(
    tree: Tree, has_args: bool, paths: tuple[str, ...]
) -> _Scanned:
    """Report skip constructs in the scanned files."""
    title = "removed skip mechanism"
    if has_args:
        files = tuple(path for path in paths if path.startswith(_SKIP_SCOPED_PREFIXES))
    else:
        files = tree.tracked(*_SKIP_PATHSPECS)
    findings: list[Finding] = []
    for path in files:
        if not _readable(tree, path):
            continue
        for number, line in enumerate(tree.lines(path), start=1):
            for construct, pattern in _SKIP_CONSTRUCTS:
                if pattern.search(line) is None:
                    continue
                findings.append(
                    Finding(
                        rule=title,
                        path=path,
                        line=number,
                        message=(
                            f"{path}:{number}: removed skip mechanism "
                            f"'{construct}'; declare applicability at "
                            "registration (-Platform/-Mode/-Requires)"
                        ),
                    )
                )
    return _Scanned(collect(title, findings), "no removed skip mechanism found.")


# --- nix file structure -------------------------------------------------------

"""The directories whose Nix files must follow the module file layout."""
_NIX_STRUCTURE_DIRS = ("src", "tests")


def _nix_file_structure(tree: Tree, has_args: bool, paths: tuple[str, ...]) -> _Scanned:
    """Report a Nix file that shadows a directory or repeats its parent's name."""
    title = "nix file structure"
    if has_args:
        files = tuple(
            path
            for path in paths
            if path.startswith(("src/", "tests/")) and path.endswith(".nix")
        )
    else:
        files = _walked_nix(tree, _NIX_STRUCTURE_DIRS)
    findings: list[Finding] = []
    for path in files:
        directory = path.removesuffix(".nix")
        if (tree.root / directory).is_dir():
            findings.append(
                Finding(
                    rule=title,
                    path=path,
                    message=(
                        f"nix file structure: '{path}' exists alongside directory "
                        f"'{directory}/' — move to '{directory}/default.nix' "
                        "(nix-authoring.instructions.md)"
                    ),
                )
            )
        name = path.rsplit("/", 1)[-1].removesuffix(".nix")
        parent = path.rsplit("/", 2)[-2]
        if name == parent:
            findings.append(
                Finding(
                    rule=title,
                    path=path,
                    message=(
                        f"nix file structure: '{path}' has same name as parent "
                        "directory — rename to 'default.nix' "
                        "(nix-authoring.instructions.md)"
                    ),
                )
            )
    return _Scanned(collect(title, findings), "nix file structure passed.")


# --- log capture pair policy --------------------------------------------------

"""The service definition files that must pair their two capture streams."""
_CAPTURE_EXTENSION = re.compile(r"\.(nix|sh|ps1|psm1|yml)$")

"""A capture directive that sends a stream to ``/dev/null``."""
_CAPTURE_DISCARD = re.compile(
    r"(StandardOutPath|StandardErrorPath|StandardOutput|StandardError)"
    r'\s*=\s*"/dev/null"'
)

"""A systemd output directive, which must have its error counterpart."""
_CAPTURE_SYSTEMD_OUT = re.compile(r"StandardOutput\s*=")

"""A systemd error directive, which must have its output counterpart."""
_CAPTURE_SYSTEMD_ERR = re.compile(r"StandardError\s*=")


def _log_capture_pair(tree: Tree, has_args: bool, paths: tuple[str, ...]) -> _Scanned:
    """Report service definitions that discard or merge a captured stream."""
    title = "log capture pair policy"
    if has_args:
        candidates = tuple(
            path for path in paths if scan_target(path, _CAPTURE_EXTENSION)
        )
    else:
        candidates = tuple(
            path for path in tree.tracked() if scan_target(path, _CAPTURE_EXTENSION)
        )
    files = tuple(path for path in candidates if (tree.root / path).is_file())
    findings: list[Finding] = []
    for path in files:
        findings.extend(_capture_file(tree, path, title))
    return _Scanned(collect(title, findings), "log capture pair policy passed.")


def _capture_file(tree: Tree, path: str, title: str) -> list[Finding]:
    """Return one service definition file's findings, in check order.

    A file may define several services, so the lone-stream check only fires for
    a family entirely absent from the other stream; a file declaring neither
    family is clean.
    """
    discards: list[str] = []
    merges: list[str] = []
    launchd_out = False
    launchd_err = False
    systemd_out = False
    systemd_err = False
    for number, line in enumerate(tree.lines(path), start=1):
        if _CAPTURE_DISCARD.search(line):
            discards.append(
                f"log capture pair: '{path}:{number}:{line}' discards a stream "
                "to /dev/null; capture stdout.log and stderr.log instead "
                "(output-handling.instructions.md)"
            )
        if "*>>" in line:
            merges.append(
                f"log capture pair: '{path}:{number}:{line}' merges stdout and "
                "stderr; use 1>> and 2>> into stdout.log and stderr.log"
            )
        if "StandardOutPath" in line:
            launchd_out = True
        if "StandardErrorPath" in line:
            launchd_err = True
        if _CAPTURE_SYSTEMD_OUT.search(line):
            systemd_out = True
        if _CAPTURE_SYSTEMD_ERR.search(line):
            systemd_err = True
    messages = [*discards, *merges]
    if launchd_out != launchd_err:
        messages.append(
            f"log capture pair: '{path}' declares only one of "
            "StandardOutPath/StandardErrorPath; declare both or neither"
        )
    if systemd_out != systemd_err:
        messages.append(
            f"log capture pair: '{path}' declares only one of "
            "StandardOutput/StandardError; declare both or neither"
        )
    return [Finding(rule=title, path=path, message=message) for message in messages]


# --- envrc ban policy ---------------------------------------------------------

"""The environment files a repo-local direnv would load."""
_ENVRC = ".envrc"

"""The directories the environment-file walk never enters."""
_ENVRC_PRUNE = (".git", "vendor")


def _envrc_ban(tree: Tree, has_args: bool, paths: tuple[str, ...]) -> _Scanned:
    """Report every repository-local ``.envrc``, which direnv would activate."""
    title = "envrc ban policy"
    if has_args:
        offenders = tuple(path for path in paths if path.rsplit("/", 1)[-1] == _ENVRC)
    else:
        offenders = tuple(
            path.removeprefix("./")
            for path in tree.files((".",), names=(_ENVRC,), prune=_ENVRC_PRUNE)
        )
    findings = [
        Finding(
            rule=title,
            path=path,
            message=(
                f"envrc ban: '{path}' exists; delete it (a repo-local .envrc "
                "would inject a devShell env at cd; see "
                "allow-and-deny-lists.instructions.md)"
            ),
        )
        for path in offenders
    ]
    return _Scanned(collect(title, findings), "envrc ban policy passed.")


# --- prompt template contract -------------------------------------------------

"""The prompt-template directories whose files must accept an argument slot."""
_PROMPT_DIRS = (".agents/prompts", "src/users/default/agents/prompts")

"""A VS Code variable, which never expands outside VS Code."""
_VSCODE_INPUT = "${input:"

"""The substituter variables a prompt template may use instead."""
_PROMPT_SLOT = re.compile(r"\$(ARGUMENTS|@|[0-9])|\$\{[0-9]+:-")

"""The standing orders that must carry a balanced embedded child-prompt block."""
_STANDING_ORDERS = (
    "src/users/default/agents/instructions/standing-orders.instructions.md"
)


def _prompt_template_contract(
    tree: Tree, has_args: bool, paths: tuple[str, ...]
) -> _Scanned:
    """Report prompt templates that discard typed text or use VS Code variables."""
    title = "prompt template contract"
    if has_args:
        files: list[str] = []
        for directory in _PROMPT_DIRS:
            files.extend(
                path
                for path in paths
                if path.startswith(f"{directory}/") and path.endswith(".md")
            )
    else:
        files = []
        for directory in _PROMPT_DIRS:
            files.extend(
                tree.gitignored(
                    tree.files(
                        (directory,),
                        names=("*.md",),
                        exclude=("*/vendor/*",),
                    )
                )
            )
    findings: list[Finding] = []
    if not has_args and not files:
        findings.append(
            Finding(
                rule=title,
                path=_PROMPT_DIRS[0],
                message=(
                    "no prompt templates found under "
                    f"{_PROMPT_DIRS[0]} or {_PROMPT_DIRS[1]}"
                ),
            )
        )
    for path in files:
        if not _readable(tree, path):
            continue
        lines = tree.lines(path)
        if any(_VSCODE_INPUT in line for line in lines):
            findings.append(
                Finding(
                    rule=title,
                    path=path,
                    message=(
                        f"{path}: VS Code ${{input:...}} cannot expand; use $1, "
                        "$@, or ${N:-default}"
                    ),
                )
            )
        if not any(_PROMPT_SLOT.search(line) for line in lines):
            findings.append(
                Finding(
                    rule=title,
                    path=path,
                    message=(
                        f"{path}: no argument slot; text typed after the command "
                        "is discarded"
                    ),
                )
            )
    balance = _prompt_block_balance(tree)
    if balance is not None:
        findings.append(Finding(rule=title, path=_STANDING_ORDERS, message=balance))
    return _Scanned(collect(title, findings), "prompt template contract passed.")


def _prompt_block_balance(tree: Tree) -> str | None:
    """Return the unbalanced-marker message, or ``None`` when the block is whole."""
    if not (tree.root / _STANDING_ORDERS).is_file():
        return None
    text = tree.text(_STANDING_ORDERS)
    if "child-prompt-block:begin" not in text:
        return None
    if "child-prompt-block:end" in text:
        return None
    return f"{_STANDING_ORDERS}: child-prompt-block markers are unbalanced"


# --- python interpreter policy ------------------------------------------------

"""The Python path extension the interpreter scan excludes."""
_PYTHON_IGNORED_EXTENSIONS = (".md",)

"""A shebang that names any Python interpreter, which selects the script."""
_PYTHON_SHEBANG = re.compile(r"^#!.*python")

"""A shebang that runs the ``python3`` name rather than the ``python`` command."""
_PYTHON3_SHEBANG = re.compile(r"^#!.*\bpython3(?:\.[0-9]+)?\b")

"""The future import that needs a reason on its own line."""
_PYTHON_FUTURE = re.compile(r"^\s*from\s+__future__\s+import\s+annotations(\W|$)")

"""The shipped tree roots whose script commands are scanned."""
_SHIPPED_PREFIXES = ("src/", "scripts/")

"""The script extensions whose command words are scanned for an invocation."""
_PYTHON_INVOCATION_EXTENSIONS = (
    ".sh",
    ".ps1",
    ".psm1",
    ".ps1.in",
    ".zsh",
    ".bash",
)

"""The shell wrappers that deliberately intercept the ``python3`` name."""
_PYTHON_INVOCATION_EXEMPT = frozenset(
    {
        "src/nucleus_utils/shell/init.zsh",
        "src/nucleus_utils/shell/profile.ps1.in",
    }
)

"""A Python 3 executable name, including a version and PowerShell's suffix."""
_PYTHON3_EXECUTABLE = r"python3(?:\.[0-9]+)?(?i:\.exe)?"

"""A command word for a Python 3 executable, optionally quoted or pathed."""
_PYTHON3_WORD = r"['\"]?(?:/usr/bin/)?" + _PYTHON3_EXECUTABLE + r"['\"]?(?=[ \t]|$)"

"""A command boundary that starts a shell or PowerShell command."""
_PYTHON3_COMMAND_START = (
    r"(?:^[ \t]*|[;&|(`][ \t]*|"
    r"\b(?:then|do|else|elif|if|while|until|nohup|time)[ \t]+|![ \t]+)"
)

"""A find action that starts the command it executes."""
_PYTHON3_FIND_EXEC = r"(?:^|[ \t])(?:-exec|-execdir|-ok|-okdir)[ \t]+"

"""A sudo argument-taking option, which consumes the following command token."""
_PYTHON3_SUDO_ARG_OPTION = (
    r"(?:-[ughprtTUCDRac]|--(?:user|group|host|prompt|role|type|"
    r"command-timeout|other-user|close-from|chdir|chroot|auth-type|"
    r"login-class))"
)

"""The sudo command wrapper with its options and option arguments."""
_PYTHON3_SUDO = (
    r"sudo(?:[ \t]+(?:--|" + _PYTHON3_SUDO_ARG_OPTION + r"(?:=[^\s]+|[ \t]+\S+)|"
    r"-{1,2}[A-Za-z0-9-]+(?:=[^\s]+)?))*[ \t]+"
)

"""The env command wrapper with its options and environment assignments."""
_PYTHON3_ENV = (
    r"env(?:[ \t]+(?:--|-[i0vS]+|"
    r"(?:-u|-C|--unset|--chdir)(?:=[^\s]+|[ \t]+\S+)|"
    r"--(?:ignore-environment|null|debug|split-string)|"
    r"[A-Za-z_][A-Za-z0-9_]*=\S+))*[ \t]+"
)

"""The xargs command wrapper with its options and option arguments."""
_PYTHON3_XARGS_NO_ARG = (
    r"(?:--|-[0rtpx]+|--(?:null|no-run-if-empty|verbose|interactive|exit))"
)

"""An xargs option that consumes the following token as its argument."""
_PYTHON3_XARGS_ARG = (
    r"(?:-[adEILlnPs]|--(?:arg-file|delimiter|eof|replace|max-lines|"
    r"max-args|max-procs|max-chars|process-slot-var))"
)

"""The xargs wrapper with its options and attached or separate arguments."""
_PYTHON3_XARGS = (
    r"xargs(?:[ \t]+(?:"
    + _PYTHON3_XARGS_NO_ARG
    + r"|"
    + _PYTHON3_XARGS_ARG
    + r"(?:=[^\s]+|[ \t]+\S+)|"
    + _PYTHON3_XARGS_ARG
    + r"[A-Za-z0-9{}=._-]+))*[ \t]+"
)

"""A command wrapper or assignment that precedes the executable word."""
_PYTHON3_PREFIX = (
    r"(?:[A-Za-z_][A-Za-z0-9_]*=\S*[ \t]+|"
    + _PYTHON3_SUDO
    + r"|"
    + _PYTHON3_ENV
    + r"|"
    + _PYTHON3_XARGS
    + r"|command(?:[ \t]+-p)?[ \t]+|"
    r"exec(?:[ \t]+-a[ \t]+\S+)?[ \t]+)"
)

"""A command position that starts a ``python3`` executable."""
_PYTHON3_INVOCATION = re.compile(
    r"(?:"
    + _PYTHON3_COMMAND_START
    + r"|"
    + _PYTHON3_FIND_EXEC
    + r")(?:"
    + _PYTHON3_PREFIX
    + r")*"
    + _PYTHON3_WORD
)


def _python_interpreter_policy(
    tree: Tree, has_args: bool, paths: tuple[str, ...]
) -> _Scanned:
    """Report a ``python3`` shebang or invocation or an unreasoned future import."""
    title = "python interpreter policy"
    scoped = paths if has_args else tree.tracked()
    candidates = tuple(
        path
        for path in scoped
        if _python_target(tree, path) or _python_invocation_target(path)
    )
    findings: list[Finding] = []
    for path in candidates:
        if not _readable(tree, path):
            continue
        for number, line in enumerate(tree.lines(path), start=1):
            if _PYTHON3_SHEBANG.search(line):
                findings.append(
                    Finding(
                        rule=title,
                        path=path,
                        line=number,
                        message=(
                            f"python interpreter policy: '{path}:{number}' uses a "
                            "python3 shebang; use '#!/usr/bin/env python'"
                        ),
                    )
                )
                continue
            if (
                _python_invocation_target(path)
                and not line.lstrip().startswith("#")
                and _PYTHON3_INVOCATION.search(line)
            ):
                findings.append(
                    Finding(
                        rule=title,
                        path=path,
                        line=number,
                        message=(
                            f"python interpreter policy: '{path}:{number}' uses a "
                            "python3 invocation; use 'python'"
                        ),
                    )
                )
                continue
            if _PYTHON_FUTURE.search(line) and "# WHY:" not in line:
                findings.append(
                    Finding(
                        rule=title,
                        path=path,
                        line=number,
                        message=(
                            f"python interpreter policy: '{path}:{number}' "
                            "imports annotations from __future__ without a "
                            "'# WHY:' reason; remove the import or name the "
                            "forward reference"
                        ),
                    )
                )
    return _Scanned(collect(title, findings), "python interpreter policy passed.")


def _python_target(tree: Tree, path: str) -> bool:
    """Return whether the interpreter scan may read ``path``.

    A Python source is a ``.py`` file, or an extensionless script whose first
    shebang names any Python interpreter. Markdown documents the patterns rather
    than running them, and the policy step files carry the pattern text itself.
    """
    if path.startswith(SCAN_EXCLUDED_PREFIXES):
        return False
    if path.endswith(_PYTHON_IGNORED_EXTENSIONS):
        return False
    name = path.rsplit("/", 1)[-1]
    if name in POLICY_STEP_LEAVES:
        return False
    if name.endswith(".py"):
        return True
    if "." in name:
        return False
    if not (tree.root / path).is_file():
        return False
    return any(_PYTHON_SHEBANG.search(line) for line in tree.lines(path))


def _python_invocation_target(path: str) -> bool:
    """Return whether ``path`` is a shipped script whose commands are scanned."""
    if path in _PYTHON_INVOCATION_EXEMPT:
        return False
    if not path.startswith(_SHIPPED_PREFIXES):
        return False
    return path.endswith(_PYTHON_INVOCATION_EXTENSIONS)


# --- instruction skill scope --------------------------------------------------

"""The project instructions that must not cite the user-scope skill bundles."""
_INSTRUCTION_DIR = ".agents/instructions"

"""The user-scope skill path a project instruction must not reference."""
_USER_SKILL_PATH = "src/users/default/agents/skills/"


def _instruction_skill_scope(
    tree: Tree, _has_args: bool, _paths: tuple[str, ...]
) -> _Scanned:
    """Report project instructions that cite the user-scope skill directory.

    The rule reads every project instruction in both modes: one stale path
    proves the split regressed, so a scoped subset cannot answer it.
    """
    title = "instruction skill scope"
    directory = tree.root / _INSTRUCTION_DIR
    files: tuple[str, ...] = ()
    if directory.is_dir():
        files = tuple(
            sorted(
                path
                for path in tree.files((_INSTRUCTION_DIR,), names=("*.md",))
                if path.removeprefix(f"{_INSTRUCTION_DIR}/").count("/") == 0
            )
        )
    findings: list[Finding] = []
    for path in files:
        if not _readable(tree, path):
            continue
        for number, line in enumerate(tree.lines(path), start=1):
            if _USER_SKILL_PATH not in line:
                continue
            findings.append(
                Finding(
                    rule=title,
                    path=path,
                    line=number,
                    message=(
                        f"instruction skill scope: '{path}:{number}' references "
                        f"{_USER_SKILL_PATH}; use .agents/skills/ instead "
                        "(agents-and-skills.instructions.md)"
                    ),
                )
            )
    return _Scanned(collect(title, findings), "instruction skill scope passed.")


# --- curl provisioning policy -------------------------------------------------

"""The directory whose artifact provisioning must use ``pkgs.fetchurl``."""
_CURL_DIR = "src/nucleus_utils/shell"

"""A comment line, which only describes a fetch command."""
_CURL_COMMENT = re.compile(r"^\s*#")

"""The separators a fetch command line splits on."""
_CURL_SEPARATORS = re.compile(r'[\s;|&()"${}]+')


def _curl_artifact_provisioning(
    tree: Tree, has_args: bool, paths: tuple[str, ...]
) -> _Scanned:
    """Report a shell script that invokes ``curl`` instead of pinning a fetch."""
    title = "curl provisioning policy"
    if has_args:
        files = tuple(
            path
            for path in paths
            if path.startswith(f"{_CURL_DIR}/") and path.endswith(".sh")
        )
    else:
        files = tree.tracked(f"{_CURL_DIR}/*.sh")
    findings: list[Finding] = []
    for path in files:
        if not _readable(tree, path):
            continue
        for number, line in enumerate(tree.lines(path), start=1):
            if _CURL_COMMENT.search(line):
                continue
            if any("curl" in token for token in _CURL_SEPARATORS.split(line.lower())):
                findings.append(
                    Finding(
                        rule=title,
                        path=path,
                        line=number,
                        message=(
                            f"curl provisioning: '{path}:{number}' invokes curl "
                            f"in {_CURL_DIR}/; use pkgs.fetchurl with a pinned SRI "
                            "hash in src/lockfiles/lockfile.json "
                            "(nix-authoring.instructions.md)"
                        ),
                    )
                )
    return _Scanned(collect(title, findings), "curl provisioning policy passed.")


# --- yaml extension policy ----------------------------------------------------

"""The YAML extension repository-owned files must not use."""
_YAML_EXTENSION = ".yaml"

"""The one upstream-required YAML file."""
_YAML_REQUIRED = ".sops.yaml"

"""A line that documents why an upstream ``.yaml`` name is required."""
_YAML_WHY = re.compile(r"^\s*# WHY:")


def _yaml_extension(tree: Tree, has_args: bool, paths: tuple[str, ...]) -> _Scanned:
    """Report a repository-owned ``.yaml`` file without a written exception."""
    title = "yaml extension policy"
    if has_args:
        candidates = tuple(path for path in paths if path.endswith(_YAML_EXTENSION))
    else:
        candidates = tree.tracked(f"*{_YAML_EXTENSION}")
    findings: list[Finding] = []
    for path in candidates:
        if not (tree.root / path).is_file():
            continue
        if path.rsplit("/", 1)[-1] == _YAML_REQUIRED:
            continue
        if any(_YAML_WHY.search(line) for line in tree.lines(path)):
            continue
        findings.append(
            Finding(
                rule=title,
                path=path,
                message=(
                    f"yaml extension policy: '{path}' is repo-owned .yaml; "
                    "rename to .yml or add a # WHY: exception comment"
                ),
            )
        )
    return _Scanned(collect(title, findings), "yaml extension policy passed.")


# --- fixture shape policy -----------------------------------------------------

"""The directory whose files are test inputs rather than scratch state."""
_FIXTURE_PREFIX = "tests/fixtures/"

"""An absolute home path, which pins a fixture to one machine."""
_HOME_PATHS = ("/Users/", "/home/")

"""The fixture subtree whose host-keyed homeDirectory values model platform homes."""
# WHY: the user-registry fixture intentionally models host-keyed homeDirectory
# values for MacBook, NixOS, and Windows, so its synthetic /Users/test-user and
# /home/test-user paths are fixture data rather than machine-specific repo paths.
# ref: allow-and-deny-lists.instructions.md#B8 -- host-keyed user-registry fixture
_FIXTURE_HOME_EXEMPT = "tests/fixtures/user-registry/"


def _fixture_shape(tree: Tree, has_args: bool, paths: tuple[str, ...]) -> _Scanned:
    """Report fixture contents that cannot be used portably."""
    title = "fixture shape policy"
    files = paths if has_args else tree.tracked(f"{_FIXTURE_PREFIX}*")
    findings: list[Finding] = []
    for path in files:
        if not path.startswith(_FIXTURE_PREFIX):
            continue
        if path.startswith(_FIXTURE_HOME_EXEMPT):
            continue
        if not (tree.root / path).is_file():
            continue
        if any(marker in line for line in tree.lines(path) for marker in _HOME_PATHS):
            findings.append(
                Finding(
                    rule=title,
                    path=path,
                    message=(
                        f"{path}: fixture contains an absolute home path; store "
                        "a repo-relative form"
                    ),
                )
            )
    return _Scanned(collect(title, findings), "fixture shape policy passed.")


# --- the rule table -----------------------------------------------------------

"""Every sub-check, in the order it runs."""
_RULES = (
    _Rule(
        "activation naming policy",
        _activation_naming,
        "activation naming policy check failed, error count {count}",
    ),
    _Rule(
        "config method compliance",
        _config_method,
        "config method compliance check failed, error count {count}",
    ),
    _Rule(
        "logging format policy",
        _logging_format,
        "logging format policy check failed, error count {count}",
    ),
    _Rule(
        "label literal policy",
        _label_literal,
        "label literal policy check failed, error count {count}",
    ),
    _Rule(
        "message wording policy",
        _message_wording,
        "message wording policy check failed, error count {count}",
    ),
    _Rule(
        "removed skip mechanism",
        _removed_skip_mechanism,
        "skip mechanism removal check failed, error count {count}",
    ),
    _Rule(
        "nix file structure",
        _nix_file_structure,
        "nix file structure check failed, error count {count}",
    ),
    _Rule(
        "log capture pair policy",
        _log_capture_pair,
        "log capture pair policy check failed, error count {count}",
    ),
    _Rule(
        "envrc ban policy",
        _envrc_ban,
        "envrc ban policy check failed, error count {count}",
    ),
    _Rule(
        "prompt template contract",
        _prompt_template_contract,
        "prompt template contract failed, error count {count}",
    ),
    _Rule(
        "python interpreter policy",
        _python_interpreter_policy,
        "python interpreter policy check failed, error count {count}",
    ),
    _Rule(
        "instruction skill scope",
        _instruction_skill_scope,
        "instruction skill scope check failed, error count {count}",
    ),
    _Rule(
        "curl provisioning policy",
        _curl_artifact_provisioning,
        "curl provisioning policy check failed, error count {count}",
    ),
    _Rule(
        "yaml extension policy",
        _yaml_extension,
        "yaml extension policy check failed, error count {count}",
    ),
    _Rule(
        "fixture shape policy",
        _fixture_shape,
        "fixture shape policy check failed, error count {count}",
    ),
)


def _readable(tree: Tree, path: str) -> bool:
    """Return whether ``path`` is a regular file a line scan may read.

    ``git ls-files`` also lists symbolic links, and one may point at a
    directory, so the tracked scans skip it instead of failing. A symlink to a
    file still reads through.
    """
    return (tree.root / path).is_file()


def _scoped(paths: tuple[str, ...], directory: str, extension: str) -> tuple[str, ...]:
    """Return the caller paths under ``directory`` with ``extension``."""
    return tuple(
        path
        for path in paths
        if path.startswith(directory) and path.endswith(extension)
    )
