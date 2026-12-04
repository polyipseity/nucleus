#!/usr/bin/env bash
# OS detection, lifecycle ordering, and error boundaries. Heavy logic lives in
# sibling scripts.
set -euo pipefail

# Refuse to run as root: the script escalates with sudo itself when needed.
if [ "$(id -u)" -eq 0 ]; then
  printf '%s\n' "error: this script must not be run as root. Run as a regular user (sudo is used internally when needed)." >&2
  exit 1
fi

SCRIPT_DIR=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
# shellcheck source=lib/bash-guard.sh
. "$SCRIPT_DIR/lib/bash-guard.sh"
bash_guard_require 5 1 apply

# shellcheck source=lib/lib.sh
. "$SCRIPT_DIR/lib/lib.sh"
# shellcheck source=lib/apply-history.sh
. "$SCRIPT_DIR/lib/apply-history.sh"
# shellcheck source=lib/store-lock.sh
. "$SCRIPT_DIR/lib/store-lock.sh"
# shellcheck source=lib/service-targets.sh
. "$SCRIPT_DIR/lib/service-targets.sh"
# shellcheck source=lib/macos-launch-services.sh
. "$SCRIPT_DIR/lib/macos-launch-services.sh"
# shellcheck source=lib/supervisor-systemd.sh
. "$SCRIPT_DIR/lib/supervisor-systemd.sh"

# WHY: min-free=0 prevents Nix auto-GC on a permanently-full disk during apply,
# which would hold the store lock and stall every concurrent nix command. The
# export is the single suppression source; sudo calls forward it explicitly.
# macOS system tools (mktemp/defaults/plutil/cat) resolve from the standard PATH; no absolute-path pin needed here.
NIX_CONFIG="$(merge_nix_config)"
export NIX_CONFIG

usage() {
  cat "$SCRIPT_DIR/apply-usage.txt"
  exit 0
}

_apply_history_print_human_entries() {
  # Prints one or more entries (JSON array string) in human-readable form.
  # Assumes non-empty entries array.
  _ahphe_json="$1"
  _ahphe_count="$(printf '%s' "$_ahphe_json" | jq '.entries | length')"
  _ahphe_i=0
  while [ "$_ahphe_i" -lt "$_ahphe_count" ]; do
    if [ "$_ahphe_i" -gt 0 ]; then
      printf '\n'
    fi
    printf '%s' "$_ahphe_json" | jq -r --argjson i "$_ahphe_i" '
      .entries[$i] | "result: \(.result)\nphase: \(.phase)\nappliedAt: \(.appliedAt)\nhost: \(.host)\nuser: \(.user)\nrepoRoot: \(.repoRoot)\ncommitHash: \(.commitHash)\nbranch: \(.branch)\ndetachedHead: \(.detachedHead)\nappliedCommitTag: \(.appliedCommitTag)\nlastTagOnBranch: \(.lastTagOnBranch)\nhasUnstaged: \(.hasUnstaged)\nhasStaged: \(.hasStaged)\nhasUntracked: \(.hasUntracked)\nisDirty: \(.isDirty)"'
    _ahphe_i=$((_ahphe_i + 1))
  done
}

do_status() {
  _ds_history_n=""
  _ds_json=false

  while [ "$#" -gt 0 ]; do
    case "$1" in
    -h | --help)
      usage
      ;;
    --json)
      _ds_json=true
      ;;
    --history)
      if [ "$#" -lt 2 ]; then
        error "status: --history requires a value"
        return 1
      fi
      _ds_history_n="$2"
      shift
      ;;
    --history=*)
      _ds_history_n="${1#--history=}"
      ;;
    *)
      error "status: unsupported argument '$1'"
      return 1
      ;;
    esac
    shift
  done

  if [ -n "$_ds_history_n" ]; then
    case "$_ds_history_n" in
    *[!0-9]* | '')
      error "status: --history requires a non-negative integer"
      return 1
      ;;
    esac
  fi

  # Default count is 1 (newest) unless --history N is given.
  _ds_count="1"
  _ds_explicit_history=false
  if [ -n "$_ds_history_n" ]; then
    _ds_count="$_ds_history_n"
    _ds_explicit_history=true
  fi

  if [ "$_ds_json" = true ]; then
    if [ "$_ds_explicit_history" = true ]; then
      apply_history_read_entries_json "$_ds_count"
    else
      apply_history_read_entries_json 1
    fi
    return $?
  fi

  # Human output.
  if [ "$_ds_explicit_history" = false ]; then
    apply_history_read_latest_human
    return $?
  fi

  _ds_json_out="$(apply_history_read_entries_json "$_ds_count")" || return 1
  _ds_entry_count="$(printf '%s' "$_ds_json_out" | jq '.entries | length')"
  if [ "$_ds_entry_count" -eq 0 ]; then
    printf 'No apply history yet.\n'
    return 0
  fi
  _apply_history_print_human_entries "$_ds_json_out"
  return 0
}

# Subcommand dispatch: health-check and audit-store run standalone; the default
# apply path falls through to the flag parsing and rebuild flow below.
do_health_check() {
  REPO_ROOT="$(derive_repo_root)"

  min_free_bytes=16000000000 # 16 GB: matches nix.custom.conf min-free
  secret_health=true
  log_health=false
  store_audit=false

  if [ "${NUCLEUS_HEALTH_CHECK_STORE_AUDIT:-}" = "1" ]; then
    store_audit=true
  fi

  while [ "$#" -gt 0 ]; do
    case "$1" in
    -h | --help)
      usage
      ;;
    --min-free-bytes)
      if [ "$#" -lt 2 ]; then
        error "--min-free-bytes requires a value"
        exit 1
      fi
      min_free_bytes="$2"
      if ! [[ "$min_free_bytes" =~ ^[1-9][0-9]*$ ]]; then
        error "--min-free-bytes requires a positive integer value in bytes"
        exit 1
      fi
      shift
      ;;
    --min-free-bytes=*)
      min_free_bytes="${1#--min-free-bytes=}"
      if [ -z "$min_free_bytes" ]; then
        error "--min-free-bytes requires a non-empty value"
        exit 1
      fi
      if ! [[ "$min_free_bytes" =~ ^[1-9][0-9]*$ ]]; then
        error "--min-free-bytes requires a positive integer value in bytes"
        exit 1
      fi
      ;;
    --secret-health)
      secret_health=true
      ;;
    --no-secret-health)
      secret_health=false
      ;;
    --log-health)
      log_health=true
      require_command jq
      ;;
    --store-audit)
      store_audit=true
      ;;
    --no-store-audit)
      store_audit=false
      ;;
    *)
      error "unsupported argument '$1'"
      exit 1
      ;;
    esac
    shift
  done

  check_disk_space() {
    min_kb=$((min_free_bytes / 1024))
    available_kb=$(df -Pk "$REPO_ROOT" | awk 'NR == 2 { print $4 }')

    if [ -z "$available_kb" ] || [ "$available_kb" -lt "$min_kb" ]; then
      error "insufficient disk space at repo filesystem (${available_kb:-0} KiB available, requires ${min_kb} KiB)."
    fi

    return 0
  }

  check_connectivity() {
    if ! curl -fsSI --max-time 10 https://github.com >/dev/null; then
      error "connectivity check failed for https://github.com"
    fi

    if ! curl -fsSI --max-time 10 https://cache.nixos.org >/dev/null; then
      error "connectivity check failed for https://cache.nixos.org"
    fi

    return 0
  }

  check_secret_health() {
    _sch_machine_key="$(nucleus_machine_age_key_path)"
    if [ -f "$_sch_machine_key" ]; then
      SOPS_AGE_KEY_FILE="$_sch_machine_key"
      export SOPS_AGE_KEY_FILE
    fi

    for secret_file in "$REPO_ROOT"/src/secrets/users/*.yml; do
      if [ -f "$secret_file" ] && ! sops -d "$secret_file" >/dev/null; then
        error "unable to decrypt secret file with current identities: $secret_file"
      fi
    done

    return 0
  }

  check_log_health() {
    log_dir="$(nucleus_log_dir)"
    system_log_dir="$(nucleus_system_log_dir)"
    services_json="$REPO_ROOT/src/modules/services.json"
    services_schema_json="$REPO_ROOT/src/modules/services.schema.json"
    _max_size_default=$(jq -r '.definitions.loggingEntry.properties.maxSize.default // 10000000' "$services_schema_json")
    failures=0

    for dir in "$log_dir" "$system_log_dir"; do
      if [ -d "$dir" ]; then
        if [ ! -w "$dir" ]; then
          warn "log dir '$dir' is not writable"
          failures=$((failures + 1))
        fi
      else
        warn "log dir '$dir' does not exist"
        failures=$((failures + 1))
      fi
    done

    while IFS= read -r svc; do
      capture=$(jq -r --arg svc "$svc" '.[$svc].logging.capture // "all"' "$services_json")
      max_size=$(jq -r --arg svc "$svc" --arg def "$_max_size_default" '(.[$svc].logging.maxSize // ($def | tonumber))' "$services_json") # bytes
      # `//` cannot be used here: it also skips `false`, which would make the
      # control-character check warn for a service with sanitization disabled.
      sanitize=$(jq -r --arg svc "$svc" 'if .[$svc].logging.sanitize == null then true else .[$svc].logging.sanitize end' "$services_json")

      if [ "$capture" = "none" ]; then
        continue
      fi

      while IFS= read -r subdir; do
        [ -n "$subdir" ] || continue
        for log_file in "$log_dir/$subdir"/*.log; do
          [ -f "$log_file" ] || continue

          size=$(wc -c <"$log_file")
          threshold=$((max_size * 80 / 100))
          if [ "$size" -gt "$threshold" ]; then
            warn "'$log_file' ($size bytes) exceeds 80% of rotation max ($max_size bytes)"
          fi
          if [ "$size" -gt "$max_size" ]; then
            notice "'$log_file' ($size bytes) exceeds maxSize ($max_size bytes); rotating now"
            rotate_log_file "$log_file" "$max_size" "4" "true"
          fi

          if [ "$sanitize" = "true" ] && head -n 5 "$log_file" | tr -d '[:print:][:space:]' | grep -q .; then
            warn "'$log_file' contains control characters despite sanitize=true"
            failures=$((failures + 1))
          fi
        done
      done <<<"$(jq -r --arg svc "$svc" '.[$svc].logging.dirs.user[]? // empty' "$services_json")"

      while IFS= read -r subdir; do
        [ -n "$subdir" ] || continue
        for log_file in "$system_log_dir/$subdir"/*.log; do
          [ -f "$log_file" ] || continue

          size=$(wc -c <"$log_file")
          threshold=$((max_size * 80 / 100))
          if [ "$size" -gt "$threshold" ]; then
            warn "'$log_file' ($size bytes) exceeds 80% of rotation max ($max_size bytes)"
          fi
          # Trigger immediate rotation when file exceeds maxSize
          if [ "$size" -gt "$max_size" ]; then
            notice "'$log_file' ($size bytes) exceeds maxSize ($max_size bytes); rotating now"
            rotate_log_file "$log_file" "$max_size" "4" "true"
          fi

          if [ "$sanitize" = "true" ] && head -n 5 "$log_file" | tr -d '[:print:][:space:]' | grep -q .; then
            warn "'$log_file' contains control characters despite sanitize=true"
            failures=$((failures + 1))
          fi
        done
      done <<<"$(jq -r --arg svc "$svc" '.[$svc].logging.dirs.system[]? // empty' "$services_json")"
    done <<<"$(jq -r 'to_entries[] | select(.key | startswith("$") | not) | .key' "$services_json" | sort)"

    if [ "$failures" -gt 0 ]; then
      error "log health checks failed ($failures issue(s))"
    fi
    return 0
  }

  check_disk_space
  check_connectivity
  if [ "$secret_health" = true ]; then
    check_secret_health
  fi
  if [ "$log_health" = true ]; then
    check_log_health
  fi
  if [ "$store_audit" = true ] && command -v nix >/dev/null 2>&1; then
    require_command jq
    export REPO_ROOT
    # shellcheck source=lib/audit-store.sh
    . "$SCRIPT_DIR/lib/audit-store.sh"
    audit_store_report
  fi

  nuc_done "$@"
}

do_audit_store() {
  REPO_ROOT="$(derive_repo_root)"
  export REPO_ROOT
  # shellcheck source=lib/audit-store.sh
  . "$SCRIPT_DIR/lib/audit-store.sh"
  audit_store_report
  nuc_done "$@"
}

REPO_ROOT="$(derive_repo_root)"
export NUCLEUS_REPO_ROOT="$REPO_ROOT"

# WHY the live checkout: a store-bundled apply.sh lags behind git pull until the
# next rebuild.
_aar_self="$(CDPATH='' cd -P -- "$(dirname -- "$0")" && pwd)/$(basename -- "$0")"
_aar_live="$REPO_ROOT/src/scripts/apply.sh"
if [ -f "$_aar_live" ]; then
  _aar_live_resolved="$(CDPATH='' cd -P -- "$(dirname -- "$_aar_live")" && pwd)/$(basename -- "$_aar_live")"
  if [ "$_aar_self" != "$_aar_live_resolved" ]; then
    exec "$_aar_live" "$@"
  fi
fi
unset _aar_self _aar_live _aar_live_resolved

action="${1:-apply}"
case "$action" in
health-check)
  shift
  do_health_check "$@"
  exit $?
  ;;
audit-store)
  shift
  do_audit_store "$@"
  exit $?
  ;;
status)
  shift
  do_status "$@"
  exit $?
  ;;
apply)
  :
  ;;
*)
  action="apply"
  ;;
esac

ai_sync=true
replica_sync=false
vm_sync=true
vm_setup=false
store_audit=false
health_check=true
health_check_min_free_bytes=""
target_user=""

if [ "${NUCLEUS_HEALTH_CHECK_STORE_AUDIT:-}" = "1" ]; then
  store_audit=true
fi

while [ "$#" -gt 0 ]; do
  case "$1" in
  --ai-sync) ai_sync=true ;;
  --no-ai-sync) ai_sync=false ;;
  --replica-sync) replica_sync=true ;;
  --no-replica-sync) replica_sync=false ;;
  --vm-sync) vm_sync=true ;;
  --no-vm-sync) vm_sync=false ;;
  --vm-setup) vm_setup=true ;;
  --no-vm-setup) vm_setup=false ;;
  --store-audit) store_audit=true ;;
  --no-store-audit) store_audit=false ;;
  --health-check) health_check=true ;;
  --no-health-check) health_check=false ;;
  --min-free-bytes)
    if [ "$#" -lt 2 ]; then
      error -l apply "--min-free-bytes requires a value"
      exit 1
    fi
    health_check_min_free_bytes="$2"
    if ! [[ "$health_check_min_free_bytes" =~ ^[1-9][0-9]*$ ]]; then
      error -l apply "--min-free-bytes requires a positive integer value in bytes"
      exit 1
    fi
    shift
    ;;
  --min-free-bytes=*)
    health_check_min_free_bytes="${1#--min-free-bytes=}"
    if [ -z "$health_check_min_free_bytes" ]; then
      error -l apply "--min-free-bytes requires a non-empty value"
      exit 1
    fi
    if ! [[ "$health_check_min_free_bytes" =~ ^[1-9][0-9]*$ ]]; then
      error -l apply "--min-free-bytes requires a positive integer value in bytes"
      exit 1
    fi
    ;;
  --target-user)
    target_user="$2"
    shift
    if [ -z "$target_user" ]; then
      error -l apply "--target-user requires a non-empty value"
      exit 1
    fi
    ;;
  --target-user=*)
    target_user="${1#--target-user=}"
    if [ -z "$target_user" ]; then
      error -l apply "--target-user requires a non-empty value"
      exit 1
    fi
    ;;
  --username)
    NUCLEUS_USERNAME="$2"
    shift
    if [ -z "$NUCLEUS_USERNAME" ]; then
      error -l apply "--username requires a non-empty value"
      exit 1
    fi
    ;;
  -h | --help)
    usage
    ;;
  *)
    error -l apply "unsupported argument '$1'"
    exit 1
    ;;
  esac
  shift
done

# WHY the profile bin: ssh-to-age and sops must resolve when the script is invoked
# directly, not through `nix run .#apply` (which sets runtimeInputs).
_nix_profile_bin="$HOME/.nix-profile/bin"
case ":$PATH:" in
*":$_nix_profile_bin:"*) ;;
*)
  if [ -d "$_nix_profile_bin" ]; then
    PATH="$PATH:$_nix_profile_bin"
    export PATH
  fi
  ;;
esac
unset _nix_profile_bin

_ash_script_dir="$(cd "$(dirname -- "$0")" && pwd -P)"

run_nix() {
  NIX_PATH="nixpkgs=${NUCLEUS_FLAKE_INPUTS_NIXPKGS:-$(nix eval --raw --impure '#{self.flakeInputs.nixpkgs.outPath}' 2>/dev/null || echo '/nix/store/placeholder-nixpkgs')}" \
    run_nix_with_eval_cache_repair nix --option warn-dirty false "$@"
}

# WHY: the repair sets its retry NIX_CONFIG inside its own subshell, so the
# escalated command must read the variable at call time; capturing it in
# run_nix_as_root would pin the first attempt's config onto the retry.
_run_nix_as_root_nix() {
  # WHY pass the color vars: empty values read as unset to _nuc_color_init, so
  # non-color runs stay byte-identical. Activation scripts never see them, since
  # nix-darwin's activate script runs under `#!/usr/bin/env -i`.
  # Nix eval is hermetic here: the env catalog is a static attrset in the repo
  # tree, so no NUCLEUS_REPO_ROOT forwarding is needed and --impure is dropped.
  # Point <nixpkgs> at the flake-locked input so apply does not resolve it through
  # a rolling channel. NUCLEUS_FLAKE_INPUTS_NIXPKGS is set by run_pin_flake_inputs.
  _nixpkgs_path="${NUCLEUS_FLAKE_INPUTS_NIXPKGS:-$(nix eval --raw --impure '#{self.flakeInputs.nixpkgs.outPath}' --apply p: p 2>/dev/null || echo '/nix/store/placeholder-nixpkgs')}"
  sudo -H env \
    "NIX_CONFIG=${NIX_CONFIG:-}" \
    "NIX_PATH=nixpkgs=${_nixpkgs_path}" \
    "FORCE_COLOR=${FORCE_COLOR:-}" \
    "NO_COLOR=${NO_COLOR:-}" \
    "CLICOLOR_FORCE=${CLICOLOR_FORCE:-}" \
    "TERM=${TERM:-}" \
    nix --option warn-dirty false "$@"
}

run_nix_as_root() {
  run_nix_with_eval_cache_repair _run_nix_as_root_nix "$@"
}

start_sudo_keepalive() {
  # Prompt for the sudo password once, before build output floods the terminal.
  sudo -v

  # Refresh the sudo timestamp so a long rebuild does not prompt mid-build. The
  # loop dies with the parent and holds no stdio, so a piped run does not hang.
  SCRIPT_PID=$$
  {
    while true; do
      sleep 55
      kill -0 "$SCRIPT_PID" 2>/dev/null || exit
      sudo -n true
    done
  } </dev/null >/dev/null 2>&1 &
  SUDO_KEEPALIVE_PID=$!
}

run_health_check() {
  if [ "$health_check" != true ]; then
    return 0
  fi

  _rhc_args=(health-check)
  if [ "$store_audit" = true ]; then
    _rhc_args+=(--store-audit)
  fi
  if [ -n "$health_check_min_free_bytes" ]; then
    _rhc_args+=(--min-free-bytes "$health_check_min_free_bytes")
  fi
  run_nix run "$REPO_ROOT/src#apply" -- "${_rhc_args[@]}"
}

run_pre_build() {
  # WHY hard-error: the activation builds the same derivation and would fail with
  # the same error, so continuing only doubles the failure output.
  _rpb_host="$(resolve_nucleus_host)"
  case "$_rpb_host" in
  MacBook)
    say -l pre-build "pre-building system derivation closure..."
    if ! run_nix build --no-link "$REPO_ROOT/src#darwinConfigurations.MacBook.system"; then
      die -l pre-build "pre-build failed — aborting apply"
    fi
    ;;
  NixOS)
    say -l pre-build "pre-building system derivation closure..."
    if ! run_nix_as_root build --no-link "$REPO_ROOT/src#nixosConfigurations.NixOS.system"; then
      die -l pre-build "pre-build failed — aborting apply"
    fi
    ;;
  *)
    _rpb_user="${target_user:-${NUCLEUS_USERNAME:-$(id -un)}}"
    say -l pre-build "pre-building home-manager derivation closure for $_rpb_user..."
    if ! run_nix build --no-link "$REPO_ROOT/src#homeConfigurations.$_rpb_user.activationPackage"; then
      die -l pre-build "pre-build failed — aborting apply"
    fi
    ;;
  esac
}

run_caddy_local_ca_trust() {
  _rclct_script="$REPO_ROOT/src/scripts/services/caddy-trust.sh"
  if [ ! -f "$_rclct_script" ]; then
    say -l caddy-trust "caddy-trust.sh not found at $_rclct_script; skipping local CA trust"
    return
  fi

  if ! bash "$_rclct_script" "$1"; then
    # WHY: caddy-trust is a convenience feature; apply succeeds without local CA trust.
    warn -l caddy-trust 'delegated trust script exited with an error (continuing without failing apply)'
  fi
}

run_pin_flake_inputs() {
  # Pin flake inputs into a profile so daily GC keeps the *-source paths alive;
  # otherwise every apply re-fetches them from cache.nixos.org.
  _rpfi_profile="/nix/var/nix/profiles/flake-inputs"
  say -l flake-inputs "pinning flake inputs to $_rpfi_profile..."
  if ! run_nix_as_root build --profile "$_rpfi_profile" "$REPO_ROOT/src#flakeInputs"; then
    # WHY: flake inputs re-fetch next apply, so that pin really is a GC optimization; the devShell is the dev environment, so its failure is fatal.
    warn -l flake-inputs "flakeInputs build failed (inputs may re-fetch next apply)"
  else
    # Set NUCLEUS_FLAKE_INPUTS_NIXPKGS to the flake-locked nixpkgs path so that
    # <nixpkgs> resolves to the pinned commit from src/flake.lock, not a rolling channel.
    if [ -d "$_rpfi_profile/nixpkgs" ]; then
      export NUCLEUS_FLAKE_INPUTS_NIXPKGS="$_rpfi_profile/nixpkgs"
    fi
  fi
}

run_pin_devshell() {
  # Pin the devShell closure into a profile so daily GC keeps the stdenv/bash/
  # toolchain closure alive. Otherwise `nix develop` (used directly, since
  # .envrc is banned in this repo) leaves no persistent GC root and the
  # closure is freed under store pressure, leaving inherited NIX_CC/builder/
  # stdenv pointing at dead paths (the init.zsh scrubber reports them).
  case "$(uname -s)-$(uname -m)" in
  Darwin-arm64) _rpds_system="aarch64-darwin" ;;
  Linux-x86_64) _rpds_system="x86_64-linux" ;;
  *)
    warn -l devshell "unsupported host '$(uname -s)-$(uname -m)'; skipping devShell pin"
    return 0
    ;;
  esac
  _rpds_profile="/nix/var/nix/profiles/nucleus-devshell"
  say -l devshell "pinning devShell closure to $_rpds_profile..."
  if ! run_nix_as_root build --profile "$_rpds_profile" "$REPO_ROOT/src#devShells.$_rpds_system.default"; then
    die -l devshell "devShell build failed — aborting apply"
  fi
}

run_post_apply() {
  # Each step is best-effort: failures warn but do not abort apply.
  local _target="${1:-}"
  local _flags=(--repo-root "$REPO_ROOT")
  if [ "$ai_sync" = true ]; then _flags+=(--ai-sync); else _flags+=(--no-ai-sync); fi
  if [ "$replica_sync" = true ]; then _flags+=(--replica-sync); fi
  if [ "$vm_setup" = true ]; then _flags+=(--vm-setup); fi
  if [ "$vm_sync" = false ]; then _flags+=(--no-vm-sync); fi
  _flags+=(--target "$_target")

  local _rpa_failed_step_file _rpa_rc _rpa_step
  _rpa_failed_step_file="$(mktemp "${TMPDIR:-/tmp}/nucleus-post-apply-failed.XXXXXX")"
  _rpa_rc=0
  if ! NUCLEUS_POST_APPLY_FAILED_STEP_FILE="$_rpa_failed_step_file" \
    bash "$REPO_ROOT/src/scripts/post-apply.sh" "${_flags[@]}"; then
    _rpa_rc=1
  fi
  if [ -s "$_rpa_failed_step_file" ]; then
    _rpa_step="$(tr '\n' ',' <"$_rpa_failed_step_file" | sed 's/,$//')"
    if [ -n "$_rpa_step" ]; then
      _apply_history_phase="post-apply:${_rpa_step}"
      _rpa_rc=1
    fi
  fi
  rm -f "$_rpa_failed_step_file"
  return "$_rpa_rc"
}

_apply_cleared_targets=""

clear_managed_service_gates() {
  local host="$1" registry="$REPO_ROOT/src/modules/services.json"
  local svc_script="$REPO_ROOT/scripts/svc.sh"

  if ! bash "$SCRIPT_DIR/services/managed-services-enable.sh" \
    "$registry" "$host" "$svc_script"; then
    die -l enable "could not clear managed service enable gates for $host"
  fi
  _apply_cleared_targets="$(service_targets_for_host "$registry" "$host")" ||
    die -l enable "could not list managed service targets for $host"
}

repair_managed_service_gates() {
  local host="$1" registry="$REPO_ROOT/src/modules/services.json"
  local svc_script="$REPO_ROOT/scripts/svc.sh" target entry svc_type id scope unit_path
  local launchd_domain probe_target sudo_prefix scope_flag load_state rc probe_out probe_rc seen=" "

  [ -n "$_apply_cleared_targets" ] || return 0

  while IFS= read -r target; do
    [ -n "$target" ] || continue
    case "$seen" in
    *" $target "*) continue ;;
    esac
    seen="$seen$target "

    # WHY: the registry starts with a string $schema row, which cannot be
    # indexed as a service object.
    entry="$(jq -c --arg host "$host" --arg id "$target" '
      . as $registry
      | first(
          ($registry[$id].hosts[$host] // empty),
          ([ $registry[]
             | select(type == "object")
             | . as $service
             | select($service.hosts[$host].prefixMatch == true)
             | select($id | startswith($service.hosts[$host].service))
             | $service.hosts[$host] ][0] // empty)
        )
    ' "$registry")" || die -l enable "cannot resolve the registry entry for $target"
    [ -n "$entry" ] || die -l enable "no registry entry for $target"

    svc_type="$(printf '%s' "$entry" | jq -r '.type')"
    scope="$(printf '%s' "$entry" | jq -r '.scope // "system"')"
    unit_path="$(printf '%s' "$entry" | jq -r '.unitPath // ""')"
    id="$target"
    if [ "$(printf '%s' "$entry" | jq -r '.prefixMatch // false')" != "true" ]; then
      id="$(printf '%s' "$entry" | jq -r '.service')"
    fi

    case "$svc_type" in
    macos-launchctl)
      sudo_prefix=""
      [ "$scope" = "system" ] && sudo_prefix="sudo"
      launchd_domain="$(printf '%s' "$entry" | jq -r '.launchdDomain // "gui"')"
      [ "$scope" = "system" ] && launchd_domain="system"
      probe_target="$(supervisor_resolve_target "$scope" "$launchd_domain" "$id")"
      if ! command -v launchctl >/dev/null 2>&1; then
        die -l enable "launchctl is unavailable; cannot probe $target"
      fi
      if launchctl_job_loaded "$probe_target" "$sudo_prefix"; then
        rc=0
      else
        # WHY: launchctl reports an unloaded job as exit 113, so a boolean
        # probe needs a second read to tell absence from a failed probe.
        probe_out=""
        probe_rc=0
        probe_out="$($sudo_prefix launchctl print "$probe_target" 2>&1)" || probe_rc=$?
        case "$probe_rc" in
        0) rc=0 ;;
        113) rc=1 ;;
        *)
          case "$probe_out" in
          *"Could not find service"* | *"could not find service"*) rc=1 ;;
          *) die -l enable "loaded-state probe for $target failed with launchctl exit $probe_rc" ;;
          esac
          ;;
        esac
      fi
      ;;
    nixos-systemctl)
      if ! command -v systemctl >/dev/null 2>&1; then
        die -l enable "systemctl is unavailable; cannot probe $target"
      fi
      # WHY: supervisor_enabled fails closed when the rebuild did not install
      # the unit, so an unreadable unit is never treated as loaded.
      if ! supervisor_enabled "$id" "$unit_path" "$scope"; then
        rc=1
      else
        scope_flag="--system"
        [ "$scope" = "user" ] && scope_flag="--user"
        load_state="$(systemctl "$scope_flag" show -p LoadState --value "$id")" ||
          die -l enable "could not read the load state of $target"
        case "$load_state" in
        loaded) rc=0 ;;
        not-found | stub | masked) rc=1 ;;
        *) die -l enable "unexpected load state '$load_state' for $target" ;;
        esac
      fi
      ;;
    *)
      die -l enable "unsupported service type '$svc_type' for $target"
      ;;
    esac

    case "$rc" in
    0) continue ;;
    1) ;;
    *) die -l enable "loaded-state probe for $target failed with status $rc" ;;
    esac

    say -l enable "starting $target after rebuild"
    "$svc_script" start "$target" ||
      die -l enable "could not start $target after rebuild"
  done <<<"$_apply_cleared_targets"
}

run_terminal_activations() {
  # Commands needing the user's terminal TCC context (macOS Full Disk Access,
  # Accessibility), serialised by the writeTerminalActivations HM step into
  # $NUCLEUS_USER_ROOT/terminal-activations.list. Runs after the rebuild so the
  # manifest exists, before post-apply steps that may depend on those changes.
  # Last resort for macOS TCC workarounds only; the full policy lives in
  # src/modules/terminal-activations.nix.
  _rta_manifest="$NUCLEUS_USER_ROOT/terminal-activations.list"
  if [ ! -f "$_rta_manifest" ]; then
    return
  fi

  _rta_count=$(wc -l <"$_rta_manifest")
  if [ "$_rta_count" -eq 0 ]; then
    rm -f "$_rta_manifest"
    return
  fi

  # check-suppress:suppression_doc: grep returns exit code 1 when no lines match; set -e would abort.
  say -l terminal-activations "running $(grep -c '^[^#]' "$_rta_manifest" || true) terminal-context activation(s)..."
  while IFS= read -r _rta_line; do
    case "$_rta_line" in
    '' | '#'*) continue ;;
    esac
    say -l terminal-activations "$_rta_line"
    if ! eval "$_rta_line"; then
      # WHY: terminal-activations are last-resort TCC workarounds; system already rebuilt successfully.
      warn -l terminal-activations "command exited with error (continuing)"
    fi
  done <"$_rta_manifest"
  rm -f "$_rta_manifest"
}

_apply_history_active=true
_apply_history_recorded=false
_apply_history_phase="preflight"
_lb_started=false

_apply_cleanup() {
  if [ -n "${SUDO_KEEPALIVE_PID-}" ]; then
    # check-suppress:suppression_doc: best-effort cleanup; keepalive may have already exited
    kill "$SUDO_KEEPALIVE_PID" 2>/dev/null || true
  fi
  if [ "${_lb_started-}" = true ] && command -v nucleus-svc >/dev/null 2>&1; then
    # check-suppress:suppression_doc: best-effort cleanup; builder may already be stopped
    nucleus-svc stop linux-builder >/dev/null 2>&1 || true
  fi
}

_apply_history_on_exit() {
  _ahe_rc=$?
  trap - EXIT INT TERM
  _apply_cleanup
  if [ "$_ahe_rc" -ne 0 ] && [ "${_apply_history_recorded}" = false ]; then
    # Subshell keeps best-effort recording from killing the trap when the lib dies (e.g. missing jq).
    (apply_history_record "failure" "${_apply_history_phase}" "$REPO_ROOT" "$(resolve_nucleus_host)" "$(id -un)") 2>/dev/null || true # check-suppress:suppression_doc: preserve original apply failure exit status
    _apply_history_recorded=true
  fi
  exit "$_ahe_rc"
}

_apply_history_on_signal() {
  _ahs_sig="$1"
  case "$_ahs_sig" in
  INT) _ahs_rc=130 ;;
  TERM) _ahs_rc=143 ;;
  *) _ahs_rc=1 ;;
  esac
  trap - EXIT INT TERM
  _apply_cleanup
  if [ "${_apply_history_recorded}" = false ]; then
    # Subshell keeps best-effort recording from killing the trap when the lib dies (e.g. missing jq).
    (apply_history_record "failure" "${_apply_history_phase}" "$REPO_ROOT" "$(resolve_nucleus_host)" "$(id -un)") 2>/dev/null || true # check-suppress:suppression_doc: preserve original signal exit status
    _apply_history_recorded=true
  fi
  exit "$_ahs_rc"
}

trap '_apply_history_on_exit' EXIT
trap '_apply_history_on_signal INT' INT
trap '_apply_history_on_signal TERM' TERM

case "$(uname -s)" in
Darwin)
  # nix-darwin manages the system layer and the user Home Manager profile, and
  # darwin-rebuild invokes sudo internally for the system activation.
  if [ -n "$target_user" ]; then
    say -l apply "--target-user is ignored on Darwin system rebuilds (host-level configuration selects the Home Manager user)."
  fi
  start_sudo_keepalive
  "$_ash_script_dir/secrets/generate-ssh-host-key.sh"
  "$_ash_script_dir/secrets/register-host-age-key.sh" --repo-root "$REPO_ROOT"
  run_health_check
  run_pre_build
  # Front-load the devShell/flake-inputs closures so the rust toolchain and inputs
  # are built during pre-build rather than late in activation.
  run_pin_flake_inputs
  run_pin_devshell
  # linux-builder saves ~500 MiB RAM when idle; unified exit handling stops it if we started it.
  _lb_started=false
  if command -v nucleus-svc >/dev/null 2>&1; then
    if ! nucleus-svc status linux-builder >/dev/null 2>&1; then
      notice -l linux-builder "starting linux-builder (takes ~30-60s)..."
      if nucleus-svc start linux-builder; then
        _lb_started=true
      else
        warn -l linux-builder "failed to start linux-builder; builds may fail"
      fi
    fi
  fi
  # Activation scripts run under `env -i` and cannot read NUCLEUS_REPO_ROOT, so
  # record the root at the SYSTEM root where derive_repo_root finds it (menu-bar
  # and autostart convergence depend on it).
  sudo -H install -d -m 0755 "/Library/Application Support/nucleus"
  printf '%s\n' "$REPO_ROOT" | sudo -H tee "/Library/Application Support/nucleus/repo-root" >/dev/null
  # WHY -H: root-owned HOME keeps Nix from inheriting a user-owned one.
  clear_managed_service_gates "$(resolve_nucleus_host)"
  _apply_history_phase="rebuild"
  _apply_store_lock_seen="$(mktemp "${TMPDIR:-/tmp}/nucleus-apply-store-lock.XXXXXX")"
  store_lock_run_bounded \
    "${NUCLEUS_STORE_LOCK_DEADLINE:-600}" \
    "${NUCLEUS_STORE_LOCK_PROGRESS_INTERVAL:-30}" \
    "waiting for the big garbage collector lock" \
    "$_apply_store_lock_seen" \
    -- run_nix_as_root run "$REPO_ROOT/src#darwin-rebuild" -- switch --flake "$REPO_ROOT/src#MacBook"
  repair_managed_service_gates "$(resolve_nucleus_host)"
  _apply_history_phase="post-apply"
  # refresh the recorded live repo root in case the checkout moved during activation
  _post_rebuild_repo_root="$(derive_repo_root)"
  printf '%s\n' "$_post_rebuild_repo_root" | sudo -H tee "/Library/Application Support/nucleus/repo-root" >/dev/null
  run_terminal_activations
  "$_ash_script_dir/install-prek-hooks.sh" --repo-root "$REPO_ROOT"
  run_caddy_local_ca_trust sudo
  run_post_apply MacBook
  if [ "$_lb_started" = true ]; then
    # check-suppress:suppression_doc: best-effort cleanup; builder may already be stopped
    nucleus-svc stop linux-builder >/dev/null 2>&1 || true
    _lb_started=false
  fi
  # Subshell keeps best-effort recording from killing the script when the lib dies (e.g. missing jq).
  (apply_history_record "success" "" "$REPO_ROOT" "$(resolve_nucleus_host)" "$(id -un)") || warn -l apply-history "failed to record apply success"
  _apply_history_recorded=true
  ;;
Linux)
  if [ -f /etc/NIXOS ]; then
    # nixos-rebuild applies the system layer and the embedded home-manager
    # module in one atomic activation.
    if [ -n "$target_user" ]; then
      say -l apply "--target-user is ignored on NixOS system rebuilds (host-level configuration selects the Home Manager user)."
    fi
    start_sudo_keepalive
    "$_ash_script_dir/secrets/generate-ssh-host-key.sh"
    "$_ash_script_dir/secrets/register-host-age-key.sh" --repo-root "$REPO_ROOT"
    run_health_check
    run_pre_build
    # Front-load the devShell/flake-inputs closures (see Darwin branch).
    run_pin_flake_inputs
    run_pin_devshell
    # Activation scripts run under `env -i`, so record the live root at the
    # SYSTEM root where derive_repo_root finds it.
    sudo -H install -d -m 0755 "/var/lib/nucleus"
    printf '%s\n' "$REPO_ROOT" | sudo -H tee "/var/lib/nucleus/repo-root" >/dev/null
    # Keep root invocations on root-owned HOME for consistent Nix behavior.
    clear_managed_service_gates "$(resolve_nucleus_host)"
    _apply_history_phase="rebuild"
    _apply_store_lock_seen="$(mktemp "${TMPDIR:-/tmp}/nucleus-apply-store-lock.XXXXXX")"
    store_lock_run_bounded \
      "${NUCLEUS_STORE_LOCK_DEADLINE:-600}" \
      "${NUCLEUS_STORE_LOCK_PROGRESS_INTERVAL:-30}" \
      "waiting for the big garbage collector lock" \
      "$_apply_store_lock_seen" \
      -- run_nix_as_root run "$REPO_ROOT/src#nixos-rebuild" -- switch --flake "$REPO_ROOT/src#NixOS"
    repair_managed_service_gates "$(resolve_nucleus_host)"
    _apply_history_phase="post-apply"
    # refresh in case the checkout moved during activation
    _post_rebuild_repo_root="$(derive_repo_root)"
    printf '%s\n' "$_post_rebuild_repo_root" | sudo -H tee "/var/lib/nucleus/repo-root" >/dev/null
    run_terminal_activations
    "$_ash_script_dir/install-prek-hooks.sh" --repo-root "$REPO_ROOT"
    run_caddy_local_ca_trust sudo
    run_post_apply NixOS
    # Subshell keeps best-effort recording from killing the script when the lib dies (e.g. missing jq).
    (apply_history_record "success" "" "$REPO_ROOT" "$(resolve_nucleus_host)" "$(id -un)") || warn -l apply-history "failed to record apply success"
    _apply_history_recorded=true
  else
    # Standalone Home Manager (plain Linux or WSL): no system layer and no sudo,
    # so no keepalive. The profile name matches the homeConfigurations key.
    target_username="${target_user:-${NUCLEUS_USERNAME:-$(id -un)}}"
    run_health_check
    run_pre_build
    # Front-load the devShell/flake-inputs closures (see Darwin branch).
    run_pin_flake_inputs
    run_pin_devshell
    clear_managed_service_gates "$(resolve_nucleus_host)"
    _apply_history_phase="rebuild"
    run_nix run "$REPO_ROOT/src#home-manager" -- switch --flake "$REPO_ROOT/src#$target_username"
    repair_managed_service_gates "$(resolve_nucleus_host)"
    _apply_history_phase="post-apply"
    run_terminal_activations
    "$_ash_script_dir/install-prek-hooks.sh" --repo-root "$REPO_ROOT"
    run_caddy_local_ca_trust user
    run_post_apply NixOS
    # Subshell keeps best-effort recording from killing the script when the lib dies (e.g. missing jq).
    (apply_history_record "success" "" "$REPO_ROOT" "$(resolve_nucleus_host)" "$(id -un)") || warn -l apply-history "failed to record apply success"
    _apply_history_recorded=true
  fi
  ;;
*)
  error "unsupported OS '$(uname -s)'"
  exit 1
  ;;
esac
