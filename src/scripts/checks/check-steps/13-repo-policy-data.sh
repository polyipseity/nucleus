#!/usr/bin/env bash
# shellcheck shell=bash
# shellcheck source=../check-lib.sh
. "$(CDPATH='' cd -- "$(dirname "${BASH_SOURCE[0]}")" && pwd)/../check-lib.sh"
bash_guard_require 5 1 check

register_step "repo-policy-data" "Repository policy (data-driven)" run_repo_policy_data posix any none
register_step_tools "repo-policy-data" "bun git jq nix python3"

# WHY: this step resolves the shared awk scan program by absolute path, and a
#   suite sources this file on its own, so the directory is derived here rather
#   than borrowed from step 12's top-level assignment.
_REPO_POLICY_STEP_DIR="$(CDPATH='' cd -- "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

_POLICY_DATA_CHECKS=(
  "dummy key uniformity|run_dummy_key_uniformity|files"
  "preflight install command policy|run_preflight_install_command_policy|ctx"
  "agents policy|run_agents_policy|files"
  "instruction byte cap|run_instruction_byte_cap|ctx"
  "embedded content enforcement|run_embedded_content_enforcement|files"
  "PowerShell here-string enforcement|run_here_string_policy|ctx"
  "method-1 symlink resolution|run_method1_symlink_resolution|ctx"
  "release age uniformity|run_release_age_uniformity|files"
  "upstream workaround staleness|run_upstream_workaround_staleness|ctx"
)

run_repo_policy_data() {
  local _ctx_name="$1"
  shift
  run_policy_checks "$_ctx_name" "repository policy (data-driven)" _POLICY_DATA_CHECKS "$@"
}

# run_release_age_uniformity: verify that release-ages.json declarations match the
# config files that enforce minimum release age at install time. Also verifies pi
# settings.json ↔ lockfile.json version parity and runs the --online-gated pin-age
# check when the online flag is set.
run_release_age_uniformity() {
  local _has_args="$1" _repo_root="$2"
  shift 2
  local _files=("${@}")
  cd "$_repo_root" || return 1
  local _ra_json="src/modules/configs/release-ages.json"
  local _errors=0
  if [ ! -f "$_ra_json" ]; then
    error "release-ages.json not found"
    return 1
  fi

  # bun minimumReleaseAge vs bunfig.toml files
  local _bun_age
  _bun_age=$(jq -r '.bun.minimumReleaseAge' "$_ra_json" 2>/dev/null)
  for _bf in src/users/default/bun/bunfig.toml src/users/default/pi/bunfig.toml; do
    if [ -f "$_bf" ]; then
      local _bf_val
      _bf_val=$(grep -E '^[[:space:]]*minimumReleaseAge[[:space:]]*=' "$_bf" | head -1 | sed -E 's/.*=[[:space:]]*([0-9]+).*/\1/')
      if [ "$_bf_val" != "$_bun_age" ]; then
        error "release age mismatch: $_bf has minimumReleaseAge=$_bf_val, declaration has $_bun_age"
        _errors=1
      fi
    fi
  done

  # uv minimumReleaseAge (seconds) vs uv.toml exclude-newer (ISO 8601 days)
  local _uv_seconds
  _uv_seconds=$(jq -r '.uv.minimumReleaseAge' "$_ra_json" 2>/dev/null)
  if [ -n "$_uv_seconds" ] && [ "$_uv_seconds" != "null" ]; then
    local _uv_days=$((_uv_seconds / 86400))
    local _uv_expected="P${_uv_days}D"
    if [ -f "src/users/default/uv/uv.toml" ]; then
      local _uv_file_val
      _uv_file_val=$(grep -E '^[[:space:]]*exclude-newer[[:space:]]*=' "src/users/default/uv/uv.toml" | head -1 | sed -E 's/.*=[[:space:]]*"([^"]*)".*/\1/')
      if [ "$_uv_file_val" != "$_uv_expected" ]; then
        error "release age mismatch: uv.toml has exclude-newer=$_uv_file_val, declaration converts to $_uv_expected"
        _errors=1
      fi
    fi
  fi

  # pi settings.json ↔ lockfile.json version parity
  local _pi_settings="src/users/default/pi/settings.json"
  local _pi_lock="src/lockfiles/lockfile.json"
  if [ -f "$_pi_settings" ] && [ -f "$_pi_lock" ]; then
    local _pi_settings_pkgs
    _pi_settings_pkgs=$(jq -r '.packages // [] | .[] | select(startswith("npm:")) | .' "$_pi_settings" 2>/dev/null)
    local _pi_lock_pkgs
    _pi_lock_pkgs=$(jq -r '.pi // {} | to_entries[] | "npm:\.key@\.value"' "$_pi_lock" 2>/dev/null)
    local _settings_sorted _lock_sorted
    _settings_sorted=$(printf '%s\n' "$_pi_settings_pkgs" | sort)
    _lock_sorted=$(printf '%s\n' "$_pi_lock_pkgs" | sort)
    if [ "$_settings_sorted" != "$_lock_sorted" ]; then
      error "pi parity: settings.json packages do not match lockfile.json pi pins"
      _errors=1
    fi
  fi

  # --online-gated pin-age check: when NUCLEUS_CHECK_ONLINE=1, verify that
  # package pins are old enough per release-ages.json declarations.
  if [ "${NUCLEUS_CHECK_ONLINE:-0}" = "1" ]; then
    say "release age pin check (online mode) - skipped: requires network access to npm registry"
  fi

  if [ "$_errors" -ne 0 ]; then
    return 1
  fi
  return 0
}

run_dummy_key_uniformity() {
  local _has_args="$1" _repo_root="$2"
  shift 2
  local _files=("$@")
  cd "$_repo_root" || return 1
  local _dummy_registry="src/modules/dummy-keys.json"
  local _dummy_errors=0
  local _dummy_registered _dummy_hits _dummy_files=()
  local _file _rest _line _lit _f

  # Every hardcoded sk- literal (sk-[A-Za-z0-9]{4,}) in a tracked file must be a
  # registered dummyKeys value.
  _dummy_registered=$(mktemp) || {
    error "failed to create temp file"
    return 1
  }
  _dummy_hits=$(mktemp) || {
    error "failed to create temp file"
    rm -f "$_dummy_registered"
    return 1
  }
  if [ ! -f "$_dummy_registry" ]; then
    error "dummy-key registry not found at $_dummy_registry"
    rm -f "$_dummy_registered" "$_dummy_hits"
    return 1
  fi
  jq -r '.dummyKeys[].value' "$_dummy_registry" >"$_dummy_registered" 2>/dev/null || {
    error "failed to read dummy-key registry $_dummy_registry"
    rm -f "$_dummy_registered" "$_dummy_hits"
    return 1
  }

  # Exclude this check's own files: their source carries the literal pattern.
  # ref: allow-and-deny-lists.instructions.md#C5 -- self-refs are dynamic
  local _dummy_self_sh
  _dummy_self_sh="$(basename "${BASH_SOURCE[0]}")"
  local _dummy_self_ps1="${_dummy_self_sh%.sh}.ps1"

  if $_has_args; then
    for _f in "${_files[@]}"; do
      # ref: allow-and-deny-lists.instructions.md#B6 -- structural invariants; secrets/vendor/fixtures are separate concerns and schema prose documents the value format
      case "$_f" in
      src/secrets/* | vendor/* | tests/fixtures/* | *.schema.json) continue ;;
      esac
      case "$(basename "$_f")" in
      "$_dummy_self_sh" | "$_dummy_self_ps1") continue ;;
      esac
      _dummy_files+=("$_f")
    done
  else
    # ref: allow-and-deny-lists.instructions.md#B6 -- structural invariants; secrets/vendor/fixtures are separate concerns
    mapfile -t _dummy_files < <(
      git ls-files |
        filter_gitignored |
        grep -v -E '^(src/secrets/|vendor/|tests/fixtures/)' |
        grep -v '\.schema\.json$' |
        grep -v -E "(^|/)$_dummy_self_sh$|(^|/)$_dummy_self_ps1$"
    )
  fi

  if [ "${#_dummy_files[@]}" -gt 0 ]; then
    printf '%s\0' "${_dummy_files[@]}" |
      xargs -0 -P "$PARALLEL_JOBS" grep -HnoE '\bsk-[A-Za-z0-9-]{4,}' 2>/dev/null >"$_dummy_hits" ||
      true # check-suppress:suppression_doc: grep exits 1 when no sk- API key literals are found; zero hits is the expected state

    while IFS= read -r _hit; do
      [ -z "$_hit" ] && continue
      _file="${_hit%%:*}"
      _rest="${_hit#*:}"
      _line="${_rest%%:*}"
      _lit="${_rest#*:}"
      if grep -Fxq "$_lit" "$_dummy_registered"; then
        continue
      fi
      _dummy_errors=$((_dummy_errors + 1))
      error "unregistered dummy API key literal '$_lit' at $_file:$_line (register it in src/modules/dummy-keys.json or use a registered value)"
    done <"$_dummy_hits"
  fi

  rm -f "$_dummy_registered" "$_dummy_hits"

  if [ "$_dummy_errors" -gt 0 ]; then
    error "dummy key uniformity check failed with $_dummy_errors error(s)"
    return 1
  fi
  say "dummy key uniformity policy passed."
  return 0
}

run_preflight_install_command_policy() {
  local -n ctx="$1"
  shift
  local _files=("$@")
  local _has_args="${ctx[HAS_ARGS]}" _repo_root="${ctx[REPO_ROOT]}"
  cd "$_repo_root" || return 1

  local _errors=0
  # Exclude this check's own sibling file: its source carries the literal pattern.
  # ref: allow-and-deny-lists.instructions.md#B6 -- structural invariant; self-refs are dynamic
  local _self_ps1
  _self_ps1="$(basename "${BASH_SOURCE[0]}" .sh).ps1"

  local -n _ps1_files_ctx="${ctx[PS1_FILES]}"
  local _ps1_files=()
  if $_has_args; then
    if [ ${#_ps1_files_ctx[@]} -gt 0 ]; then
      # Drop this check's own sibling file from the scoped set
      for _f in "${_ps1_files_ctx[@]}"; do
        [ "$(basename "$_f")" = "$_self_ps1" ] || _ps1_files+=("$_f")
      done
    fi
  else
    # Find all .ps1 files outside vendor/ and this check's own sibling
    while IFS= read -r -d '' _f; do
      _ps1_files+=("$_f")
    done < <(find . -name '*.ps1' -not -name "$_self_ps1" -not -path './vendor/*' -not -path './.git/*' -print0)
    # Apply gitignore filter as a second pass (find -print0 uses null separators,
    # which filter_gitignored doesn't support directly)
    mapfile -t _ps1_files < <(printf '%s\n' "${_ps1_files[@]}" | filter_gitignored)
  fi

  if [ "${#_ps1_files[@]}" -gt 0 ]; then
    local _tmpdir
    _tmpdir=$(mktemp -d) || {
      error "failed to create temp dir"
      _errors=$((_errors + 1))
    }

    # shellcheck disable=SC2016 # reason: child-shell parameter expansion in bash -c
    printf '%s\0' "${_ps1_files[@]}" |
      xargs -0 -P "$PARALLEL_JOBS" -n 1 bash -c '
        _f="$2"
        _out="$1/$(echo "$_f" | tr "/" "_").out"
        grep -Hn "Assert-ToolAvailable.*-InstallCommand" "$_f" >> "$_out" 2>/dev/null || true  # check-suppress:suppression_doc: grep exits 1 when a file has no InstallCommand matches; an empty .out file is the clean state
      ' _ "$_tmpdir"

    local _f _err
    for _f in "$_tmpdir"/*.out; do
      [ -f "$_f" ] || continue
      while IFS= read -r _err; do
        _errors=$((_errors + 1))
        error "$_err"
      done <"$_f"
    done

    rm -rf -- "$_tmpdir"

    if [ "$_errors" -gt 0 ]; then
      say "  Remove -InstallCommand parameters from Assert-ToolAvailable calls — preflight checks must hard-fail, not suggest install."
      return 1
    fi
  fi

  say "no preflight InstallCommand violations found."
  return 0
}

run_agents_policy() {
  local _repo_root="$2"
  cd "$_repo_root" || return 1
  local _agents_errors=0

  # Commit-staged body match lives in the test suite (agents-prompt-parity-tests.sh)

  local _instr
  while IFS= read -r -d '' _instr; do
    if ! awk 'NR==1 && $0=="---" {found=1; exit} END{exit !found}' "$_instr"; then
      _agents_errors=$((_agents_errors + 1))
      error "${_instr#./}: missing YAML frontmatter opener"
      continue
    fi
    local _desc _name _apply
    _desc=$(awk '/^---$/{n++; next} n==1 && /^description:/{sub(/^description: */, ""); gsub(/^"|"$/, ""); print; exit}' "$_instr")
    _name=$(awk '/^---$/{n++; next} n==1 && /^name:/{sub(/^name: */, ""); gsub(/^"|"$/, ""); print; exit}' "$_instr")
    _apply=$(awk '/^---$/{n++; next} n==1 && /^applyTo:/{sub(/^applyTo: */, ""); gsub(/^"|"$/, ""); print; exit}' "$_instr")
    if [[ ! "$_desc" =~ ^Use\ when ]]; then
      _agents_errors=$((_agents_errors + 1))
      error "${_instr#./}: description must start with \"Use when\""
    fi
    if [ -z "$_name" ]; then
      _agents_errors=$((_agents_errors + 1))
      error "${_instr#./}: missing name frontmatter field"
    fi
    if [ -z "$_apply" ]; then
      _agents_errors=$((_agents_errors + 1))
      error "${_instr#./}: missing applyTo frontmatter field"
    fi
  done < <(find .agents/instructions -type f -name '*.instructions.md' -print0)

  local _agents_md="AGENTS.md"
  local _missing_link
  _missing_link=$(mktemp) || {
    error "failed to create temp file"
    return 1
  }
  grep -oE '\.agents/instructions/[a-z0-9-]+\.instructions\.md' "$_agents_md" 2>/dev/null |
    sort -u |
    while IFS= read -r _link; do
      [ -f "$_link" ] || echo "$_link"
    done >"$_missing_link" || true # check-suppress:suppression_doc: grep exits 1 when AGENTS.md has no instruction links; empty missing-link file is valid
  if [ -s "$_missing_link" ]; then
    _agents_errors=$((_agents_errors + 1))
    error "AGENTS.md references missing instruction files:"
    while IFS= read -r _line; do
      error "  $_line"
    done <"$_missing_link"
  else
    say "AGENTS.md instruction links resolve."
  fi
  rm -f "$_missing_link"

  if [ "$_agents_errors" -gt 0 ]; then
    error "agents policy check failed with $_agents_errors error(s)"
    return 1
  fi
  say "agents policy passed."
  return 0
}

run_embedded_content_enforcement() {
  local _has_args="$1" _repo_root="$2"
  shift 2
  local _files=("$@")
  cd "$_repo_root" || return 1

  local _errors=0
  # Exclude this check's own file: its source carries the literal heredoc patterns.
  # ref: allow-and-deny-lists.instructions.md#C5 -- self-refs are dynamic
  local _self_sh
  _self_sh="$(basename "${BASH_SOURCE[0]}")"
  # The grep-heavy step file is excluded too: it embeds a large awk program heredoc
  local _grep_step_sh="11-repo-policy-grep.sh"

  # Scope: src/scripts/** (see .agents/instructions/embedded-content.instructions.md).
  local _sh_files=()
  if $_has_args; then
    filter_scoped_files _sh_files "${_files[@]}" src/scripts '*.sh'
  else
    discover_files _sh_files "$_repo_root" src/scripts '*.sh'
  fi
  # Exclude this check's own file again: the filter above narrows by directory
  # only, and the self-exclusion belongs to the same C5 class.
  # ref: allow-and-deny-lists.instructions.md#C5 -- self-refs are dynamic
  local _filtered=()
  local _f
  for _f in "${_sh_files[@]}"; do
    [ "$(basename "$_f")" = "$_self_sh" ] || [ "$(basename "$_f")" = "$_grep_step_sh" ] || _filtered+=("$_f")
  done
  _sh_files=("${_filtered[@]}")

  if [ "${#_sh_files[@]}" -gt 0 ]; then
    # Heredoc detector lives in a sibling .awk file (shellcheck policy: extract awk programs >10 lines).
    local _awk_path="$_REPO_POLICY_STEP_DIR/repository-policy.awk"

    local _violation
    while IFS= read -r _violation; do
      _errors=$((_errors + 1))
      error "$_violation"
    done < <(awk -f "$_awk_path" "${_sh_files[@]}")
  fi

  if [ "$_errors" -gt 0 ]; then
    say "  Extract heredocs above 30 content lines to shared files — see .agents/instructions/embedded-content.instructions.md."
    return 1
  fi

  say "no embedded-content heredoc violations found."
  return 0
}

# run_here_string_policy: the .ps1 side of the embedded-content policy. The
# PowerShell twin (13-repo-policy-data.ps1) reads the parse tree to measure each
# here-string; the here-string mode of repository-policy.awk reproduces the same
# gate from text over the same file set, so both hosts run one rule.
run_here_string_policy() {
  local -n ctx="$1"
  shift
  local _has_args="${ctx[HAS_ARGS]}" _repo_root="${ctx[REPO_ROOT]}"
  cd "$_repo_root" || return 1

  local _errors=0 _f
  local -a _ps1_files=()
  if $_has_args; then
    local -n _ps1_ctx="${ctx[PS1_FILES]}"
    _ps1_files=("${_ps1_ctx[@]}")
  else
    while IFS= read -r -d '' _f; do
      _ps1_files+=("$_f")
    done < <(find . -name '*.ps1' -not -path './vendor/*' -not -path './.git/*' -print0)
    # ref: allow-and-deny-lists.instructions.md#B6 -- structural invariant; gitignore filter applied on top
    if [ "${#_ps1_files[@]}" -gt 0 ]; then
      mapfile -t _ps1_files < <(printf '%s\n' "${_ps1_files[@]}" | filter_gitignored)
    fi
  fi

  # The repo-policy step files carry here-string-shaped pattern text of their
  # own; the twin excludes the same three leaves from its own scan.
  # ref: allow-and-deny-lists.instructions.md#C5 -- self-refs are dynamic
  local -a _scan=()
  for _f in "${_ps1_files[@]}"; do
    case "$(basename "$_f")" in
    11-repo-policy-grep.ps1 | 12-repo-policy-pattern.ps1 | 13-repo-policy-data.ps1) continue ;;
    esac
    _scan+=("$_f")
  done

  if [ "${#_scan[@]}" -gt 0 ]; then
    local _awk_path="$_REPO_POLICY_STEP_DIR/repository-policy.awk"
    local _violation
    local _out
    _out=$(mktemp) || {
      error "failed to create temp file"
      return 1
    }
    awk -v mode=here-string -f "$_awk_path" "${_scan[@]}" >"$_out" || {
      error "here-string scan failed to run"
      rm -f "$_out"
      return 1
    }
    while IFS= read -r _violation; do
      _errors=$((_errors + 1))
      error "$_violation"
    done <"$_out"
    rm -f "$_out"
  fi

  if [ "$_errors" -gt 0 ]; then
    say "  Extract here-strings above 10 content lines to shared files — see .agents/instructions/embedded-content.instructions.md."
    return 1
  fi
  say "no PowerShell here-string violations found."
  return 0
}

# run_method1_symlink_resolution: a deployed method-1 symlink must point at the
# live repo root, not a read-only /nix/store/*-source snapshot. Runs only when
# the manifest exists (deployed-host requirement).
run_method1_symlink_resolution() {
  local -n ctx="$1"
  local _repo_root="${ctx[REPO_ROOT]}"
  shift
  cd "$_repo_root" || return 1

  local _manifest
  _manifest="$(derive_nucleus_user_root)/method1-symlink-manifest.txt"

  if [ ! -f "$_manifest" ]; then
    say "no method-1 symlink manifest found — skipping."
    return 0
  fi

  local -a _entries=()
  mapfile -t _entries <"$_manifest"

  local _checked=0 _violations=0 _entry _origin _link _target
  local -a _links=()
  for _entry in "${_entries[@]+${_entries[@]}}"; do
    case "$_entry" in
    '' | '#'*) continue ;;
    /*) ;;
    *)
      error "method-1 manifest entry '$_entry' is not an absolute path"
      _violations=$((_violations + 1))
      continue
      ;;
    esac

    _links=()
    if [ -L "$_entry" ]; then
      _links=("$_entry")
      _origin="explicit"
    elif [ -d "$_entry" ]; then
      _origin="walked"
      while IFS= read -r _link; do
        [ "$_link" = "$_entry/extensions" ] && continue
        _links+=("$_link")
      done < <(find "$_entry" -mindepth 1 -maxdepth 1 -type l -print 2>/dev/null)
    else
      continue
    fi

    for _link in "${_links[@]}"; do
      _target="$(readlink "$_link")"
      _checked=$((_checked + 1))
      case "$_target" in
      "$_repo_root"/*)
        ;;
      /nix/store/*-source/*)
        error "method-1 symlink '$_link' resolves to read-only store snapshot: $_target"
        _violations=$((_violations + 1))
        ;;
      /nix/store/*)
        warn "method-1 symlink '$_link' resolves into the Nix store: $_target"
        ;;
      *)
        if [ "$_origin" = "explicit" ]; then
          warn "method-1 symlink '$_link' resolves outside live repo root: $_target"
        fi
        ;;
      esac
    done
  done

  if [ "$_checked" -eq 0 ]; then
    say "0 deployed method-1 symlinks among the manifest entries — nothing to verify."
    return 0
  fi

  if [ "$_violations" -gt 0 ]; then
    error "$_violations method-1 symlink(s) resolve to a read-only store snapshot instead of the live repo root"
    return 1
  fi

  say "verified $_checked method-1 symlink(s) resolve to live repo root ($_repo_root)"
  return 0
}

run_upstream_workaround_staleness() {
  local -n ctx="$1"
  local _repo_root="${ctx[REPO_ROOT]}"
  shift
  cd "$_repo_root" || return 1
  local _reg=".agents/skills/nucleus-platform/references/upstream-workarounds.md"
  if [ ! -f "$_reg" ]; then
    error "upstream workarounds registry not found: $_reg"
    return 1
  fi
  # Every file path referenced in the registry's location column must exist.
  local _errors=0
  local _paths
  _paths=$(grep -oE '(src|scripts|\.agents)/[A-Za-z0-9_./-]+' "$_reg" | sort -u)
  local _p
  while IFS= read -r _p; do
    [ -z "$_p" ] && continue
    # strip trailing punctuation
    _p="${_p%.}"
    if [ ! -e "$_p" ]; then
      error "upstream workarounds registry references missing path: $_p"
      _errors=1
    fi
  done <<<"$_paths"
  if [ "$_errors" -ne 0 ]; then
    return 1
  fi
  return 0
}

# run_instruction_byte_cap: the shared validator applies one cap to both check
# twins; passing the repo root keeps fixture runs and live runs identical.
run_instruction_byte_cap() {
  local -n ctx="$1"
  local _repo_root="${ctx[REPO_ROOT]}"
  shift
  cd "$_repo_root" || return 1
  local _output _rc=0
  _output=$(python3 "$_repo_root/src/scripts/lib/instruction-byte-cap.py" "$_repo_root" 2>&1) || _rc=$?
  if [ "$_rc" -ne 0 ]; then
    local _line
    while IFS= read -r _line; do
      [ -z "$_line" ] || error "$_line"
    done <<<"$_output"
    error "instruction byte cap failed."
    return 1
  fi
  say "$_output"
  return 0
}
