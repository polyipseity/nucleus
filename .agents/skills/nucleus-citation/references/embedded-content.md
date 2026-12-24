---
description: "Use when embedding or extracting file content in Nix, shell, or PowerShell scripts."
name: "Embedded Content Policy"
applyTo: "src/**/*.nix, src/**/*.ps1, src/**/*.sh, src/nucleus_windows/host/**/*.yml, src/nucleus_utils/**, src/nucleus_vm/**, scripts/**"
---

# Embedded content policy

File content (config templates, profiles, start scripts, wrappers, Caddyfiles, READMEs) lives in dedicated files on every platform and in every script type, never in script string literals. An exception needs `# check-suppress:embedded-content:` at the call site.

| Platform | Content location | Read mechanism | Token |
| --- | --- | --- | --- |
| POSIX, Nix eval | `src/nucleus/**`, `src/nucleus_utils/`, `src/nucleus_*/configs/` | `builtins.readFile` | `__TOKEN__` via `builtins.replaceStrings` |
| Python runtime | `src/nucleus/**`, `src/nucleus_utils/`, `src/nucleus_vm/templates/`, `src/nucleus_vm/Android/payloads/` | `Path.read_text` or `nucleus_vm.files.render` | `__TOKEN__` via `str.replace` or `render` |
| VM templates | `src/nucleus_vm/templates/` | `nucleus_vm.files.render` over the file's text | `__TOKEN__` |
| App configs | `src/nucleus_*/configs/` | `src/nucleus_windows/config_deploy.py`, Nix `home.file` | none |

Windows reads work because `nucleus apply` runs from the live checkout.

## Shared cross-platform content

Same language and purpose means one shared file, never a per-platform copy. Shared files live in `src/nucleus_utils/` (VM templates in `src/nucleus_vm/templates/`); divergence goes in conditionals or per-consumer `__TOKEN__`. A per-platform file is valid only when language or semantics differ, and then the file and every consumer cite the difference.

Registry: `src/nucleus_utils/shell/profile.ps1.in`, `src/nucleus_vm/templates/README.md`.

## Token convention

`__UPPER_SNAKE__` everywhere; `{{TOKEN}}` is prohibited and bare uppercase without markers is not a token. Every token is replaced by every consumer or carries a documented default. The registry lives in file header comments. A `__UPPER_SNAKE__` string in a comment is rewritten too, so comments reference tokens without delimiters (`start-<VM_NAME>.sh`). Mechanical transformations (`~` to home, URL percent-encoding, path separator conversion) are not placeholders.

## Exceptions

Each needs `# check-suppress:embedded-content:` at the call site, naming the id:

1. Data-driven or generated: loops, JSON-derived text (vhost blocks, rclone wrapper, PATH snippets, `$virtiofsArgs`, host-kind heredocs).
2. Trivial static, under 10 lines: `.cmd` wrapper, README placeholder, ssh or ignore template.
3. C# interop: `Add-Type` inline up to 25 lines, then `src/nucleus_windows/platform/scripts/*.cs`. Review quarterly that inline blocks stay within 25 lines and move into a script file when they grow.
4. Split pattern: static body extracted, dynamic wrapper inline.
5. DSC `Script` Get/Test/Set inline, 1-3 lines; grows into `src/nucleus_windows/platform/scripts/`. Review quarterly that inline bodies stay within 1-3 lines.

Structured data (git config, sshd_config, wallpaper registry, JSON or INI merge) is not file content: pass it as parameters.

## Lint

Check step 02 runs PowerShell syntax and naming checks on tracked `.ps1` files, and `nucleus check sh` shellchecks every tracked `.sh`. A `# check-suppress:` marker carries from an embedded string to the extracted file.
