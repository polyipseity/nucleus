"""The usage texts ``nucleus utils`` prints."""

"""Public API of this module."""
__all__ = (
    "AGENTS",
    "ARTIFACTS",
    "COMMAND",
    "COMPLETIONS",
    "CONFIGS",
    "DEV_REPOS",
    "EDITORS",
    "HARNESS",
    "OUTPUT",
    "SECRETS",
    "SHELL",
    "SKILLS",
    "SYMLINKS",
    "USER_CONFIG",
    "WALLPAPER",
)

"""Top-level help: the subcommand surface, the presets, and the shared options."""
COMMAND = """usage: nucleus utils optimize-pdf [--preset <name>] [--rm-bak] [--pdf-only] <file>... | strip-metadata [--rm-bak] [--dialog] <file>... | copy-to-clipboard | agents <verb> [args...] | artifacts <verb> [args...] | configs <verb> [args...] | dev-repos <verb> [args...] | editors <verb> [args...] | harness <verb> [args...] | hermes-backup {full|quick} | install-zsh-completions <bin>... <dir> | output <verb> [args...] | secrets <verb> [args...] | shell <verb> [args...] | skills <verb> [args...] | symlinks <verb> [args...] | user-config <verb> [args...] | wallpaper <verb> [args...]
  Grouped nucleus user utilities. optimize-pdf/strip-metadata process files; copy-to-clipboard
  copies stdin to the system clipboard through one backend choice; agents converges the shared
  ~/.agents tree and the pinned superpowers plugin; configs merges the managed
  subset of an app's own config and creates the declared ~/data entries; dev-repos provisions the
  declared ~/dev checkouts; editors converges VS Code's and Cursor's managed config; harness groups
  notification, approval, filter, drive, sandbox reporting, deletion checking, and model merge
  verbs; output prints one F1 line for a shell caller; secrets materializes and verifies the
  current user's SOPS payloads; symlinks is the bookkeeping the activation writes and the check
  reads back.

  -h|--help  Show usage.

Subcommands:
  optimize-pdf [--preset <name>] [--rm-bak] [--pdf-only] <file>...
              Optimize PDF files using Ghostscript. Keeps a .bak backup by default.

  strip-metadata [--rm-bak] [--dialog] <file>...
              Strip personal metadata from files. Uses mat2 for OOXML
              (.docx/.xlsx/.pptx) and exiftool for other formats.
              ICC color profiles are preserved for correct color rendering.
              Legacy OLE2 files (.doc/.xls/.ppt) and PDF files are skipped
              with a warning.

  harness <verb> [args...]
              Harness bridge and guard entry points. Run `nucleus utils harness --help` for verbs.

  agents <verb> [args...]
              Activation-side agent tree convergence. Run `nucleus utils agents --help` for verbs.

  artifacts <verb> [args...]
              Activation-side pinned artifact deployment. Run `nucleus utils artifacts --help` for verbs.

  hermes-backup {full|quick}
              Write one full archive under data/hermes-agent/backups or one
              native quick snapshot under HERMES_HOME/state-snapshots.

  hermes-restore [--force]
              Import the newest full archive unless live Hermes state is newer.

  configs <verb> [args...]
              Activation-side app config merges and data-directory provisioning. Run `nucleus utils configs --help` for verbs.

  dev-repos <verb> [args...]
              Activation-side dev checkout provisioning. Run `nucleus utils dev-repos --help` for verbs.

  symlinks <verb> [args...]
              Activation-side symlink bookkeeping. Run `nucleus utils symlinks --help` for verbs.

  editors <verb> [args...]
              Editor config convergence. Run `nucleus utils editors --help` for verbs.

  install-zsh-completions <bin>... <dir>
              Generate each tool's zsh completion file when it is stale, then copy the
              committed _nucleus* files from <dir>. Activation runs it once per apply.

  output <verb> [args...]
              Print one F1 line through the shared grammar. Run `nucleus utils output --help` for verbs.

  secrets <verb> [args...]
              Materialize and verify the current user's SOPS secret payloads. Run `nucleus utils secrets --help` for verbs.

  shell <verb> [args...]
              Facts and filters a POSIX script takes from this command. Run `nucleus utils shell --help` for verbs.

  skills <verb> [args...]
              Converge the fetched skills the ClawHub manifest lists. Run `nucleus utils skills --help` for verbs.

  user-config <verb> [args...]
              Resolve a per-user overlay source. Run `nucleus utils user-config --help` for verbs.

  wallpaper <verb> [args...]
              Activation-side wallpaper gallery provisioning. Run `nucleus utils wallpaper --help` for verbs.

  optimize-pdf presets (default: default):
    default   - high quality
    ebook     - medium quality (good for e-readers)
    prepress  - high quality (preserves color, suitable for printing)
    printer   - medium quality for printing
    screen    - low quality (smallest file)

  Common options:
    --rm-bak  Remove the .bak backup on success (kept by default).
    --pdf-only  Optimize only inputs whose MIME type is application/pdf
              (Nautilus cannot filter a selection by type).
    --dialog  Show one popup listing the inputs that were not processed
              (strip-metadata only). Needed by GUI callers: a Finder Quick
              Action discards the action's stdout and stderr, so a modal
              dialog is the only feedback the user cannot miss.

  Inputs that cannot be processed are listed at the end; with --dialog the list
  is shown in a modal popup. If a .bak file already exists for an input, that
  input is refused. On failure, the original file is restored from backup.
"""

"""Pinned artifact help: the two deploy verbs the activation calls."""
ARTIFACTS = """usage: nucleus utils artifacts <verb> [args...]

Deploy a pinned, Nix-verified artifact into the directory its consumer reads.

Verbs:
  deploy-models <model-dir> <models-json>
              Copy each GGUF file <models-json> names into <model-dir>, skipping a
              file whose SHA-256 already matches. The manifest is
              [{"file": "<name>", "source": "<store path>"}, ...].
  unpack-corpus <data-dir> <source-zip>
              Unpack the cmudict archive into <data-dir>/corpora, and record the
              archive's SHA-256 so a repeated apply does not unpack again.

  -h|--help  Show usage.
"""

"""Agent tree help: the four convergence steps and the tree each one owns."""
AGENTS = """usage: nucleus utils agents <verb> [args...]

Converge the shared ~/.agents tree and the pinned superpowers plugin, as the four
scripts under src/scripts/agents/ did.

Verbs:
  sync-config <repo-root> <user>
              Link every directory entry of the user's agents overlay into
              ~/.agents, drop the managed links whose source is gone, and bridge
              ~/.config/opencode/opencode.jsonc onto the live checkout.
  sync-pi <repo-root>
              Seed ~/.pi/agent from src/users/default/pi, then link the
              superpowers extension in that directory.
  link-superpowers <source>
              Point <USER root>/plugins/superpowers at <source>.
  link-superpowers-opencode
              Bridge ~/.opencode/plugins/superpowers onto the checkout link above.

  -h|--help  Show usage.
"""

"""Harness help: every verb, its arguments, and where it dispatches."""
HARNESS = """usage: nucleus utils harness <verb> [args...]

Harness bridge and guard verbs.

Verbs:
  send-notification <harness> <event> [text]
              Normalize a harness lifecycle event into a Hermes notification.
              Dispatches to src/scripts/notify/harness/send-notification.sh.

  decide-call <harness>
              Read a harness hook payload on stdin and print a decision document.
              Dispatches to src/scripts/notify/harness/decide-call.sh.

  request-approval <harness> <tool> <summary> [timeout-seconds]
              Request an approval decision and print one typed JSON document.
              Dispatches to src/scripts/notify/harness/request-approval.sh.

  continue-turn <harness>
              End a harness turn: notify and inject one queued remote prompt.
              Dispatches to src/scripts/notify/harness/continue-turn.sh.

  report-sandbox <harness> [--format <text|claude|cursor|check>] [--session-id <id>]
              Detect the current sandbox state, compare it with the recorded
              state for the harness session, emit context on a change or first
              observation, and update the record.
    --format <text|claude|cursor|check>  Output format.
    --session-id <id>  Harness session identifier.

  check-deletion [--settings <json>] [--command <text>] [--hook]
              Evaluate deletion commands against the safe-delete policy.
              Dispatches to src/scripts/notify/filters/safe-delete.ts.
    --settings <json>  Filter settings JSON.
    --command <text>   Command text to evaluate.
    --hook             Read hook payload on stdin and emit hook protocol output.

  merge-models [--check] [--registry <path>] [--home <dir>] [--repo-root <dir>] [--harness <id>] [--host <host>]
              Merge LiteLLM gateway model aliases into harness config files.
              Registry: src/modules/configs/harness-models.json.
    --check            Verify merged state without writing; exit non-zero on drift.
    --registry <path>  Registry JSON path.
    --home <dir>       Home directory for resolving target paths.
    --repo-root <dir>  Repository root for resolving payload and registry paths.
    --harness <id>     Only process this harness id (repeatable).
    --host <host>      Limit host-split config paths to this host key.

  provision-models <repo-root> <host> <home> <python> [master-key-file]
              Create each harness's config directory, then merge the LiteLLM
              gateway model aliases into its config. Activation runs it once.
              <python> is the interpreter the merge runs on; <master-key-file>
              carries the LiteLLM master key the merged config refers to.
"""

"""F1 printer help: the shell-callable line verbs and their arguments."""
OUTPUT = """usage: nucleus utils output <verb> [--label <label>] <message>...

Print one F1 line through the shared grammar, so a shell script keeps no second
implementation of it.

Verbs:
  say <message>...
              Print one unlevelled line on stdout.

  error <message>...
              Print one error line on stderr, then exit 1.

  warn <message>...
              Print one warning line on stderr.

  notice <message>...
              Print one [notice] line on stdout.

  dry-run <message>...
              Print one [dry-run] line on stdout.

  done        Print the closing done line on stdout, which carries no message.

  die <message>...
              Print one error line on stderr, then exit 1. A command cannot end
              its caller, so a call site that must stop writes the status check
              itself: `nucleus utils output die --label <label> \"<message>\" || exit 1`.

Arguments:
  --label <label>
              Name the line's command, overriding the label the script sets in
              NUCLEUS_OUTPUT_LABEL. Every unlabelled call uses that variable, and
              a call with neither is refused rather than printed under a guess.
              Only a leading pair is an option, as the shell read its -l pair;
              a later --label is a word of the message.

  <message>...
              The words of one line, joined with single spaces. Each extra
              argument is another word of the same line, never an extra line,
              because the shell joined \"$*\" into one message.

  -h|--help  Show usage.
"""

"""Symlink bookkeeping help: the activation verbs and their arguments."""
SYMLINKS = """usage: nucleus utils symlinks <verb> [args...]

Activation-side symlink bookkeeping.

Verbs:
  ensure <context> <source> <link>
              Point <link> at the absolute <source>, replacing a stale link and
              never clobbering a real file. The new link is protected on Darwin.
              The editor and wallpaper bridges run it after resolving a source.

  ensure-link-parents <manifest> <paths-json>
              Create the manifest's directory and the parent directory of every
              link path in the JSON array. Activation runs it before linkGeneration.

  finalize <manifest> <links-json> <document>
              Protect every link in the JSON array, then write <document> to
              <manifest>. A listed path that is not a symlink is an error,
              because linkGeneration did not converge.

  manage <protect|unprotect|verify> <context> <rows-json>
              Apply one pass to the out-of-store manifest rows. A writable row
              is unprotected even on protect, so applications can write through
              it. Verify fails on an absent path or a dangling link.

  protect <context> <path>
              Set the Darwin immutable flag on one managed link.

  provision <manifest> [<links-json>]
              Clear the immutable flag from the links this generation declares
              and from the links <manifest> names, before linkGeneration.

  seed-writable <target> <repo-rel-path> [host]
              Point <target> at <repo-rel-path> inside the live checkout, which
              is resolved at activation time. A stale link is unprotected and
              replaced; a real file is never clobbered.

  unprotect <context> <path>
              Clear the Darwin immutable flag from one managed link.

  write-method1-manifest <path> <entries-json>
              Write the deployed method-1 manifest atomically, replacing any
              previous one. Every entry must be an absolute path, because the
              check's walk must not depend on the caller's working directory.

  -h|--help  Show usage.
"""

"""Zsh completion deployment help: the one activation verb and its arguments."""
COMPLETIONS = """usage: nucleus utils install-zsh-completions <bat> <bun> <fd> <gh> <opencode> <ruff> <rustup> <typst> <uv> <dir>

Generate and deploy the zsh completion files for the current user.

Arguments:
  <bat> <bun> <fd> <gh> <opencode> <ruff> <rustup> <typst> <uv>
              The tool binaries, in this order. Each one's completion file is
              written under ~/.local/share/zsh/completions/_<tool> unless the
              file is newer than the binary. A subcommand that fails is skipped
              with a warning; a missing binary fails the step.

  <dir>       The directory holding the committed _nucleus* files, which are
              copied beside the generated ones. Check step 10 already proves
              them current, so this step never regenerates them.

  -h|--help  Show usage.
"""

"""App config and data-directory help: every verb and its arguments."""
CONFIGS = """usage: nucleus utils configs <verb> [args...]

Activation-side app config merges and data-directory provisioning. Each verb
replaces one script under src/scripts/configs/ and keeps that script's name, so
an activation log line still names the step that ran.

Verbs:
  converge-toolchain-links <link-dir> <targets-json>
              Point every link named in <targets-json> at its store path, and
              remove every symlink in <link-dir> that the document no longer
              names. A missing target, or a real file where a link belongs,
              fails the step.

  ensure-rip-graveyard
              Create <USER root>/state/rip/graveyard, the directory RIP_GRAVEYARD
              names, and report it when it is new. A cron job or sudo process does
              not carry that variable, so its first deletion would otherwise land
              in rip's per-session temporary directory.

  merge-libreoffice <xcu-file> [path|name|value ...]
              Merge each managed entry into LibreOffice's registrymodifications.xcu,
              keeping every entry it owns. The activation names <xcu-file> per
              platform; the Windows apply merges each user's roaming profile through
              the same core merge.

  merge-obsidian <managed-json>
              Merge the managed advanced settings into Obsidian's obsidian.json,
              keeping the vault metadata Obsidian owns.

  merge-picard <defaults-ini>
              Upsert every key=<value> of the managed Picard INI document into
              the user's Picard.ini, under the section it was declared in.

  merge-qtpass <managed-json>
              Write the managed QtPass settings into the macOS defaults domain,
              or into the QSettings INI file on Linux.

  merge-rimsort <managed-json>
              Merge the managed instance keys into RimSort's settings.json, then
              create the workshop folder and its appworkshop ACF file.

  provision-data-directory <home> <manifest-json>
              Create the dir, file, and symlink entries <manifest-json> declares
              below <home>/data. An existing target is left alone, so the step
              never deletes.

  provision-steamcmd <steamcmd-store-path> <managed-json>
              Link SteamCMD where RimSort's steamcmd_install_path expects it. An
              empty path is a no-op, because the Windows host provisions it.

Arguments:
  Managed settings arrive as JSON or INI text, and paths are resolved here, so
  no caller passes a jq, awk, or python3 binary any more.

  -h|--help  Show usage.
"""

"""Dev repository provisioning help: the one activation verb and its arguments."""
DEV_REPOS = """usage: nucleus utils dev-repos provision <home> <git> <ssh-command> <json>

Provision the checkouts below <home>/dev that the document declares.

Verbs:
  provision <home> <git> <ssh-command> <json>
              Link or clone each repository in <json>.repositories below <home>,
              then initialise the direct submodules of each directory in
              <json>.submoduleDirectories. A glob in the last path component is
              expanded. The declared symlink wins over the url, and
              symlinkFromRepoRoot links the live checkout apply recorded.
              <git> is the git executable; <ssh-command> reaches git as
              GIT_SSH_COMMAND, and an empty value leaves it unset.

              Each failure is a reported line, not a stop: one unreachable
              remote must not abort the rest of the activation. The last line
              counts them.

  -h|--help  Show usage.
"""

"""Editor help: the VS Code convergence verb and the sources it links."""
EDITORS = """usage: nucleus utils editors sync-vscode --repo-root <path> --user <name>
       --stable-base <path> --insiders-base <path> --keybindings <file>
       --chat-language-models <file>
       nucleus utils editors sync-cursor --repo-root <path> --user <name>
       nucleus utils editors sync-vscode-extensions --extension-store <path>
       nucleus utils editors sync-cursor-extensions --extension-store <path>
       nucleus utils editors launch-nvim <path>

Converge an editor's managed config from the repository overlay.

Verbs:
  sync-vscode --repo-root <path> --user <name> --stable-base <path>
              --insiders-base <path> --keybindings <file>
              --chat-language-models <file>
              Resolve every overlay source for <user>, link settings, keybindings,
              mcp, tasks, snippets, prompts, profiles, and the Copilot memories
              alias, and merge-copy chatLanguageModels.json so entries VS Code
              added survive while repo entries refresh by name.

  sync-cursor --repo-root <path> --user <name>
              Bridge ~/.cursor onto the shared ~/.agents tree: the skills
              directory, the extension-mapped rules, agents, and commands, and
              every cursor overlay entry except the ones the bridges own. Then
              link the IDE User settings.json at the overlay source; ~/.cursor
              does not receive it because only the IDE reads that file.

  sync-vscode-extensions --extension-store <path>
              Link every directory below <path>/share/vscode/extensions into
              ~/.vscode/extensions and ~/.vscode-insiders/extensions, protect
              each link, and prune every entry the store does not declare. Then
              drop .obsolete and extensions.json so the editor rescans.

  sync-cursor-extensions --extension-store <path>
              The same bridge for ~/.cursor/extensions.

  launch-nvim <path>
              Point /etc/nucleus/bin/nvim at <path>, or at the console user's
              profile nvim when the argument is empty. Does nothing when the
              target is not executable.

  -h|--help  Show usage.
"""

"""Wallpaper gallery help: the one activation verb and its arguments."""
WALLPAPER = """usage: nucleus utils wallpaper provision --pictures <dir> --sops-dir <dir> --desktoppr <binary> --items <json> --plain <json> --converge <path>

Provision the managed wallpaper gallery for the current user.

Verbs:
  provision --pictures <dir> --sops-dir <dir> --desktoppr <binary>
            --items <json> --plain <json> --converge <path>
              Copy every decrypted secret named by <json> from <sops-dir> into
              <dir>, link the plain overlay images beside them, and remove the
              entries the overlay no longer names. Each item pairs a secretName
              with the wallpaperName it becomes; each plain entry pairs a
              fileName with the overlay sourcePath it links to.

              macOS then points desktoppr folder mode at <dir> and converges the
              lock-screen store through <converge>; GNOME (when gsettings is on
              PATH) writes wallpaper-gallery.xml and points both picture keys at
              it. <desktoppr> is empty off macOS. The gallery is locked between
              runs, so anything that writes there outside activation is undone.

  -h|--help  Show usage.
"""

"""Per-user overlay help: the three resolving verbs and their arguments."""
USER_CONFIG = """usage: nucleus utils user-config <verb> [args...]

Resolve a per-user overlay source under <repo-root>/src/users.

Verbs:
  entry <repo-root> <user> <config> <entry>
              Print the per-user, else default, first-level entry path.

  file <repo-root> <user> <config> <relative>
              Print the file the relative path names. Only the first segment is
              overlay-merged; the rest resolves inside the selected entry.

  list <repo-root> <user> <config>
              Print every first-level entry name, per-user and default merged.

  -h|--help  Show usage.
"""

"""Secret help: the materialization verb, the verifier, and their arguments."""
SECRETS = """usage: nucleus utils secrets materialize --repo-root <path> --username <name>
       --gpg <binary> --git <binary> --ssh-keygen <binary> --ssh-add <binary>
       --sops <binary> --host-key-path <path> --machine-age-key-path <path>
       nucleus utils secrets verify --gpg <binary> --ssh-to-age <binary>
       --ssh-keygen <binary> --gnupg-home <path> --sops-files <json>
       --git-identity <path> --ssh-private-key <path> --ssh-public-key <path>
       --managed-gpg-keys <path> --managed-ssh-key-paths <path>
       --managed-ssh-keys <path>
       nucleus utils secrets derive-host-age-key --ssh-to-age <binary>
       --owner <spec> --destination <path>
       nucleus utils secrets wait-for-sops <path>...
       nucleus utils secrets configure-gpg-agent --pinentry <binary>

Materialize the current user's decrypted SOPS secret payloads, verify that this
host can decrypt every registered SOPS file, and run the activation steps that
own the machine age identity, the sops-nix wait, and the GnuPG agent.

Verbs:
  materialize --repo-root <path> --username <name> --gpg <binary>
              --git <binary> --ssh-keygen <binary> --ssh-add <binary>
              --sops <binary> --host-key-path <path>
              --machine-age-key-path <path>
              Decrypt <repo-root>/src/secrets/users/<name>.yml through the shared
              identity chain, then route GPG material into the keyring, ssh_* keys
              below ~/.ssh, the Git identity into its include file, and the rclone
              passphrase below the USER root. Unmanaged prefixes are skipped.

  verify --gpg <binary> --ssh-to-age <binary> --ssh-keygen <binary>
              --gnupg-home <path> --sops-files <json> --git-identity <path>
              --ssh-private-key <path> --ssh-public-key <path>
              --managed-gpg-keys <path> --managed-ssh-key-paths <path>
              --managed-ssh-keys <path>
              Check that the managed artefacts exist, that every managed SSH
              private key parses, that every managed GPG key is in the keyring,
              and that every SOPS file names this host's GPG and SSH age
              recipients. A missing machine age key warns instead of failing.

  derive-host-age-key --ssh-to-age <binary> --owner <spec>
              --destination <path>
              Derive the machine age identity from
              /etc/ssh/ssh_host_ed25519_key and write it to <path>.
              user:<name> lands at 0600; group:<name> at 0640 owned by root and
              that group. A missing host key warns and writes nothing.

  wait-for-sops <path>...
              Wait until sops-nix has materialized every path. The deadline is
              NUCLEUS_SOPS_WAIT_SECONDS, default 30; a path still missing at the
              deadline is an error.

  configure-gpg-agent --pinentry <binary>
              Point the console user's GnuPG agent at <binary> and allow
              loopback pinentry. A headless or root-owned console is skipped.

  -h|--help  Show usage.
"""

"""Fetched skill help: the manifest verb and the arguments the activation passes."""
SKILLS = """usage: nucleus utils skills clawhub <repo-root> <user> | committed <repo-root> <user> [extra-skills-source]

Converge the committed and the fetched skills under ~/.agents/skills.

Verbs:
  committed <repo-root> <user> [extra-skills-source]
              Link every committed skill directory of the user's agents overlay,
              then the skills of <extra-skills-source> when one is named. A real
              directory in the way is refused, because it may be a fetched
              ClawHub download rather than a link this step owns.
  clawhub <repo-root> <user>
              Install every slug <repo-root>'s overlay manifest lists, then remove
              the fetched directories the manifest dropped. A directory counts as
              fetched only when it carries the .clawhub/origin.json marker, and a
              slug a committed-skill symlink occupies is skipped with a warning.

  -h|--help  Show usage.
"""

"""The POSIX-script verbs: the facts a script asks this command for."""
SHELL = """usage: nucleus utils shell <verb> [args...]

Facts and filters a POSIX shell script takes from this command instead of
carrying a second copy. F1 lines are written under the label the calling script
exported as NUCLEUS_OUTPUT_LABEL, or under this command's own name when a person
runs it by hand.

Verbs:
  command-label <script-path>
              Print the F1 label a script path implies: its basename without the
              .sh suffix and without the nucleus- command prefix.

  filter-nix-dev-env
              Read nix print-dev-env output from stdin and write it out without
              the DEVELOPER_DIR, SDKROOT, or NIX_APPLE_SDK_VERSION lines.

  print-usage <name> [<options>] [<detail>]
              Print "usage: <name> <options>" and, when <detail> is given, that
              one line indented by two spaces.

  repo-root [<script-dir>]
              Print the live checkout: NUCLEUS_REPO_ROOT, then the system
              repo-root file, then up to three parents of <script-dir>, then the
              git working tree. A Nix store path is reported and skipped rather
              than returned, because a snapshot cannot be edited. <script-dir> is
              omitted by an activation body that has no script of its own.

  require-command <name>...
              Fail with status 1, naming the first <name> that PATH cannot
              resolve. Presence only: a module inside a present interpreter is
              the caller's own probe.

  run-nix <command> [args...]
              Run one command and print its output as it arrives. When it fails
              with the keep-derivations GC signature, retry it once with
              eval-cache = false and report the first status if the retry fails.

  user-root   Print the USER data root, honouring NUCLEUS_USER_ROOT.

  zsh-agent-session <env-var-names> <devin-path>
              Exit 0 when any space-separated name in <env-var-names> is set to
              a non-empty value or <devin-path> exists, else exit 1.

  zsh-hook <event> <pwd>
              Run the zsh hook for <event> (startup, chpwd, or precmd) in <pwd>.
              The prek hook installs repository hooks once per shell session, and
              the iCloud hook marks matching directories in managed roots.

  zsh-mkdir <cwd> [args...]
              Run /bin/mkdir with [args...], then mark matching iCloud
              exclusions for the directories created below <cwd>.

  zsh-run-command <name> <default-dev-tools> [args...]
              Run wrapper <name> with [args...], applying the Python/pip scope,
              dev-tool fallbacks, srt pi wrapping, blocked-command messages, and
              <default-dev-tools> as the fallback toolchain root.

  zsh-scrub-env
              Read the inherited environment and write NUL-delimited unset and
              export actions for nix store paths that no longer exist, with the
              report on stderr.

  -h|--help  Show usage.
"""
