---
description: "Use when writing nucleus activity logs, choosing plain or structured log identities, or defining terminal visibility and live output."
name: "Activity Logs"
applyTo: "src/nucleus_logs/**, src/nucleus_utils/**, src/nucleus_macos/**, src/nucleus_apply/**"
---

# Activity logs

Every integration that records narrative activity writes a plain-text log. A structured JSONL event log is added only when its records have a stable target identity and a finite outcome vocabulary (`stable target + outcome`); the structured file carries only those structured-worthy records, never the whole plain log. The harness bridge is structured-only and has no plain log.

## Identities and prefixes

Logs are flat files in the USER log root. Each plain log pairs with its optional structured event log:

| Plain log | Structured log | Label |
| --- | --- | --- |
| `shell-iCloud.log` | `shell-iCloud.events.log` | `iCloud:` |
| `shell-completions.log` | `shell-completions.events.log` | `completions:` |
| `shell-git-hook-installation.log` | `shell-git-hook-installation.events.log` | `git hook installation:` |
| `shell-shell.log` | none | `shell integration:` |
| none | `harness.events.log` | none |

Labels are semantic: there is no umbrella `shell integration:` label for iCloud, completions, or a git hook. `prek` remains the tool name in executable names, `prek.toml`, `prek install`, and its srt allowlist; only the log and diagnostic identity is `git-hook-installation`. A terminal line claims the `nucleus:` owner token ahead of its label because it prints outside a nucleus command context, while a line inside a nucleus command context keeps that command's label; the plain log line never claims the token.

## Plain lines

A plain log line is `<UTC timestamp> <label>: [warning: |error: ]<message>`. The timestamp is RFC3339 UTC seconds (`YYYY-MM-DDTHH:MM:SSZ`), the label is the integration display name from the identity table, and a notice carries no level word:

```text
2026-12-29T00:16:25Z iCloud: marked /path
2026-12-29T00:16:25Z completions: warning: generator failed for _uv
2026-12-29T00:16:25Z shell integration: error: system-wide Python is banned.
```

Terminal lines omit the timestamp and claim the `nucleus:` owner token, reading `nucleus: <label>: [warning: |error: ]<message>`. Python emitters build and bold their terminal lines through `nucleus.core.output.format_integration_line`, so the owner token cannot be forgotten and the whole `nucleus: <label>` span is the bold label; the PowerShell profile and `.zshenv` literals carry `nucleus:` literally and keep their existing styling with no bold span, and the plain activity log line stays the exception with no owner token, keeping `<timestamp> <label>: [warning: |error: ]<message>` as `decode_plain` requires it. Notices go to stdout; warnings and errors go to stderr. Newlines in a message normalize to one space, and each append writes one complete line with one trailing newline.

## JSONL event records

An event record is one canonical JSON object per line: compact, sorted keys, one trailing newline. Writers omit absent or null fields; a present field must satisfy its schema. Schemas use draft 2020-12, `additionalProperties: false`, and the URN `urn:nucleus:schemas:event:<dot.namespace>:v<version>`; version 1 uses the `v1` tail. Schema files live at `src/nucleus_logs/schemas/<dot.namespace>.v1.schema.json`:

- `shell.icloud.v1.schema.json`
- `shell.completions.v1.schema.json`
- `shell.git-hook-installation.v1.schema.json`
- `harness.v1.schema.json`

One schema covers one independent unit, and `harness.v1` is one merged schema with discriminated variants. Records use `timestamp`, never `ts`, and carry `$schema` set to their URN. Every record has a nonempty `timestamp`; harness records require RFC3339 UTC and also carry `id`.

### Discriminated variants

`kind` is the discriminator and matches `nucleus logs --kind`. The shared outcome vocabulary is `changed`, `unchanged`, `skipped`, `warning`, and `error`; each variant allows the subset its schema defines. Terminal severity is `notice` unless the record outcome is `warning` or `error`.

- `shell.icloud.v1`: `kind: target` carries `path` and outcome `changed|unchanged|error`, with optional `message`; `kind: scan` carries `phase: start|end`, `roots`, and for `end` the counts `scanned`, `changed`, `unchanged`, `errors`.
- `shell.completions.v1`: `kind: generation` carries `target`, outcome `changed|unchanged|warning|error`, and optional `tool` and `message`; `kind: deployment` carries `target`, the same outcome, and optional `message`, with no `tool`.
- `shell.git-hook-installation.v1`: `kind: attempt` carries `repo`, outcome `installed|error`, and optional `message`; `kind: skip` carries `repo` and reason `no-config|missing-prek|missing-git|already-checked|in-progress`, with no outcome or message.
- `harness.v1`: `kind` is `filter`, `approval`, `notify`, or `label`. Filter and approval carry `harness`, `decision`, and `source`; notify carries `harness` and `decision` and omits summary text; label carries `verdict` and `source`, with optional `note`. `latency_ms`, when present, is a nonnegative integer.

Writer records must validate against their schema, and fixture or live records must validate and decode. Step 16 (log event schema validation) materializes each line of `tests/fixtures/log-schemas/<namespace>.v1.jsonl` as its own temp `.json` document, runs one `check-jsonschema --schemafile` per schema, and runs `--check-metaschema` for every schema.

### Schema resolution and malformed lines

A missing `$schema` resolves from the log identity plus record shape: `harness.events` maps to `harness.v1`, `shell-iCloud.events` to `shell.icloud.v1`, `shell-completions.events` to `shell.completions.v1`, and `shell-git-hook-installation.events` to `shell.git-hook-installation.v1`. No matching schema is malformed. A present `$schema` must name a known schema URN and match the log identity, and the record must decode under it. Malformed events and malformed plain lines (bad timestamp, missing `<label>: ` prefix, wrong integration) report `<path>:<line>: <reason>` and exit nonzero; no parser branch skips a malformed line. `show`, `tail`, and `stats` validate every line of the activity logs they read and collect every malformed diagnostic before failing; `stats` also counts live non-activity logs under the root, such as apply run logs, without decoding them and reports an empty `last_ts` for them.

## Visibility

Terminal success lines appear only for a real visible change. No-op, already-set, and no-match records stay silent on the terminal but still go to the full plain log; silent structured records such as `unchanged` and `skipped` are appended to the structured file but not printed. Warnings and errors are always shown with their owned integration label.

Recursive scans record only scan start and end counts in their structured log; per-target structured records belong to concrete target operations, while plain logs still record each concrete target outcome. Activation prints an iCloud summary line only when the changed count is positive. Completion deployment prints no unconditional `done` line.

## Live output

"Live output" means immediately shown, unbuffered child output. It never means printing every child command line or internal detail. `nucleus.core.stream.run` with `Display.LIVE` forwards actual child output lines under the caller's label and flushes immediately; it never announces argv, stdin, a `running ...` command line, or a `stdin ...` line. `Display.HIDDEN` stays silent and requires a `HiddenReason` (`SECRET`, `PROTOCOL`, or `BACKGROUND`). Check and test steps stream child output live under per-step labels, and `--verbose` phases select child output, never announcements. A `Stdio.INHERIT` child owns its streams, so its output cannot carry prefixes.

## Completion deployment

Completion deployment atomically replaces existing targets, including read-only targets, through the writable parent directory: write a temp file in the same directory, flush and fsync it, set the target mode (the existing mode only when it has owner read and write bits, otherwise `0o644`), then `os.replace`. On Windows a read-only destination's read-only bit is cleared, the replace is retried once, and the intended mode is set. Generated and committed completion files use the same writer. Identical bytes are `unchanged`; differing bytes are `changed`.

If the directory is unwritable, the step hard-fails with one actionable diagnostic naming the target path, parent path, parent mode in octal, and owner uid/gid plus names where available. A failed generator keeps any existing target intact with warning outcome and no unlink; a missing binary is an error. Temp files are removed on failure and never left behind.

## `nucleus logs`

`nucleus logs` owns reading, rotation, and expiry for every nucleus log under the managed root; only registered activity log identities are decoded as activity lines or events. `append` canonicalizes and validates one event from stdin, `label` appends a `kind: label` harness event, and `--list-logs` prints live names without the `.log` suffix, including `.events` identities. Rotation copy-truncates each `*.log`, including `.events.log` files, under a managed root, compresses with gzip when enabled (`--max-files 0` truncates without archiving), and expires archives after 7d by default (`NUCLEUS_LOG_EXPIRY`) with thresholds from `services.schema.json` `$logging`.

`show` prints plain lines verbatim or parsed objects for plain logs under `--json`; event logs print complete records including `$schema` under `--json` and tab-separated render columns otherwise. `tail` and `stats` work on both shapes. `--kind` is a free-text event filter, `--harness` filters by the harness field on event logs, and both are usage errors on plain logs.
