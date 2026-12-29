"""The declarative grammar of ``nucleus utils``."""

from collections.abc import Sequence

from nucleus.core.cli import (
    CommandSpec,
    Option,
    Parsed,
    Positional,
    Subcommand,
    UsageError,
    render_usage,
)
from nucleus_logs import schemas

"""Public API of this module."""
__all__ = ("COMMAND_SPEC", "require_action")


def require_action(parsed: Parsed, actions: Sequence[str]) -> str:
    """Return the last parsed command token or raise a shared missing-action error."""
    if not parsed.command or parsed.command[-1] not in actions:
        raise UsageError(
            f"missing action ({', '.join(actions)})",
            render_usage(COMMAND_SPEC, command=parsed.command),
        )
    return parsed.command[-1]


def _flag(
    long: str,
    help_text: str,
    *,
    short: str | None = None,
    value: bool = False,
    choices: Sequence[str] = (),
    value_type: str | None = None,
    repeatable: bool = False,
) -> Option:
    """Return one option with its destination derived from the long name."""
    return Option(
        long=long,
        short=short,
        dest=long.removeprefix("--").replace("-", "_"),
        takes_value=value,
        choices=tuple(choices),
        repeatable=repeatable,
        help=help_text,
        value_type=value_type,
    )


def _pos(
    name: str,
    help_text: str,
    *,
    required: bool = True,
    variadic: bool = False,
    choices: Sequence[str] = (),
) -> Positional:
    """Return one positional argument declaration."""
    return Positional(
        name=name,
        help=help_text,
        required=required,
        variadic=variadic,
        choices=tuple(choices),
    )


def _verb(
    name: str,
    summary: str,
    *,
    options: Sequence[Option] = (),
    positionals: Sequence[Positional] = (),
    subcommands: Sequence[Subcommand] = (),
) -> Subcommand:
    """Return one utils verb node."""
    return Subcommand(
        name=name,
        summary=summary,
        handler=name,
        options=tuple(options),
        positionals=tuple(positionals),
        subcommands=tuple(subcommands),
    )


def _val(
    name: str,
    help_text: str,
    *,
    choices: Sequence[str] = (),
    value_type: str | None = None,
    repeatable: bool = False,
) -> Option:
    """Return a value-taking option."""
    return _flag(
        name,
        help_text,
        value=True,
        choices=choices,
        value_type=value_type,
        repeatable=repeatable,
    )


"""The shared ``--help`` flag descriptor."""
_HELP = _flag("--help", "Show help.", short="-h")

"""The PDF optimization verb."""
_OPTIMIZE_PDF = _verb(
    "optimize-pdf",
    "Optimize PDF files using Ghostscript.",
    options=(
        _val(
            "--preset",
            "Optimization preset.",
            choices=("default", "ebook", "prepress", "printer", "screen"),
            value_type="enum",
        ),
        _flag("--rm-bak", "Remove the .bak backup on success."),
        _flag("--pdf-only", "Optimize only inputs whose MIME type is application/pdf."),
    ),
    positionals=(_pos("file", "PDF file.", variadic=True),),
)

"""The metadata stripping verb."""
_STRIP_METADATA = _verb(
    "strip-metadata",
    "Strip personal metadata from files.",
    options=(
        _flag("--rm-bak", "Remove the .bak backup on success."),
        _flag("--dialog", "Show one popup listing the inputs that were not processed."),
    ),
    positionals=(_pos("file", "File.", variadic=True),),
)

"""The harness bridge verb."""
_HARNESS = _verb(
    "harness",
    "Harness bridge and guard verbs.",
    subcommands=(
        _verb(
            "send-notification",
            "Normalize a harness lifecycle event into a Hermes notification.",
            options=(_flag("--json", "Emit the result document as JSON."),),
            positionals=(
                _pos("harness", "Harness name."),
                _pos("event", "Lifecycle event."),
                _pos("text", "Optional message body.", required=False),
            ),
        ),
        _verb(
            "decide-call",
            "Read a harness hook payload on stdin and print a decision document.",
            positionals=(_pos("harness", "Harness name."),),
        ),
        _verb(
            "request-approval",
            "Request an approval decision for a harness tool call.",
            positionals=(
                _pos("harness", "Harness name."),
                _pos("tool", "Tool name.", required=False),
                _pos("summary", "Call summary.", required=False),
                _pos("timeout-seconds", "Wait override in seconds.", required=False),
            ),
        ),
        _verb(
            "continue-turn",
            "End a harness turn: notify and inject one queued remote prompt.",
            positionals=(_pos("harness", "Harness name."),),
        ),
        _verb(
            "report-sandbox",
            "Detect, record, and report sandbox state changes for a harness session.",
            options=(
                _val(
                    "--format",
                    "Output format.",
                    choices=("text", "claude", "cursor", "check"),
                    value_type="enum",
                ),
                _val(
                    "--session-id", "Harness session identifier.", value_type="string"
                ),
            ),
            positionals=(_pos("harness", "Harness name."),),
        ),
        _verb(
            "check-deletion",
            "Evaluate deletion commands against the safe-delete policy.",
            options=(
                _val("--settings", "Filter settings JSON.", value_type="string"),
                _val("--command", "Command text to evaluate.", value_type="string"),
                _flag(
                    "--hook",
                    "Read hook payload on stdin and emit hook protocol output.",
                ),
            ),
        ),
        _verb(
            "merge-models",
            "Merge LiteLLM gateway model aliases into harness config files.",
            options=(
                _flag("--check", "Verify merged state without writing."),
                _val("--registry", "Registry JSON path.", value_type="path"),
                _val(
                    "--home",
                    "Home directory for resolving target paths.",
                    value_type="path",
                ),
                _val(
                    "--repo-root",
                    "Repository root for resolving payload and registry paths.",
                    value_type="path",
                ),
                _val(
                    "--harness",
                    "Only process this harness id.",
                    repeatable=True,
                    value_type="string",
                ),
                _val(
                    "--host",
                    "Limit host-split config paths to this host key.",
                    value_type="string",
                ),
                _val(
                    "--litellm-master-key-file",
                    "Read the LiteLLM master key from this file.",
                    value_type="path",
                ),
            ),
        ),
        _verb(
            "provision-models",
            "Create harness config directories and merge model aliases.",
            positionals=(
                _pos("repo-root", "Repository root."),
                _pos("host", "Host key."),
                _pos("home", "Home directory."),
                _pos("master-key-file", "LiteLLM master key file.", required=False),
            ),
        ),
    ),
)

"""The agents convergence verb."""
_AGENTS = _verb(
    "agents",
    "Converge the shared ~/.agents tree and the pinned superpowers plugin.",
    subcommands=(
        _verb(
            "sync-config",
            "Link the user's agents overlay into ~/.agents.",
            positionals=(
                _pos("repo_root", "Repository root."),
                _pos("user", "User name."),
            ),
        ),
        _verb(
            "sync-pi",
            "Seed ~/.pi/agent from the default tree.",
            positionals=(_pos("repo_root", "Repository root."),),
        ),
        _verb(
            "link-superpowers",
            "Point the USER root plugin at the superpowers source.",
            positionals=(_pos("source", "Source path."),),
        ),
        _verb(
            "link-superpowers-opencode",
            "Bridge the opencode plugin onto the checkout link.",
        ),
    ),
)

"""The artifacts deployment verb."""
_ARTIFACTS = _verb(
    "artifacts",
    "Deploy pinned, Nix-verified artifacts.",
    subcommands=(
        _verb(
            "deploy-models",
            "Copy each GGUF file the manifest names.",
            positionals=(
                _pos("model-dir", "Model directory."),
                _pos("models-json", "Models manifest."),
            ),
        ),
        _verb(
            "unpack-corpus",
            "Unpack the cmudict archive.",
            positionals=(
                _pos("data-dir", "Data directory."),
                _pos("source-zip", "Source archive."),
            ),
        ),
    ),
)


def _positional_list(
    names: Sequence[tuple[str, str, bool, bool]],
) -> tuple[Positional, ...]:
    """Build positionals from ``(name, help, required, variadic)`` rows."""
    return tuple(
        _pos(name, help_text, required=required, variadic=variadic)
        for name, help_text, required, variadic in names
    )


"""The config provisioning verb."""
_CONFIGS = _verb(
    "configs",
    "App config merges and data-directory provisioning.",
    subcommands=(
        _verb(
            "converge-toolchain-links",
            "Point links named in the targets document at their store paths.",
            positionals=_positional_list(
                (
                    ("link-dir", "Link directory.", True, False),
                    ("targets-json", "Targets document.", True, False),
                )
            ),
        ),
        _verb("ensure-rip-graveyard", "Create the RIP graveyard directory."),
        _verb(
            "merge-libreoffice",
            "Merge managed entries into LibreOffice registrymodifications.xcu.",
            positionals=_positional_list(
                (
                    ("xcu-file", "Xcu file.", True, False),
                    ("entries", "Paired path, name, and value arguments.", False, True),
                )
            ),
        ),
        _verb(
            "merge-obsidian",
            "Merge managed advanced settings into obsidian.json.",
            positionals=(_pos("managed-json", "Managed JSON."),),
        ),
        _verb(
            "merge-picard",
            "Upsert managed Picard INI entries.",
            positionals=(_pos("defaults-ini", "Defaults INI."),),
        ),
        _verb(
            "merge-qtpass",
            "Write managed QtPass settings.",
            positionals=(_pos("managed-json", "Managed JSON."),),
        ),
        _verb(
            "merge-rimsort",
            "Merge managed RimSort settings.",
            positionals=(_pos("managed-json", "Managed JSON."),),
        ),
        _verb(
            "provision-data-directory",
            "Create declared data entries.",
            positionals=_positional_list(
                (
                    ("home", "Home directory.", True, False),
                    ("manifest-json", "Manifest JSON.", True, False),
                )
            ),
        ),
        _verb(
            "provision-steamcmd",
            "Link SteamCMD where RimSort expects it.",
            positionals=_positional_list(
                (
                    ("steamcmd-store-path", "SteamCMD store path.", True, False),
                    ("managed-json", "Managed JSON.", True, False),
                )
            ),
        ),
    ),
)

"""The dev checkout provisioning verb."""
_DEV_REPOS = _verb(
    "dev-repos",
    "Provision declared dev checkouts.",
    subcommands=(
        _verb(
            "provision",
            "Link or clone declared repositories.",
            positionals=_positional_list(
                (
                    ("home", "Home directory.", True, False),
                    ("git", "Git executable.", True, False),
                    ("ssh-command", "SSH command.", True, False),
                    ("json", "Declaration document.", True, False),
                )
            ),
        ),
    ),
)

"""The editor config convergence verb."""
_EDITORS = _verb(
    "editors",
    "Editor config convergence.",
    subcommands=(
        _verb(
            "sync-vscode",
            "Converge VS Code managed config.",
            options=(
                _val("--repo-root", "Repository root."),
                _val("--user", "User name."),
                _val("--stable-base", "Stable base path."),
                _val("--insiders-base", "Insiders base path."),
                _val("--keybindings", "Keybindings file."),
                _val("--chat-language-models", "Chat language models file."),
            ),
        ),
        _verb(
            "sync-cursor",
            "Bridge ~/.cursor onto the shared agents tree.",
            options=(
                _val("--repo-root", "Repository root."),
                _val("--user", "User name."),
            ),
        ),
        _verb(
            "sync-vscode-extensions",
            "Link VS Code extensions from the store.",
            options=(_val("--extension-store", "Extension store."),),
        ),
        _verb(
            "sync-cursor-extensions",
            "Link Cursor extensions from the store.",
            options=(_val("--extension-store", "Extension store."),),
        ),
        _verb(
            "launch-nvim",
            "Point the nvim launcher at a path.",
            positionals=(_pos("path", "Executable path."),),
        ),
    ),
)

"""The Hermes backup verb."""
_HERMES_BACKUP = _verb(
    "hermes-backup",
    "Write one full archive or one quick snapshot.",
    positionals=(_pos("mode", "Backup mode.", choices=("full", "quick")),),
)
"""The Hermes restore verb."""
_HERMES_RESTORE = _verb(
    "hermes-restore",
    "Import the newest full archive.",
    options=(_flag("--force", "Replace live Hermes state even when newer."),),
)

"""The output verb names."""
_OUTPUT_VERBS = ("say", "error", "warn", "notice", "dry-run", "done", "die")
"""The output verb declaration."""
_OUTPUT = _verb(
    "output",
    "Print one F1 line through the shared grammar.",
    subcommands=tuple(
        _verb(
            name,
            f"{name} line.",
            options=(_val("--label", "Override the output label."),),
            positionals=()
            if name == "done"
            else (_pos("message", "Message words.", variadic=True),),
        )
        for name in _OUTPUT_VERBS
    ),
)

"""The secrets materialization verb."""
_SECRETS = _verb(
    "secrets",
    "Materialize and verify the current user's SOPS secret payloads.",
    subcommands=(
        _verb(
            "materialize",
            "Materialize the user's decrypted SOPS payloads.",
            options=tuple(
                _val(name, name)
                for name in (
                    "--repo-root",
                    "--username",
                    "--gpg",
                    "--git",
                    "--ssh-keygen",
                    "--ssh-add",
                    "--sops",
                    "--host-key-path",
                    "--machine-age-key-path",
                )
            ),
        ),
        _verb(
            "verify",
            "Verify host decryption of every registered SOPS file.",
            options=tuple(
                _val(name, name)
                for name in (
                    "--gpg",
                    "--ssh-to-age",
                    "--ssh-keygen",
                    "--gnupg-home",
                    "--sops-files",
                    "--git-identity",
                    "--ssh-private-key",
                    "--ssh-public-key",
                    "--managed-gpg-keys",
                    "--managed-ssh-key-paths",
                    "--managed-ssh-keys",
                )
            ),
        ),
        _verb(
            "derive-host-age-key",
            "Derive the machine age identity from the host SSH key.",
            options=tuple(
                _val(name, name)
                for name in ("--ssh-to-age", "--owner", "--destination")
            ),
        ),
        _verb(
            "wait-for-sops",
            "Wait until sops-nix materializes every path.",
            positionals=(_pos("path", "Materialized path.", variadic=True),),
        ),
        _verb(
            "configure-gpg-agent",
            "Point the GnuPG agent at pinentry.",
            options=(_val("--pinentry", "Pinentry binary."),),
        ),
    ),
)

"""The skills convergence verb."""
_SKILLS = _verb(
    "skills",
    "Converge committed and fetched skills.",
    subcommands=(
        _verb(
            "clawhub",
            "Install manifest skills and remove dropped fetched directories.",
            positionals=_positional_list(
                (
                    ("repo-root", "Repository root.", True, False),
                    ("user", "User name.", True, False),
                )
            ),
        ),
        _verb(
            "committed",
            "Link committed skills and an optional extra source.",
            positionals=_positional_list(
                (
                    ("repo-root", "Repository root.", True, False),
                    ("user", "User name.", True, False),
                    ("extra-skills-source", "Extra skills source.", False, False),
                )
            ),
        ),
    ),
)

"""The symlink bookkeeping verb."""
_SYMLINKS = _verb(
    "symlinks",
    "Activation-side symlink bookkeeping.",
    subcommands=(
        _verb(
            "ensure",
            "Point a link at an absolute source.",
            positionals=_positional_list(
                (
                    ("context", "Context.", True, False),
                    ("source", "Source path.", True, False),
                    ("link", "Link path.", True, False),
                )
            ),
        ),
        _verb(
            "ensure-link-parents",
            "Create manifest and link parent directories.",
            positionals=_positional_list(
                (
                    ("manifest", "Manifest path.", True, False),
                    ("paths-json", "Paths JSON.", True, False),
                )
            ),
        ),
        _verb(
            "finalize",
            "Protect listed links and write the manifest.",
            positionals=_positional_list(
                (
                    ("manifest", "Manifest path.", True, False),
                    ("links-json", "Links JSON.", True, False),
                    ("document", "Document text.", True, False),
                )
            ),
        ),
        _verb(
            "manage",
            "Apply one pass to out-of-store manifest rows.",
            positionals=(
                _pos(
                    "mode",
                    "Pass mode.",
                    choices=("protect", "unprotect", "verify"),
                ),
                _pos("context", "Context."),
                _pos("rows-json", "Rows JSON."),
            ),
        ),
        _verb(
            "protect",
            "Set the immutable flag on one link.",
            positionals=_positional_list(
                (
                    ("context", "Context.", True, False),
                    ("path", "Link path.", True, False),
                )
            ),
        ),
        _verb(
            "provision",
            "Clear immutable flags from declared links.",
            positionals=_positional_list(
                (
                    ("manifest", "Manifest path.", True, False),
                    ("links-json", "Links JSON.", False, False),
                )
            ),
        ),
        _verb(
            "seed-writable",
            "Point a target at a live-checkout relative path.",
            positionals=_positional_list(
                (
                    ("target", "Target path.", True, False),
                    ("repo-rel-path", "Repo-relative path.", True, False),
                    ("host", "Host name.", False, False),
                )
            ),
        ),
        _verb(
            "unprotect",
            "Clear the immutable flag on one link.",
            positionals=_positional_list(
                (
                    ("context", "Context.", True, False),
                    ("path", "Link path.", True, False),
                )
            ),
        ),
        _verb(
            "write-method1-manifest",
            "Write the deployed method-1 manifest atomically.",
            positionals=_positional_list(
                (
                    ("path", "Manifest path.", True, False),
                    ("entries-json", "Entries JSON.", True, False),
                )
            ),
        ),
    ),
)

"""The integration names ``shell log`` accepts."""
_LOG_INTEGRATIONS = tuple(sorted(schemas.PLAIN_LOG_INTEGRATIONS.values()))

"""The plain line levels ``shell log`` accepts."""
_LOG_LEVELS = ("notice", "warning", "error")

"""The shell fact and filter verb."""
_SHELL = _verb(
    "shell",
    "Facts and filters a POSIX script takes from this command.",
    subcommands=(
        _verb(
            "command-label",
            "Print the F1 label a script path implies.",
            positionals=(_pos("script-path", "Script path."),),
        ),
        _verb("filter-nix-dev-env", "Filter Nix dev environment output."),
        _verb(
            "hook",
            "Run the shell hook for one event.",
            positionals=(
                _pos(
                    "event",
                    "Hook event.",
                    choices=("chpwd", "precmd", "startup"),
                ),
                _pos("pwd", "Working directory."),
            ),
        ),
        _verb(
            "log",
            "Append one plain activity log line.",
            positionals=(
                _pos(
                    "integration",
                    "Integration name.",
                    choices=_LOG_INTEGRATIONS,
                ),
                _pos(
                    "level",
                    "Message level.",
                    choices=_LOG_LEVELS,
                ),
                _pos("message", "Message words.", variadic=True),
            ),
        ),
        _verb(
            "print-usage",
            "Print one usage line.",
            positionals=(
                _pos("name", "Command name."),
                _pos("options", "Options text.", required=False),
                _pos("detail", "Detail line.", required=False),
            ),
        ),
        _verb(
            "repo-root",
            "Print the live checkout path.",
            positionals=(_pos("script-dir", "Script directory.", required=False),),
        ),
        _verb(
            "require-command",
            "Require every named command on PATH.",
            positionals=(_pos("name", "Command name.", variadic=True),),
        ),
        _verb(
            "run-nix",
            "Run one command and stream its output.",
            positionals=(
                _pos("command", "Command name."),
                _pos("args", "Command arguments.", required=False, variadic=True),
            ),
        ),
        _verb("user-root", "Print the USER data root."),
        _verb(
            "zsh-agent-session",
            "Check whether any named variable or devin path exists.",
            positionals=_positional_list(
                (
                    ("env-var-names", "Environment variable names.", True, False),
                    ("devin-path", "Devin path.", True, False),
                )
            ),
        ),
        _verb(
            "zsh-mkdir-mark",
            "Mark iCloud exclusions for created directories.",
            positionals=_positional_list(
                (
                    ("cwd", "Working directory.", True, False),
                    ("args", "mkdir arguments.", False, True),
                )
            ),
        ),
        _verb(
            "zsh-run-command",
            "Run a wrapper command.",
            positionals=_positional_list(
                (
                    ("name", "Command name.", True, False),
                    ("default-dev-tools", "Default dev tools.", True, False),
                    ("args", "Command arguments.", False, True),
                )
            ),
        ),
        _verb("zsh-scrub-env", "Write NUL-delimited unset and export actions."),
    ),
)

"""The user config resolution verb."""
_USER_CONFIG = _verb(
    "user-config",
    "Resolve a per-user overlay source.",
    subcommands=(
        _verb(
            "entry",
            "Print one overlay entry path.",
            positionals=_positional_list(
                (
                    ("repo-root", "Repository root.", True, False),
                    ("user", "User name.", True, False),
                    ("config", "Config name.", True, False),
                    ("entry", "Entry name.", True, False),
                )
            ),
        ),
        _verb(
            "file",
            "Print one overlay file path.",
            positionals=_positional_list(
                (
                    ("repo-root", "Repository root.", True, False),
                    ("user", "User name.", True, False),
                    ("config", "Config name.", True, False),
                    ("relative", "Relative path.", True, False),
                )
            ),
        ),
        _verb(
            "list",
            "Print every first-level entry name.",
            positionals=_positional_list(
                (
                    ("repo-root", "Repository root.", True, False),
                    ("user", "User name.", True, False),
                    ("config", "Config name.", True, False),
                )
            ),
        ),
    ),
)

"""The wallpaper provision verb."""
_WALLPAPER = _verb(
    "wallpaper",
    "Provision the managed wallpaper gallery.",
    subcommands=(
        _verb(
            "provision",
            "Provision the managed wallpaper gallery.",
            options=tuple(
                _val(name, name)
                for name in (
                    "--pictures",
                    "--sops-dir",
                    "--desktoppr",
                    "--items",
                    "--plain",
                    "--converge",
                )
            ),
        ),
    ),
)

"""The zsh completion installation verb."""
_INSTALL_COMPLETIONS = _verb(
    "install-zsh-completions",
    "Generate and deploy zsh completion files.",
    positionals=_positional_list(
        (
            ("bin", "Tool binaries in order.", True, True),
            ("dir", "Committed completions directory.", True, False),
        )
    ),
)

"""The clipboard copy verb."""
_COPY_CLIPBOARD = _verb("copy-to-clipboard", "Copy stdin to the system clipboard.")

"""The declarative grammar of ``nucleus utils``."""
COMMAND_SPEC = CommandSpec(
    name="utils",
    summary="Run nucleus utility subcommands and harness bridge/guard entry points.",
    description="Grouped nucleus user utilities.",
    options=(_HELP,),
    subcommands=(
        _OPTIMIZE_PDF,
        _STRIP_METADATA,
        _HARNESS,
        _AGENTS,
        _ARTIFACTS,
        _COPY_CLIPBOARD,
        _CONFIGS,
        _DEV_REPOS,
        _EDITORS,
        _HERMES_BACKUP,
        _HERMES_RESTORE,
        _INSTALL_COMPLETIONS,
        _OUTPUT,
        _SECRETS,
        _SHELL,
        _SKILLS,
        _SYMLINKS,
        _USER_CONFIG,
        _WALLPAPER,
    ),
)
