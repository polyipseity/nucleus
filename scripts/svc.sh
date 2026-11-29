#!/usr/bin/env bash
# Uniform CLI for listing, starting, stopping, restarting, enabling and
# disabling services across macOS (launchctl) and NixOS (systemctl). Services
# live in src/modules/services.json, the canonical registry.
#
# SVC_DOMAIN_FILTER sets the default domain (user|system|all) when no
# --user/--system flag is given (default: all).
#
# Needs services.json in the repo, jq, launchctl or systemctl, and passwordless
# sudo for system-domain operations.

set -euo pipefail

# Resolve symlinks so SCRIPT_DIR works from Nix wrapper symlinks.
_self="$0"
if [ -h "$_self" ]; then
  _target="$(readlink "$_self")"
  case "$_target" in
  /*) _self="$_target" ;;
  *) _self="$(dirname "$_self")/$_target" ;;
  esac
fi
SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$_self")" && pwd)"
# shellcheck source=../src/scripts/lib/bash-guard.sh
. "$SCRIPT_DIR/../src/scripts/lib/bash-guard.sh"
bash_guard_require 5 1 svc

# shellcheck source=../src/scripts/lib/lib.sh
. "$SCRIPT_DIR/../src/scripts/lib/lib.sh"
. "$SCRIPT_DIR/../src/scripts/lib/service-health.sh"
. "$SCRIPT_DIR/../src/scripts/lib/macos-launch-services.sh"
. "$SCRIPT_DIR/../src/scripts/lib/svc-instances.sh"
# shellcheck source=../src/scripts/lib/service-targets.sh
. "$SCRIPT_DIR/../src/scripts/lib/service-targets.sh"
# shellcheck source=../src/scripts/lib/service-liveness.sh
[ -n "${_NUCLEUS_SERVICE_LIVENESS_SOURCED-}" ] || . "$SCRIPT_DIR/../src/scripts/lib/service-liveness.sh"

# WHY: the help text is the executable contract, so it must enumerate every
# subcommand, flag and domain option the parsers accept.
usage() {
  usage_std "$(basename "$0")" "list|status|start|stop|restart|enable|disable|unblock|verify|endpoint|logs|log-paths|log-config [service...] [options]"
  cat <<'EOF'
  list [service...]                 List services with status (instance ids included).
  status [service...]               Show status of specified services (all if omitted).
  --user                            Show only user-domain services (no sudo needed).
  --system                          Show only system-domain services (requires sudo).
  start <service>                   Start a service.
  stop <service>                    Stop a service.
  restart <service>                 Restart a service, repairing a blocked cloud mount first if needed.
  enable <service>                  Enable auto-start.
  disable <service>                 Disable auto-start.
  unblock <service...>              Clear blocked/restart health state for services.
  verify [service...]               Check all (or specified) services, warn if inactive.
  --list-services                   Print host-filtered service instance IDs, one per line.
  endpoint <service> [<name>]       Show network endpoint(s) for a service.
  --list-endpoints <service>        Print endpoint names for a service.
  logs [service...]                 Show service logs (list available if no service).
  -n|--lines <count>                logs: number of log lines to show (default: 10).
  --since <timestamp>               logs: show entries since timestamp (journald).
  --raw                             logs: show unsanitized log output.
  log-paths [service...]            Print log file path(s).
  log-config [service...]           Show effective logging configuration.
  --json                            Machine-readable JSON output.
  --verbose                         Show action result summaries (start/restart).
  --disable                         With stop: disable auto-start after stopping.
  --enable                          With start: enable auto-start before starting.
  --unblock                         With start/restart: clear blocked state before the action.
  -h|--help                         Show usage.

  stop warns when the platform will bring the service back: a persistent
  launchd job, or an enabled scheduled task. start warns when the service is not
  enabled. Pass --disable or --enable to apply the remedy in the same run. Pass
  --unblock with start or restart to clear blocked health state first.

  Services are registry keys from src/modules/services.json. Entries flagged
  prefixMatch stand in for one runtime service per instance: list and status
  print each instance id, and any action accepts either the registry key (acts
  on every live instance) or an exact instance id printed by list/status.
  A prefix-match key with no live instance is reported as n/a, and an action on
  it fails with "no instances found".
EOF
}

REPO_ROOT="$(derive_repo_root)"
SERVICES_JSON="$REPO_ROOT/src/modules/services.json"
HOST="$(resolve_nucleus_host)"

case "$HOST" in
MacBook | NixOS) ;;
*) error "unsupported host '$HOST'" ;;
esac

# WHY: escalate whenever the sudo binary exists, hard-error only when it is
# entirely absent, since system-domain operations cannot run without it.
SUDO_BIN_AVAILABLE=false
if command -v sudo >/dev/null 2>&1; then
  SUDO_BIN_AVAILABLE=true
fi

REAL_USER_UID="$(id -u)"
if [ "$EUID" -eq 0 ] && [ -n "${SUDO_UID:-}" ]; then
  REAL_USER_UID="$SUDO_UID"
fi

# WHY: the shared filter keeps apply and this CLI on the same registry shape.
read_registry() {
  local filtered
  if ! filtered="$(service_registry_for_host "$SERVICES_JSON" "$HOST")"; then
    error "cannot read services registry at $SERVICES_JSON"
    return 1
  fi
  printf '%s\n' "$filtered"
}

# WHY: a prefix-match entry stands in for one runtime service per configured
# instance, so every consumer needs the same expansion. Rows are
# key<TAB>display<TAB>platformJson<TAB>instance<TAB>class.
resolve_entry() {
  local key="$1" display="$2" plat_json="$3" instances configured instance suffix

  if [ "$(printf '%s' "$plat_json" | jq -r '.prefixMatch // false')" != "true" ]; then
    printf '%s\t%s\t%s\t%s\tlive\n' "$key" "$display" "$plat_json" "$key"
    return 0
  fi

  instances=$(service_live_instances "$key" "$plat_json")
  configured=$(svc_configured_instance_ids "$plat_json" "$(configured_mounts)")

  while IFS= read -r instance; do
    [ -n "$instance" ] || continue
    suffix=$(svc_instance_suffix "$plat_json" "$instance")
    printf '%s\t%s (%s)\t%s\t%s\tlive\n' \
      "$key" "$display" "$suffix" "$(svc_instance_entry "$plat_json" "$instance")" "$instance"
  done <<<"$instances"

  while IFS= read -r instance; do
    [ -n "$instance" ] || continue
    if svc_list_contains "$instances" "$instance"; then continue; fi
    suffix=$(svc_instance_suffix "$plat_json" "$instance")
    printf '%s\t%s (%s)\t%s\t%s\tconfigured\n' \
      "$key" "$display" "$suffix" "$(svc_instance_entry "$plat_json" "$instance")" "$instance"
  done <<<"$configured"

  if [ -z "$instances" ] && [ -z "$configured" ]; then
    printf '%s\t%s\t%s\t%s\tpseudo\n' "$key" "$display" "$plat_json" "$key"
  fi
}

# WHY: prefix matching lets users run 'svc status jelly' instead of the full id.
# Unresolved names become ERROR:<name> rows that carry the name, so callers can
# surface them without aborting mid-output.
resolve_service_names() {
  local registry="$1"
  shift
  local names=("$@")

  if [ "${#names[@]}" -eq 0 ]; then
    while IFS=$'\t' read -r key display plat_json; do
      resolve_entry "$key" "$display" "$plat_json"
    done < <(printf '%s' "$registry" | jq -r 'to_entries[] | [.key, .value.displayName, (.value.hostEntry | tojson)] | @tsv')
    return
  fi

  for name in "${names[@]}"; do
    local entry
    entry=$(printf '%s' "$registry" | jq -c --arg name "$name" '.[$name] // empty')
    if [ -n "$entry" ]; then
      resolve_entry "$name" "$(printf '%s' "$entry" | jq -r '.displayName')" "$(printf '%s' "$entry" | jq -c '.hostEntry')"
      continue
    fi
    resolve_instance_name "$registry" "$name"
  done
}

# WHY: list and status print concrete ids, so those ids must be valid arguments
# everywhere. Membership is checked against live enumeration so a mistyped id is
# reported as such instead of as an inactive service.
resolve_instance_name() {
  local registry="$1" name="$2" match key display plat_json instances prefix expected

  match=$(printf '%s' "$registry" | jq -c --arg name "$name" '
    to_entries
    | map(select(.value.hostEntry.prefixMatch == true))
    | map(select((.value.hostEntry.service // "") as $p | ($p | length) > 0 and ($name | startswith($p))))
    | first // empty')
  if [ -z "$match" ]; then
    printf '%s\t%s\t%s\t%s\terror\n' "ERROR:$name" "$name" '{"error":"service not found in registry"}' "$name"
    return 0
  fi

  key=$(printf '%s' "$match" | jq -r '.key')
  display=$(printf '%s' "$match" | jq -r '.value.displayName')
  plat_json=$(printf '%s' "$match" | jq -c '.value.hostEntry')
  prefix=$(printf '%s' "$plat_json" | jq -r '.service')
  instances=$(svc_prefix_instances "$plat_json")
  if ! svc_list_contains "$instances" "$name"; then
    for expected in $(svc_configured_instance_ids "$plat_json" "$(configured_mounts)"); do
      [ "$expected" = "$name" ] || continue
      printf '%s\t%s (%s)\t%s\t%s\tconfigured\n' \
        "$key" "$display" "$(svc_instance_suffix "$plat_json" "$name")" \
        "$(svc_instance_entry "$plat_json" "$name")" "$name"
      return 0
    done
    printf '%s\t%s\t%s\t%s\terror\n' "ERROR:$name" "$name" \
      "{\"error\":\"no such instance (prefix '$prefix'); run 'nucleus-svc list'\"}" "$name"
    return 0
  fi

  printf '%s\t%s (%s)\t%s\t%s\tlive\n' \
    "$key" "$display" "$(svc_instance_suffix "$plat_json" "$name")" \
    "$(svc_instance_entry "$plat_json" "$name")" "$name"
}

# WHY: every prefix-match entry would otherwise run the loader again; memoizing
# keeps one loader invocation per run.
configured_mounts() {
  printf '%s\n' "$_configured_mounts"
}

# WHY: the loader needs jq and a live repo root. Resolving it here rather than
# inside resolve_entry's command substitutions keeps its failure fatal instead of
# silently reporting "nothing configured".
init_configured_mounts() {
  local registry="$1"

  if [ "$(printf '%s' "$registry" | jq -r '[.[] | select(.hostEntry.prefixMatch == true)] | length')" = "0" ]; then
    _configured_mounts="[]"
    _configured_mounts_set=true
    return 0
  fi

  if ! _configured_mounts=$(svc_configured_mounts "$REPO_ROOT" "$HOST"); then
    die "cannot read the user registry for $HOST"
  fi
  _configured_mounts_set=true
}

# WHY: an explicitly named not-loaded instance is an error, while an aggregate
# selection must keep acting on the instances that are live.
row_is_named() {
  local wanted="$1" name

  for name in ${service_names[@]+"${service_names[@]}"}; do
    [ "$name" = "$wanted" ] && return 0
  done
  return 1
}

# WHY: liveness comes from the declared network.default endpoint so the column
# reports service health, not only supervisor state. Probe failures must not
# abort listing; unknown is safer than a confident false negative.
svc_liveness() {
  local registry="$1" key="$2" row_class="$3"

  if [ "$row_class" != "live" ]; then
    printf 'n/a\n'
    return 0
  fi

  local endpoint_json
  endpoint_json=$(printf '%s' "$registry" | jq -c --arg k "$key" '.[$k].network.default // empty' 2>/dev/null) || endpoint_json=""
  if [ -z "$endpoint_json" ] || [ "$endpoint_json" = "null" ]; then
    printf '%s\n' '-'
    return 0
  fi
  if ! printf '%s' "$endpoint_json" | jq -e 'type == "object" and .host and .port and .protocol' >/dev/null 2>&1; then
    printf '%s\n' '-'
    return 0
  fi
  if ! command -v svc_liveness_probe_endpoint >/dev/null 2>&1; then
    printf 'unknown\n'
    return 0
  fi

  local reason rc=0
  reason="$(svc_liveness_probe_endpoint "$endpoint_json" 2>/dev/null)" || rc=$?
  case "$rc" in
  0) printf 'live\n' ;;
  1) printf 'dead\n' ;;
  *) printf 'unknown\n' ;;
  esac
}

# WHY: reporting such a row as "inactive" would be a lie: nothing was probed.
placeholder_status_json() {
  case "$1" in
  pseudo) printf '{"status":"n/a","running":false,"enabled":false,"pid":null,"crashLoop":"-","liveness":"n/a"}\n' ;;
  configured) printf '{"status":"not-loaded","running":false,"enabled":false,"pid":null,"configured":true,"crashLoop":"-","liveness":"n/a"}\n' ;;
  esac
}

# WHY: the list probe misses services in a transient state that launchctl print
# reports as running, so a fallback print check runs before declaring the
# service inactive.
svc_status() {
  local name="$1"
  local entry_json="$2"
  local platform_json blocked remedy

  local svc_type svc_id scope_flag=""
  svc_type=$(echo "$entry_json" | jq -r '.type')
  svc_id=$(echo "$entry_json" | jq -r '.service // .taskPath // ""')

  case "$svc_type" in
  macos-launchctl)
    local domain_flag=""
    local scope launchd_domain
    scope=$(echo "$entry_json" | jq -r '.scope // "system"')
    launchd_domain=$(echo "$entry_json" | jq -r '.launchdDomain // "gui"')
    [ "$scope" = "system" ] && domain_flag="sudo -n"

    local list_line="" running=true pid="" print_out="" probe_definitive=true
    local socket_activated
    socket_activated=$(echo "$entry_json" | jq -r '.socketActivated // false')

    # WHY: read-only probes must not report a confident false inactive when the
    # probe could not run. For system scope, unprivileged launchctl print can be
    # definitive; if it is inconclusive, escalate to sudo -n when available. A
    # probe that stays inconclusive yields status unknown instead of inactive.
    if [ "$scope" = "user" ] && [ "$EUID" -eq 0 ]; then
      # check-suppress:suppression_doc: service may not exist or may never have started; probe expected to fail.
      list_line=$(launchctl asuser "$REAL_USER_UID" launchctl list 2>/dev/null | awk -v label="$svc_id" 'NR>1 && $3==label { print $1, $2 }' || true)
    elif [ "$scope" = "system" ]; then
      local _svc_print_target _svc_probe_prefix _svc_probe_rc _svc_probe_def _svc_probe_out
      _svc_print_target="$(supervisor_resolve_target "$scope" "$launchd_domain" "$svc_id")"
      probe_definitive=false
      for _svc_probe_prefix in "" "$domain_flag"; do
        _svc_probe_rc=0
        # check-suppress:suppression_doc: service may not exist or may never have started; probe expected to fail.
        _svc_probe_out=$($_svc_probe_prefix launchctl print "$_svc_print_target" 2>&1) || _svc_probe_rc=$?
        _svc_probe_def=false
        case "$_svc_probe_out" in
        *"state ="* | *"pid ="* | *"last exit code ="* | *"Could not find service"* | *"could not find service"* | *"Bad request"*)
          _svc_probe_def=true
          ;;
        esac
        if [ "$_svc_probe_rc" -eq 0 ]; then
          _svc_probe_def=true
        fi
        if [ "$_svc_probe_def" = true ]; then
          print_out="$_svc_probe_out"
          probe_definitive=true
          case "$print_out" in
          *"state = running"*)
            running=true
            pid=$(echo "$print_out" | sed -n 's/.*pid = \([0-9]*\).*/\1/p')
            [ -z "$pid" ] && pid=""
            ;;
          *)
            running=false
            ;;
          esac
          if [ -n "$_svc_probe_prefix" ]; then
            # check-suppress:suppression_doc: service may not exist or may never have started; probe expected to fail.
            list_line=$($_svc_probe_prefix launchctl list 2>/dev/null | awk -v label="$svc_id" 'NR>1 && $3==label { print $1, $2 }' || true)
          fi
          break
        fi
      done
      if [ "$probe_definitive" = true ] && [ -z "$pid" ] && [ -n "$list_line" ]; then
        pid=$(echo "$list_line" | awk '{ print $1 }')
        if [ "$pid" = "-" ] || [ -z "$pid" ]; then pid=""; fi
      fi
    else
      # check-suppress:suppression_doc: service may not exist or may never have started; probe expected to fail.
      list_line=$($domain_flag launchctl list 2>/dev/null | awk -v label="$svc_id" 'NR>1 && $3==label { print $1, $2 }' || true)
    fi

    if [ "$scope" != "system" ]; then
      if [ -z "$list_line" ]; then
        running=false
      else
        pid=$(echo "$list_line" | awk '{ print $1 }')
        if [ "$pid" = "-" ] || [ -z "$pid" ]; then pid=""; fi
        local last_exit
        last_exit=$(echo "$list_line" | awk '{ print $2 }')
        if [ -z "$pid" ] && [ "$last_exit" != "0" ]; then
          running=false
        fi
      fi
      if [ "$running" != "true" ]; then
        local _svc_print_rc=0
        # check-suppress:suppression_doc: service may not exist or may never have started; probe expected to fail.
        print_out=$($domain_flag launchctl print "$(supervisor_resolve_target "$scope" "$launchd_domain" "$svc_id")" 2>&1) || _svc_print_rc=$?
        case "$print_out" in
        *"state = running"*)
          running=true
          pid=$(echo "$print_out" | sed -n 's/.*pid = \([0-9]*\).*/\1/p')
          [ -z "$pid" ] && pid=""
          ;;
        esac
        : "$_svc_print_rc"
      fi
    fi
    # The disabled gate is a separate question from loaded-ness, so it is read on
    # its own and stays tri-state: only a read that names the state can claim one.
    local domain_target
    if [ "$scope" = "system" ]; then
      domain_target=$(launchctl_bootstrap_domain system "")
    else
      domain_target=$(launchctl_bootstrap_domain "${launchd_domain:-gui}" "$(launchctl_session_uid)")
    fi
    local enabled_json="null"
    local _svc_enabled=""
    _svc_enabled="$(launchctl_service_enabled "$domain_target" "$svc_id" "")"
    if [ "$_svc_enabled" = "unknown" ] && [ "$scope" = "system" ]; then
      _svc_enabled="$(launchctl_service_enabled "$domain_target" "$svc_id" "$domain_flag")"
    elif [ "$_svc_enabled" = "unknown" ] && [ -n "$domain_flag" ]; then
      _svc_enabled="$(launchctl_service_enabled "$domain_target" "$svc_id" "$domain_flag")"
    fi
    case "$_svc_enabled" in
    enabled) enabled_json=true ;;
    disabled) enabled_json=false ;;
    esac
    local status_text state_text="" exit_code=""
    if [ "$probe_definitive" != true ]; then
      status_text="unknown"
      running=false
      pid=""
    elif [ "$running" = true ]; then
      status_text="active"
    elif [ "$socket_activated" = "true" ]; then
      status_text="listening"
    else
      status_text="inactive"
      state_text=$(echo "$print_out" | sed -n 's/.*state = //p' | head -1)
      exit_code=$(echo "$print_out" | sed -n 's/.*last exit code = //p' | head -1 | sed 's/:.*//')
    fi
    platform_json=$(jq -cn \
      --arg status "$status_text" \
      --argjson running "$running" \
      --argjson enabled "$enabled_json" \
      --arg pid "${pid:-}" \
      --arg state "$state_text" \
      --arg exitCode "$exit_code" \
      '{
        status: $status,
        running: $running,
        enabled: $enabled,
        pid: (if ($pid | test("^[0-9]+$")) then ($pid | tonumber) else null end),
        state: (if $state == "" then null else $state end),
        exitCode: (if ($exitCode | test("^-?[0-9]+$")) then ($exitCode | tonumber) else null end)
      }')
    ;;
  nixos-systemctl)
    local scope_flag=""
    [ "$(echo "$entry_json" | jq -r '.scope // "system"')" = "user" ] && scope_flag="--user"

    local is_active is_enabled
    # check-suppress:suppression_doc: unit may not exist on this system; probe expected to fail.
    is_active=$(systemctl $scope_flag is-active "$svc_id" 2>/dev/null || true)
    is_active="${is_active:-inactive}"
    # check-suppress:suppression_doc: unit may not exist on this system; probe expected to fail.
    is_enabled=$(systemctl $scope_flag is-enabled "$svc_id" 2>/dev/null || true)
    is_enabled="${is_enabled:-disabled}"

    local running=true
    [ "$is_active" != "active" ] && running=false
    local enabled_bool=true
    [ "$is_enabled" != "enabled" ] && enabled_bool=false

    local pid="" exit_code=""
    if [ "$running" = true ]; then
      # check-suppress:suppression_doc: unit may not exist on this system; probe expected to fail.
      pid=$(systemctl $scope_flag show -p MainPID "$svc_id" 2>/dev/null | sed 's/MainPID=//' || true)
      [ -z "$pid" ] || [ "$pid" = "0" ] && pid=""
    else
      # check-suppress:suppression_doc: unit may not exist on this system; probe expected to fail.
      exit_code=$(systemctl $scope_flag show -p ExecMainStatus "$svc_id" 2>/dev/null | sed 's/ExecMainStatus=//' || true)
      [ -z "$exit_code" ] && exit_code=""
    fi
    platform_json=$(jq -cn \
      --arg status "$is_active" \
      --argjson running "$running" \
      --argjson enabled "$enabled_bool" \
      --arg pid "${pid:-}" \
      --arg state "$is_active" \
      --arg exitCode "$exit_code" \
      '{
        status: $status,
        running: $running,
        enabled: $enabled,
        pid: (if ($pid | test("^[0-9]+$")) then ($pid | tonumber) else null end),
        state: (if $state == "" then null else $state end),
        exitCode: (if ($exitCode | test("^-?[0-9]+$")) then ($exitCode | tonumber) else null end)
      }')
    ;;
  *)
    platform_json='{"status":"unknown","running":false,"enabled":null,"pid":null,"state":null,"exitCode":null}'
    ;;
  esac

  # WHY: a blocked instance is a nucleus-side state, not a service-manager one.
  # The marker key is the concrete instance id every caller passes as the name;
  # the JSON carries the class alone.
  if svc_health_is_blocked "$name" 2>/dev/null; then                        # check-suppress:suppression_doc: blocked-state probe is best-effort and must not abort status.
    blocked="blocked $(svc_health_get "$name" "class" 2>/dev/null || true)" # check-suppress:suppression_doc: blocked-state probe is best-effort and must not abort status.
    remedy="$(svc_health_get "$name" "remedy" 2>/dev/null || true)"         # check-suppress:suppression_doc: blocked-state probe is best-effort and must not abort status.
  else
    blocked="clear"
    remedy=""
  fi
  printf '%s' "$platform_json" | jq -c --arg b "$blocked" --arg r "$remedy" \
    '. + {blocked: (if $b == "clear" then null else ($b | sub("^blocked "; "")) end), blockedRemedy: (if $r == "" then null else $r end)}' 2>/dev/null ||
    printf '{"status":"unknown","running":false,"enabled":null,"pid":null,"state":null,"exitCode":null,"blocked":null,"blockedRemedy":null}' # check-suppress:suppression_doc: jq shaping is best-effort; fall back to typed unknown row.
}

# WHY: spawn-scheduled, waiting and exit code 78 (EX_CONFIG, which launchd will
# not retry) all need a full bootout+bootstrap to clear the exit memory, because
# launchctl start alone cannot. The unload is waited out before the bootstrap
# (launchctl_bootout_wait) since macOS 26+ unloads asynchronously, and a reload
# that leaves the service unloaded is an error rather than a warning.
# WHY: macOS 26+ SIP blocks unsigned store binaries for system daemons with a
# non-root UserName, which is what produces exit 78 at boot. See
# .agents/instructions/macos-service-hardening.instructions.md.
recover_launchctl_service() {
  local domain="$1" svc_id="$2" sudo_prefix="$3" uid="$4"
  local target
  target=$(launchctl_target "$domain" "$uid" "$svc_id")
  local print_out
  # check-suppress:suppression_doc: service may not exist or may never have started; probe expected to fail.
  print_out=$($sudo_prefix launchctl print "$target" 2>/dev/null || true)
  case "$print_out" in
  *"state = spawn scheduled"* | *"state = waiting"* | *"last exit code = 78"*)
    local plist
    if [ "$domain" = "system" ]; then
      plist="/Library/LaunchDaemons/$svc_id.plist"
    else
      plist="$HOME/Library/LaunchAgents/$svc_id.plist"
    fi
    # WHY: the unload must have completed before the bootstrap: macOS 26+
    # unloads asynchronously, and a bootstrap in between fails with
    # "Bootstrap failed: 5:" while the finished bootout leaves the service
    # unloaded.
    if ! launchctl_bootout_wait "$target" "$sudo_prefix"; then
      error "$svc_id — launchctl bootout did not unload $target"
      return 1
    fi
    local bootstrap_domain bootstrap_out=""
    bootstrap_domain="$(launchctl_bootstrap_domain "$domain" "$uid")"
    if bootstrap_out=$(launchctl_bootstrap_plist "$bootstrap_domain" "$plist" "$target" "$sudo_prefix"); then
      return 0
    fi
    error "$svc_id — launchctl bootstrap failed: $bootstrap_out"
    return 1
    ;;
  esac
  return 1
}

# WHY: service-manager state can lag a few hundred ms after start/restart;
# polling briefly avoids declaring a healthy start a failure.
poll_service_status() {
  local name="$1" entry_json="$2"
  for _i in 1 2 3 4 5 6 7 8; do
    local status_json
    status_json=$(svc_status "$name" "$entry_json")
    local running
    running=$(echo "$status_json" | jq -r '.running')
    if [ "$running" = "true" ]; then
      printf '%s\n' "$status_json"
      return 0
    fi
    sleep 0.5
  done
  printf '%s\n' "$status_json"
  return 1
}

# WHY: a daemon can report "running" while its listener is still binding, so
# the registered ports are checked for that race.
poll_service_ready() {
  _psr_name="$1"
  _psr_entry_json="$2"

  local _psr_status_json
  _psr_status_json=$(poll_service_status "$_psr_name" "$_psr_entry_json") || {
    printf '%s\n' "$_psr_status_json"
    return 1
  }

  local _psr_ports
  # check-suppress:suppression_doc: port may not be occupied by this service; extract_ports returns empty for no-network entries.
  _psr_ports=$(extract_ports "$_psr_entry_json") || true
  if [ -n "$_psr_ports" ]; then
    while IFS=' ' read -r _psr_host _psr_port; do
      wait_for_port "$_psr_port" "$_psr_host" 5 || {
        warn "$_psr_name — running but port $_psr_port ($_psr_host) not listening"
        printf '%s\n' "$_psr_status_json"
        return 1
      }
    done <<EOF
$_psr_ports
EOF
  fi

  printf '%s\n' "$_psr_status_json"
  return 0
}

service_diagnostic() {
  local entry_json="$1"
  local svc_type svc_id
  svc_type=$(echo "$entry_json" | jq -r '.type')
  svc_id=$(echo "$entry_json" | jq -r '.service // ""')
  case "$svc_type" in
  macos-launchctl)
    local scope sudo_prefix="" target launchd_domain
    scope=$(echo "$entry_json" | jq -r '.scope // "system"')
    launchd_domain=$(echo "$entry_json" | jq -r '.launchdDomain // "gui"')
    [ "$scope" = "system" ] && sudo_prefix="sudo -n"
    # check-suppress:suppression_doc: diagnostics are best-effort; target resolution may fail for malformed entries.
    target=$(supervisor_resolve_target "$scope" "$launchd_domain" "$svc_id" 2>/dev/null) || {
      printf 'unreadable\n'
      return 0
    }
    local _diag_out="" _diag_rc=0
    # check-suppress:suppression_doc: diagnostic probe is best-effort; a missing or unreadable service must not abort the caller.
    _diag_out=$($sudo_prefix launchctl print "$target" 2>&1) || _diag_rc=$?
    local _diag_fmt
    _diag_fmt=$(printf '%s\n' "$_diag_out" | awk -F'= ' '/state =/{s=$2} /last exit code/{e=$NF} END{if(s!=""){printf "state=%s", s; if(e!="") printf ", exit=%s", e; printf "\n"}}')
    if [ -n "$_diag_fmt" ]; then
      printf '%s\n' "$_diag_fmt"
    else
      printf 'unreadable\n'
    fi
    return 0
    ;;
  nixos-systemctl)
    local scope_flag=""
    [ "$(echo "$entry_json" | jq -r '.scope // "system"')" = "user" ] && scope_flag="--user"
    local _diag_out="" _diag_rc=0
    # check-suppress:suppression_doc: diagnostic probe is best-effort; systemctl status exits non-zero for inactive units.
    _diag_out=$(systemctl $scope_flag --no-pager -l status "$svc_id" 2>&1) || _diag_rc=$?
    local _diag_fmt
    _diag_fmt=$(printf '%s\n' "$_diag_out" | sed -n 's/.*Active: //p' | head -1)
    if [ -n "$_diag_fmt" ]; then
      printf '%s\n' "$_diag_fmt"
    else
      printf 'unreadable\n'
    fi
    return 0
    ;;
  esac
  printf 'unreadable\n'
  return 0
}

# WHY: launchctl/systemctl can only terminate processes in their tracked tree,
# so a stray process on a service port would survive a restart and keep the new
# instance from binding.
cleanup_service_ports() {
  _csp_entry_json="$1"
  # check-suppress:suppression_doc: port may not be occupied by this service; extract_ports returns empty for no-network entries.
  _csp_ports=$(extract_ports "$_csp_entry_json") || true
  [ -z "$_csp_ports" ] && return 0
  while IFS=' ' read -r _csp_host _csp_port; do
    # check-suppress:suppression_doc: port may not be occupied by this service; extract_ports returns empty for no-network entries.
    kill_processes_on_port "$_csp_port" || true
  done <<EOF
$_csp_ports
EOF
}

# WHY: a reload that starts while the previous volume is still attached gets the
# new mount destroyed as a duplicate, leaving the drive missing until the next
# reboot.
CLOUD_MOUNT_RELEASE_TIMEOUT=30

# WHY: the attach budget is deliberately not declared here.
# wait_cloud_mount_attached reads services.json
# cloud-drive.lifecycle.mountAttachTimeoutSeconds, so this CLI can never quote a
# budget its host's policy no longer declares. Restart backoff belongs to the
# platform manager, not to the runner or to this CLI.

cloud_mount_point() {
  local prefix_entry="$1" instance="$2"

  [ -n "$prefix_entry" ] || return 0
  svc_cloud_mount_point "$prefix_entry" "$(configured_mounts)" "$instance"
}

# WHY: a mount that never releases needs an operator (unmount it, or reboot),
# not another agent started on top of it.
wait_cloud_mount_released() {
  local name="$1" mount_point="$2"

  [ -n "$mount_point" ] || return 0
  if svc_wait_mount_released "$mount_point" "$CLOUD_MOUNT_RELEASE_TIMEOUT"; then
    return 0
  fi

  error "$name — mount point $mount_point is still mounted after ${CLOUD_MOUNT_RELEASE_TIMEOUT}s; not reloading the agent over a stale volume"
  return 1
}

# WHY: an agent whose provider refused the volume exits 0 by design, so the job's
# state is not the mount's state; the volume is the success criterion.
wait_cloud_mount_attached() {
  local name="$1" mount_point="$2" target="$3" sudo_prefix="$4"

  [ -n "$mount_point" ] || return 0
  # WHY single-sourced: this services.json field is the only attach budget, so
  # a policy change reaches both the wait and its messages.
  local attach_budget
  if ! attach_budget=$(jq -er '."cloud-drive".lifecycle.mountAttachTimeoutSeconds' "$SERVICES_JSON"); then
    error "$name — services.json cloud-drive.lifecycle.mountAttachTimeoutSeconds is missing or invalid"
    return 1
  fi
  if svc_remount_until "$mount_point" "$target" "$sudo_prefix" "$attach_budget"; then
    say "$name — $mount_point is mounted"
    return 0
  fi
  error "$name: $mount_point did not attach within ${attach_budget}s; check 'nucleus-cloud status' and 'nucleus-svc logs $name'"
  return 1
}

# WHY: a stopped service that the platform brings back looks like a success, so
# the consequence is stated before the action and the remedy is named. The stop
# rule is declarative: services.json's onDemand is the only entry field that says
# a service is started explicitly by apply, vm or svc, which is what the schema
# documents. The start rule needs the runtime gate, which a pure helper must not
# probe, so the caller passes the verdict it read (true, false, or empty for
# unknown) and only an explicit false warns. Only the two types this CLI drives
# appear below: a Windows entry is served by svc.ps1, which owns its own table.
# svc_action_warning <action> <entry_json> [enabled]
svc_action_warning() {
  local action="$1" entry_json="$2" enabled="${3:-}"
  local svc_type
  svc_type=$(printf '%s' "$entry_json" | jq -r '.type // ""')

  case "$action" in
  stop)
    case "$svc_type" in
    macos-launchctl)
      if [ "$(printf '%s' "$entry_json" | jq -r '.onDemand // false')" = "true" ]; then
        return 0
      fi
      printf '%s' "launchd restarts a persistent job after a stop; use --disable to stop it for good"
      ;;
    esac
    ;;
  start)
    if [ "$enabled" = "false" ]; then
      printf '%s' "the service is not enabled, so it will not start on its own; use --enable to enable it"
    fi
    ;;
  esac
}

svc_action() {
  local action="$1"
  local name="$2"
  local entry_json="$3"
  local prefix_entry="${4:-}"

  local svc_type svc_id
  svc_type=$(echo "$entry_json" | jq -r '.type')
  svc_id=$(echo "$entry_json" | jq -r '.service // .taskPath // ""')

  case "$svc_type" in
  macos-launchctl)
    local scope
    scope=$(echo "$entry_json" | jq -r '.scope // "system"')
    local launchd_domain
    launchd_domain=$(echo "$entry_json" | jq -r '.launchdDomain // "gui"')
    # WHY: the system domain is implied by scope and carries no uid; launchdDomain
    # names only the per-user domain. Normalizing here keeps target, recover and
    # the bootstrap domain on the same domain.
    [ "$scope" = "system" ] && launchd_domain="system"
    local uid
    uid="${REAL_USER_UID:-$(id -u)}"
    local sudo_prefix=""
    [ "$scope" = "system" ] && sudo_prefix="sudo"
    local target
    target=$(supervisor_resolve_target "$scope" "$launchd_domain" "$svc_id")

    local cloud_mount=""
    cloud_mount="$(cloud_mount_point "$prefix_entry" "$svc_id")"

    local plist=""
    if [ "$scope" = "system" ]; then
      plist="/Library/LaunchDaemons/$svc_id.plist"
    else
      plist="$HOME/Library/LaunchAgents/$svc_id.plist"
    fi

    case "$action" in
    status) svc_status "$name" "$entry_json" ;;
    start)
      local _start_enabled="" _start_warning=""
      case "$(launchctl_service_enabled "$(launchctl_bootstrap_domain "$launchd_domain" "$uid")" "$svc_id" "$sudo_prefix")" in
      enabled) _start_enabled=true ;;
      disabled) _start_enabled=false ;;
      esac
      _start_warning=$(svc_action_warning start "$entry_json" "$_start_enabled")
      [ -z "$_start_warning" ] || warn "$_start_warning"
      cleanup_service_ports "$entry_json"
      recover_launchctl_service "$launchd_domain" "$svc_id" "$sudo_prefix" "$uid" || {
        # WHY: a loaded job only needs starting and an unloaded one loading again;
        # either failure is reported with launchctl's own output.
        local start_out="" start_domain=""
        start_domain="$(launchctl_bootstrap_domain "$launchd_domain" "$uid")"
        if launchctl_job_loaded "$target" "$sudo_prefix"; then
          $sudo_prefix launchctl enable "$target" >/dev/null 2>&1
          if ! start_out=$($sudo_prefix launchctl start "$svc_id" 2>&1); then
            error "$name — launchctl start failed: $start_out"
            return 1
          fi
        elif ! start_out=$(launchctl_bootstrap_plist "$start_domain" "$plist" "$target" "$sudo_prefix"); then
          error "$name — launchctl bootstrap failed: $start_out"
          return 1
        fi
      }
      if [ -n "$cloud_mount" ]; then
        wait_cloud_mount_attached "$name" "$cloud_mount" "$target" "$sudo_prefix" || return 1
      else
        poll_service_ready "$name" "$entry_json" >/dev/null || {
          local _diag
          _diag=$(service_diagnostic "$entry_json") || _diag="unreadable"
          warn "$name — started but not running ($_diag); check 'nucleus-svc logs $name'"
          return 1
        }
      fi
      ;;
    stop)
      local _stop_warning=""
      # WHY: the warning says the stop will be undone, which --disable makes false,
      # so a run that already applies the remedy stays quiet.
      if [ "$stop_disable" != true ]; then
        _stop_warning=$(svc_action_warning stop "$entry_json")
        [ -z "$_stop_warning" ] || warn "$_stop_warning"
      fi
      local stop_rc=0
      $sudo_prefix launchctl kill SIGTERM "$target" >/dev/null 2>&1 || stop_rc=$?
      if ! wait_cloud_mount_released "$name" "$cloud_mount"; then
        return 1
      fi
      return "$stop_rc"
      ;;
    restart)
      cleanup_service_ports "$entry_json"
      # WHY: release the volume before anything reloads the agent, or the reload
      # destroys the new mount as a duplicate.
      if [ -n "$cloud_mount" ]; then
        # check-suppress:suppression_doc: the agent may already be stopped; kill on an absent job must not abort the reload.
        $sudo_prefix launchctl kill SIGTERM "$target" >/dev/null 2>&1 || true
        if ! wait_cloud_mount_released "$name" "$cloud_mount"; then
          return 1
        fi
      fi
      recover_launchctl_service "$launchd_domain" "$svc_id" "$sudo_prefix" "$uid" || {
        # check-suppress:suppression_doc: service may not be loaded; kill on an absent service exits 1.
        $sudo_prefix launchctl kill SIGTERM "$target" >/dev/null 2>&1 || true
        for _i in 1 2 3 4 5; do
          $sudo_prefix launchctl print "$target" 2>/dev/null |
            grep -q "state = running" || break
          sleep 1
        done
        if ! launchctl_bootout_wait "$target" "$sudo_prefix"; then
          error "$name — launchctl bootout did not unload $target; service not reloaded"
          return 1
        fi
        local reload_out="" reload_domain=""
        reload_domain="$(launchctl_bootstrap_domain "$launchd_domain" "$uid")"
        if ! reload_out=$(launchctl_bootstrap_plist "$reload_domain" "$plist" "$target" "$sudo_prefix"); then
          error "$name — launchctl bootstrap failed: $reload_out"
          return 1
        fi
        for _j in 1 2 3 4; do
          $sudo_prefix launchctl print "$target" 2>/dev/null |
            grep -q "state = running" && break
          sleep 0.5
        done
        if ! $sudo_prefix launchctl print "$target" 2>/dev/null |
          grep -q "state = running"; then
          # check-suppress:suppression_doc: the job is loaded but may be disabled; enable on an enabled job exits 1.
          $sudo_prefix launchctl enable "$target" >/dev/null 2>&1 || true
          # WHY: a reload that left the service loaded but not running is not a
          # warning: the poll below reports the diagnostic and the status.
          $sudo_prefix launchctl start "$svc_id" >/dev/null 2>&1 ||
            error "$name — restart: failed to start service after reload"
        fi
      }
      if [ -n "$cloud_mount" ]; then
        wait_cloud_mount_attached "$name" "$cloud_mount" "$target" "$sudo_prefix" || return 1
      else
        poll_service_ready "$name" "$entry_json" >/dev/null || {
          local _diag
          _diag=$(service_diagnostic "$entry_json") || _diag="unreadable"
          warn "$name — restarted but not running ($_diag); check 'nucleus-svc logs $name'"
          return 1
        }
      fi
      ;;
    enable)
      local _out=""
      if ! _out=$(launchctl_service_enable "$target" "$sudo_prefix"); then
        error "$name — launchctl enable failed: $_out"
        return 1
      fi
      say "$name — enabled"
      ;;
    disable)
      local _out=""
      if ! _out=$(launchctl_service_disable "$target" "$sudo_prefix"); then
        error "$name — launchctl disable failed: $_out"
        return 1
      fi
      say "$name — disabled and unloaded"
      ;;
    esac
    ;;
  nixos-systemctl)
    local scope_flag=""
    [ "$(echo "$entry_json" | jq -r '.scope // "system"')" = "user" ] && scope_flag="--user"

    case "$action" in
    status) svc_status "$name" "$entry_json" ;;
    start)
      local _start_enabled="" _start_warning="" _is_enabled=""
      # check-suppress:suppression_doc: a unit that is not enabled is the question being asked; is-enabled exits 1 for it.
      _is_enabled=$(systemctl $scope_flag is-enabled "$svc_id" 2>/dev/null || true)
      # WHY: only the exact disabled verdict has --enable as an actionable remedy;
      # static and generated units are not enabled but cannot be enabled.
      case "$_is_enabled" in
      disabled) _start_enabled=false ;;
      esac
      _start_warning=$(svc_action_warning start "$entry_json" "$_start_enabled")
      [ -z "$_start_warning" ] || warn "$_start_warning"
      cleanup_service_ports "$entry_json"
      systemctl $scope_flag start "$svc_id" >/dev/null 2>&1
      poll_service_ready "$name" "$entry_json" >/dev/null || {
        local _diag
        _diag=$(service_diagnostic "$entry_json") || _diag="unreadable"
        warn "$name — started but not running ($_diag); check 'nucleus-svc logs $name'"
        return 1
      }
      ;;
    stop)
      local _stop_warning=""
      if [ "$stop_disable" != true ]; then
        _stop_warning=$(svc_action_warning stop "$entry_json")
        [ -z "$_stop_warning" ] || warn "$_stop_warning"
      fi
      systemctl $scope_flag stop "$svc_id" >/dev/null 2>&1
      ;;
    restart)
      cleanup_service_ports "$entry_json"
      systemctl $scope_flag restart "$svc_id" >/dev/null 2>&1
      poll_service_ready "$name" "$entry_json" >/dev/null || {
        local _diag
        _diag=$(service_diagnostic "$entry_json") || _diag="unreadable"
        warn "$name — restarted but not running ($_diag); check 'nucleus-svc logs $name'"
        return 1
      }
      ;;
    enable) systemctl $scope_flag enable "$svc_id" >/dev/null 2>&1 ;;
    disable) systemctl $scope_flag disable "$svc_id" >/dev/null 2>&1 ;;
    esac
    ;;
  *)
    printf '{"error":"unsupported service type: %s"}' "$svc_type"
    return 1
    ;;
  esac
}

# WHY: system-domain entries are skipped without passwordless sudo so the table
# never shows misleading "inactive" rows for unqueryable services.
# WHY: the row's columns are fixed-width service-manager state and the remedy is
# too long for one, so a blocked instance is reported under its row instead of
# widening the table for every service.
print_blocked_note() {
  local _info _class _remedy
  _info="$(printf '%s' "$1" | jq -r 'if .blocked then "\(.blocked)\t\(.blockedRemedy // "")" else "" end')"
  [ -n "$_info" ] || return 0
  IFS=$'\t' read -r _class _remedy <<<"$_info"
  printf '%-20s %s\n' "" "blocked ($_class): $_remedy"
}

do_list() {
  local registry
  registry=$(read_registry)
  local entries
  entries=$(resolve_service_names "$registry" "${service_names[@]}")

  local has_error=false
  if [ "$json_output" = true ]; then
    local entries_json=""
    while IFS=$'\t' read -r key display svc_json instance row_class; do
      if echo "$key" | grep -q '^ERROR:'; then
        has_error=true
        continue
      fi
      local _d_entry_domain
      _d_entry_domain=$(echo "$svc_json" | jq -r '.scope // "system"')
      if [ "$domain_filter" = "user" ] && [ "$_d_entry_domain" != "user" ]; then continue; fi
      if [ "$domain_filter" = "system" ] && [ "$_d_entry_domain" != "system" ]; then continue; fi
      if [ "$domain_filter" = "all" ] && [ "$_d_entry_domain" = "system" ] && [ "$EUID" -ne 0 ] && ! $SUDO_BIN_AVAILABLE; then
        error "system-domain operations require sudo; run as root or with sudo"
        exit 1
      fi
      local status_json pair_json
      if [ "$row_class" = "live" ]; then
        local crash_status liveness
        status_json=$(svc_status "$instance" "$svc_json") || status_json='{"status":"unknown","running":false,"enabled":null,"pid":null,"state":null,"exitCode":null,"blocked":null,"blockedRemedy":null}'
        # check-suppress:suppression_doc: probe failure must not abort listing; health state is best-effort.
        crash_status=$(svc_health_status "$instance" 2>/dev/null) || crash_status="unknown" # check-suppress:suppression_doc: crash-loop health probe is best-effort for listing resilience.
        # check-suppress:suppression_doc: probe failure must not abort listing; unknown is safer than a confident false negative.
        liveness=$(svc_liveness "$registry" "$key" "$row_class" 2>/dev/null) || liveness="unknown" # check-suppress:suppression_doc: probe failure must not abort listing.
        # check-suppress:suppression_doc: jq shaping is best-effort; fall back to typed unknown row.
        status_json=$(printf '%s' "$status_json" | jq --arg cs "$crash_status" --arg lv "$liveness" '. + {crashLoop: $cs, liveness: $lv}' 2>/dev/null) ||
          status_json=$(jq -cn --arg cs "$crash_status" --arg lv "$liveness" '{"status":"unknown","running":false,"enabled":null,"pid":null,"state":null,"exitCode":null,"blocked":null,"blockedRemedy":null,"crashLoop":$cs,"liveness":$lv}')
      else
        status_json=$(placeholder_status_json "$row_class")
      fi
      pair_json=$(jq -cn --arg k "$instance" --argjson v "$status_json" '{key:$k, value:$v}')
      if [ -n "$entries_json" ]; then
        entries_json="$entries_json
$pair_json"
      else
        entries_json="$pair_json"
      fi
    done <<<"$entries"
    printf '%s\n' "$entries_json" | jq -c -s 'reduce .[] as $i ({}; .[$i.key] = $i.value) | {version: 1, services: .}'
  else
    printf '%-20s %-24s %-10s %-8s %-10s %-10s %s\n' "ID" "Name" "Status" "Running" "PID" "CrashLoop" "Liveness"
    printf '%.0s-' {1..102}
    printf '\n'
    while IFS=$'\t' read -r key display svc_json instance row_class; do
      if echo "$key" | grep -q '^ERROR:'; then
        local err_name="${key#ERROR:}"
        printf '%-20s %-24s %-10s %-8s %-10s %-10s %s\n' "$err_name" "" "n/a" "-" "-" "-" "n/a"
        has_error=true
        continue
      fi
      local _d_entry_domain
      _d_entry_domain=$(echo "$svc_json" | jq -r '.scope // "system"')
      if [ "$domain_filter" = "user" ] && [ "$_d_entry_domain" != "user" ]; then continue; fi
      if [ "$domain_filter" = "system" ] && [ "$_d_entry_domain" != "system" ]; then continue; fi
      if [ "$domain_filter" = "all" ] && [ "$_d_entry_domain" = "system" ] && [ "$EUID" -ne 0 ] && ! $SUDO_BIN_AVAILABLE; then
        error "system-domain operations require sudo; run as root or with sudo"
        exit 1
      fi
      if [ "$row_class" != "live" ]; then
        local ph_status
        ph_status=$(placeholder_status_json "$row_class" | jq -r '.status')
        printf '%-20s %-24s %-10s %-8s %-10s %-10s %s\n' "$instance" "$display" "$ph_status" "-" "-" "-" "n/a"
        continue
      fi
      local status_json
      status_json=$(svc_status "$instance" "$svc_json") || status_json='{"status":"unknown","running":false,"enabled":null,"pid":null,"state":null,"exitCode":null,"blocked":null,"blockedRemedy":null}'
      local status running pid exit_code
      status=$(echo "$status_json" | jq -r '.status // "unknown"' 2>/dev/null || echo "unknown") # check-suppress:suppression_doc: JSON field extraction is best-effort; fall back to unknown display.
      running=$(echo "$status_json" | jq -r '.running // "false"' 2>/dev/null || echo "false")   # check-suppress:suppression_doc: JSON field extraction is best-effort; fall back to unknown display.
      pid=$(echo "$status_json" | jq -r '.pid // "-"' 2>/dev/null || echo "-")                   # check-suppress:suppression_doc: JSON field extraction is best-effort; fall back to unknown display.
      exit_code=$(echo "$status_json" | jq -r '.exitCode // ""' 2>/dev/null || echo "")          # check-suppress:suppression_doc: JSON field extraction is best-effort; fall back to unknown display.
      if [ -n "$exit_code" ] && [ "$exit_code" != "null" ]; then
        local exit_display="exit $exit_code"
        pid="$exit_display"
      fi
      local crash_status liveness
      # check-suppress:suppression_doc: probe failure must not abort listing; health state is best-effort.
      crash_status=$(svc_health_status "$instance" 2>/dev/null) || crash_status="unknown" # check-suppress:suppression_doc: crash-loop health probe is best-effort for listing resilience.
      # check-suppress:suppression_doc: probe failure must not abort listing; unknown is safer than a confident false negative.
      liveness=$(svc_liveness "$registry" "$key" "$row_class" 2>/dev/null) || liveness="unknown" # check-suppress:suppression_doc: probe failure must not abort listing.
      printf '%-20s %-24s %-10s %-8s %-10s %-10s %s\n' "$instance" "$display" "$status" "$running" "$pid" "$crash_status" "$liveness"
      print_blocked_note "$status_json"
    done <<<"$entries"
    if [ -n "$domain_filter_warning" ]; then
      printf '\n'
      warn "$domain_filter_warning"
    fi
  fi
  "$has_error" && return 1 || return 0
}

# WHY: reuses do_list for --json so the JSON shape lives in one place.
do_status() {
  local registry
  registry=$(read_registry)
  local entries
  entries=$(resolve_service_names "$registry" "${service_names[@]}")

  if [ "$json_output" = true ]; then
    do_list
    return
  fi

  local any_error=false
  while IFS=$'\t' read -r key display svc_json instance row_class; do
    if echo "$key" | grep -q '^ERROR:'; then
      local err_name="${key#ERROR:}"
      warn "$err_name — $(echo "$svc_json" | jq -r '.error')"
      any_error=true
      continue
    fi
    local _d_entry_domain
    _d_entry_domain=$(echo "$svc_json" | jq -r '.scope // "system"')
    if [ "$domain_filter" = "user" ] && [ "$_d_entry_domain" != "user" ]; then continue; fi
    if [ "$domain_filter" = "system" ] && [ "$_d_entry_domain" != "system" ]; then continue; fi
    if [ "$domain_filter" = "all" ] && [ "$_d_entry_domain" = "system" ] && [ "$EUID" -ne 0 ] && ! $SUDO_BIN_AVAILABLE; then
      error "system-domain operations require sudo; run as root or with sudo"
      exit 1
    fi
    if [ "$row_class" != "live" ]; then
      local ph_status
      ph_status=$(placeholder_status_json "$row_class" | jq -r '.status')
      printf '%-20s %-24s %-10s %-8s %-10s %-10s %s\n' "$instance" "$display" "$ph_status" "-" "-" "-" "n/a"
      continue
    fi
    local status_json
    status_json=$(svc_status "$instance" "$svc_json") || status_json='{"status":"unknown","running":false,"enabled":null,"pid":null,"state":null,"exitCode":null,"blocked":null,"blockedRemedy":null}'
    local status running pid exit_code
    status=$(echo "$status_json" | jq -r '.status // "unknown"' 2>/dev/null || echo "unknown") # check-suppress:suppression_doc: JSON field extraction is best-effort; fall back to unknown display.
    running=$(echo "$status_json" | jq -r '.running // "false"' 2>/dev/null || echo "false")   # check-suppress:suppression_doc: JSON field extraction is best-effort; fall back to unknown display.
    pid=$(echo "$status_json" | jq -r '.pid // "-"' 2>/dev/null || echo "-")                   # check-suppress:suppression_doc: JSON field extraction is best-effort; fall back to unknown display.
    exit_code=$(echo "$status_json" | jq -r '.exitCode // ""' 2>/dev/null || echo "")          # check-suppress:suppression_doc: JSON field extraction is best-effort; fall back to unknown display.
    if [ -n "$exit_code" ] && [ "$exit_code" != "null" ]; then
      local exit_display="exit $exit_code"
      pid="$exit_display"
    fi
    local crash_status liveness
    # check-suppress:suppression_doc: probe failure must not abort listing; health state is best-effort.
    crash_status=$(svc_health_status "$instance" 2>/dev/null) || crash_status="unknown" # check-suppress:suppression_doc: crash-loop health probe is best-effort for listing resilience.
    # check-suppress:suppression_doc: probe failure must not abort listing; unknown is safer than a confident false negative.
    liveness=$(svc_liveness "$registry" "$key" "$row_class" 2>/dev/null) || liveness="unknown" # check-suppress:suppression_doc: probe failure must not abort listing.
    printf '%-20s %-24s %-10s %-8s %-10s %-10s %s\n' "$instance" "$display" "$status" "$running" "$pid" "$crash_status" "$liveness"
    print_blocked_note "$status_json"
  done <<<"$entries"
  "$any_error" && return 1 || return 0
}

# WHY: actions resolve through the same expansion as list/status, so a
# prefix-match key acts on every live instance and a printed id is always a
# valid argument; an unresolvable name is the only "not found" outcome.
do_action() {
  if [ "${#service_names[@]}" -eq 0 ]; then
    error "missing service name for $action"
  fi
  local registry
  registry=$(read_registry)
  local entries
  entries=$(resolve_service_names "$registry" "${service_names[@]}")

  local overall_exit=0
  while IFS=$'\t' read -r key display svc_json instance row_class; do
    if [ "$row_class" = "error" ]; then
      warn "$instance — $(printf '%s' "$svc_json" | jq -r '.error')"
      overall_exit=1
      continue
    fi

    if [ "$row_class" = "pseudo" ]; then
      error "$key — no instances found (prefix '$(printf '%s' "$svc_json" | jq -r '.service // ""')')"
      overall_exit=1
      continue
    fi

    local _d_domain
    _d_domain=$(printf '%s' "$svc_json" | jq -r '.scope // "system"')
    if [ "$_d_domain" = "system" ] && [ "$EUID" -ne 0 ] && ! $SUDO_BIN_AVAILABLE; then
      error "$instance — system-domain operations require sudo; run as root or with sudo"
      overall_exit=1
      continue
    fi

    # Prefix-match entries declare the instance-id prefix and therefore the
    # cloud drive each instance mounts; an ordinary service has no prefix entry.
    local _d_prefix_entry=""
    if [ "$(printf '%s' "$registry" | jq -r --arg k "$key" '.[$k].hostEntry.prefixMatch // false')" = "true" ]; then
      _d_prefix_entry="$(printf '%s' "$registry" | jq -c --arg k "$key" '.[$k].hostEntry')"
    fi

    if [ "$action" = "unblock" ]; then
      if [ "$row_class" = "live" ] || [ "$row_class" = "configured" ]; then
        svc_health_clear "$instance" || true # check-suppress:suppression_doc: clearing an absent or malformed record is not a fatal action failure.
        say "unblocked $instance"
      fi
      continue
    fi

    if [ "$row_class" = "configured" ]; then
      if row_is_named "$instance"; then
        error "$instance — configured but not loaded (run 'nucleus-apply', or start it with the service manager)"
        overall_exit=1
      else
        warn "$instance — configured but not loaded"
      fi
      continue
    fi

    # WHY: --unblock clears blocked/restart state before the service action so a
    # crash-looped instance can start cleanly.
    if { [ "$action" = "start" ] || [ "$action" = "restart" ]; } && [ "$action_unblock" = true ]; then
      svc_health_clear "$instance" || true # check-suppress:suppression_doc: clearing an absent or malformed record must not block start/restart.
    fi

    # WHY: --enable runs before the start because a disabled macOS job cannot be
    # bootstrapped, and a failed enable leaves the start to fail with a misleading
    # launchctl error. --disable runs after the stop, and runs even when the stop
    # reported a failure, because the disable is the operation that makes the
    # stop stick.
    local _d_enable_ok=true
    if [ "$action" = "start" ] && [ "$start_enable" = true ]; then
      if ! svc_action enable "$instance" "$svc_json" "$_d_prefix_entry"; then
        warn "$instance — enable before start failed"
        _d_enable_ok=false
        overall_exit=1
      fi
    fi

    if [ "$_d_enable_ok" = true ] && ! svc_action "$action" "$instance" "$svc_json" "$_d_prefix_entry"; then
      warn "$instance — action $action failed"
      overall_exit=1
    fi

    if [ "$action" = "stop" ] && [ "$stop_disable" = true ]; then
      if ! svc_action disable "$instance" "$svc_json" "$_d_prefix_entry"; then
        warn "$instance — disable after stop failed"
        overall_exit=1
      fi
    fi
    if "$verbose_mode" && { [ "$action" = "start" ] || [ "$action" = "restart" ]; }; then
      local _v_status
      _v_status=$(svc_status "$instance" "$svc_json")
      local _v_running _v_pid
      _v_running=$(printf '%s' "$_v_status" | jq -r '.running')
      _v_pid=$(printf '%s' "$_v_status" | jq -r '.pid // "-"')
      if [ "$_v_running" = "true" ]; then
        say "$action $instance → active (pid $_v_pid)"
      fi
    fi
  done <<<"$entries"
  return "$overall_exit"
}

# WHY: verify is the health gate: its exit code alone must be enough for
# cron/CI wrappers to alert, so it returns non-zero on any inactive service.
do_verify() {
  local registry
  registry=$(read_registry)
  local entries
  entries=$(resolve_service_names "$registry" "${service_names[@]}")
  local any_inactive=false
  local changed=0 unchanged=0

  while IFS=$'\t' read -r key display svc_json instance row_class; do
    if [ "$row_class" = "error" ]; then
      warn "$instance — $(echo "$svc_json" | jq -r '.error')"
      any_inactive=true
      changed=$((changed + 1))
      continue
    fi
    if [ "$row_class" = "pseudo" ]; then
      notice "$instance — no instances found (prefix '$(echo "$svc_json" | jq -r '.service // ""')'); nothing to verify"
      continue
    fi
    if [ "$row_class" = "configured" ]; then
      any_inactive=true
      changed=$((changed + 1))
      warn "$instance — configured but not loaded (run 'nucleus-apply', or start it with the service manager)"
      continue
    fi
    local _d_domain
    _d_domain=$(echo "$svc_json" | jq -r '.scope // "system"')
    if [ "$_d_domain" = "system" ] && [ "$EUID" -ne 0 ] && ! $SUDO_BIN_AVAILABLE; then
      error "$instance — system-domain operations require sudo; run as root or with sudo"
      any_inactive=true
      changed=$((changed + 1))
      continue
    fi
    local status_json
    # check-suppress:suppression_doc: probe failure must not abort verify; report inactive with an unreadable diagnostic.
    status_json=$(svc_status "$instance" "$svc_json") || status_json='{"status":"unknown","running":false,"enabled":null,"pid":null,"state":null,"exitCode":null,"blocked":null,"blockedRemedy":null}'
    local running
    running=$(printf '%s' "$status_json" | jq -r '.running // "false"' 2>/dev/null) || running="false" # check-suppress:suppression_doc: malformed status JSON must not abort verify.
    if [ "$running" != "true" ]; then
      any_inactive=true
      changed=$((changed + 1))
      local diag
      diag=$(service_diagnostic "$svc_json") || diag="unreadable"
      warn "$instance — inactive ($diag); check 'nucleus-svc logs $instance'"
    else
      unchanged=$((unchanged + 1))
    fi
  done <<<"$entries"

  # WHY: only rows whose state needs correction count as changed; pseudo rows
  #   are not instances, so neither counter can claim a state they never had.
  say "verify summary: $changed changed, $unchanged unchanged"
  if $any_inactive; then
    return 1
  fi
  say "all services active"
}

# WHY: endpoints are host-independent (the same host:port on every host), so
# filtering by host would hide valid data.
do_endpoint() {
  local registry svc_name endpoint_name list_names=false
  registry=$(read_registry)

  # endpoint --list-endpoints <service> OR endpoint <service> --list-endpoints
  if [ "${service_names[0]:-}" = "--list-endpoints" ]; then
    list_names=true
    svc_name="${service_names[1]:-}"
    endpoint_name=""
  elif [ "${service_names[1]:-}" = "--list-endpoints" ]; then
    list_names=true
    svc_name="${service_names[0]:-}"
    endpoint_name=""
  else
    svc_name="${service_names[0]:-}"
    endpoint_name="${service_names[1]:-}"
  fi

  if [ -z "$svc_name" ]; then
    error "missing service name for endpoint"
  fi

  local svc_json
  svc_json=$(printf '%s' "$registry" | jq -c --arg svc "$svc_name" '.[$svc] // empty')
  if [ -z "$svc_json" ] || [ "$svc_json" = "null" ]; then
    error "unknown service: $svc_name"
  fi

  local network
  network=$(printf '%s' "$svc_json" | jq -c '.network // empty')
  if [ -z "$network" ] || [ "$network" = "null" ] || [ "$network" = "{}" ]; then
    error "$svc_name — no network endpoints defined"
  fi

  if [ "$list_names" = true ]; then
    printf '%s' "$network" | jq -r 'keys[]'
    return 0
  fi

  if [ -n "$endpoint_name" ]; then
    local ep
    ep=$(echo "$network" | jq -c --arg ep "$endpoint_name" '.[$ep] // empty')
    if [ -z "$ep" ] || [ "$ep" = "null" ]; then
      error "$svc_name — endpoint \"$endpoint_name\" not found"
    fi
    printf '%s
' "$ep" | jq '.'
    return 0
  fi

  printf '%s
' "$network" | jq '.'
}

# WHY: sorting keeps logs/log-paths output deterministic, and the $ prefix
# marks registry metadata entries that are not real services.
get_host_services() {
  jq -r --arg host "$HOST" '
    to_entries[]
    | select(.key | startswith("$") | not)
    | select(.value.hosts[$host] != null)
    | .key
  ' "$SERVICES_JSON" | sort
}

# WHY: host-specific logging config overrides the top-level default so
# hosts can differ without duplicating the whole logging block.
get_capture() {
  local svc="$1"
  jq -r --arg svc "$svc" --arg host "$HOST" '
    (.[$svc].hosts[$host].logging.capture // .[$svc].logging.capture // "all")
  ' "$SERVICES_JSON"
}

# WHY: NixOS services are queried via their systemd unit; the mapping lives
# in services.json so the CLI never guesses unit names.
get_unit() {
  local svc="$1"
  jq -r --arg svc "$svc" '
    (.[$svc].hosts.NixOS.service // "")
  ' "$SERVICES_JSON"
}

# WHY: an instance id only exists at runtime, so a prefix-match row's
# directories come from the host entry's <instance> templates, while
# service-wide dirs stay keyed by the registry entry.
service_log_dirs() {
  local svc="$1" instance="${2:-}"
  local log_root system_root subdir

  log_root="$(nucleus_log_dir)"
  system_root="$(nucleus_system_log_dir)"

  while IFS= read -r subdir; do
    [ -n "$subdir" ] && printf '%s\n' "$log_root/$subdir"
  done <<<"$(jq -r --arg svc "$svc" '.[$svc].logging.dirs.user[]? // empty' "$SERVICES_JSON")"

  while IFS= read -r subdir; do
    [ -n "$subdir" ] && printf '%s\n' "$system_root/$subdir"
  done <<<"$(jq -r --arg svc "$svc" '.[$svc].logging.dirs.system[]? // empty' "$SERVICES_JSON")"

  if [ -n "$instance" ]; then
    local host_entry
    host_entry=$(jq -c --arg svc "$svc" --arg host "$HOST" '.[$svc].hosts[$host] // empty' "$SERVICES_JSON")
    [ -n "$host_entry" ] || return 0
    svc_instance_log_dirs "$host_entry" "$log_root" "$system_root" "$instance"
  fi
}

# WHY: logging.dirs declares every subdirectory a service writes to (e.g.
# jellyfin-app for application logs separate from launchd capture).
service_log_files() {
  local svc="$1" instance="${2:-}"
  local d

  while IFS= read -r d; do
    if [ -d "$d" ]; then
      find "$d" -name '*.log' -type f 2>/dev/null
    fi
  done < <(service_log_dirs "$svc" "$instance")
}

# WHY: a prefix-match instance IS its unit (cloud-mount-iCloud.service); the
# registry only declares the prefix, so looking the instance up would miss.
service_unit() {
  local svc="$1" instance="${2:-}"

  if [ -n "$instance" ]; then
    printf '%s\n' "$instance"
  else
    get_unit "$svc"
  fi
}

# WHY: distinguishes "no logs yet" from "no logs configured" so the logs
# listing can annotate services that simply have never written anything.
service_has_logs() {
  local svc="$1" instance="${2:-}"
  if [ -n "$(service_log_files "$svc" "$instance")" ]; then
    return 0
  fi
  if [ "$HOST" = "NixOS" ]; then
    local unit
    unit="$(service_unit "$svc" "$instance")"
    if [ -n "$unit" ] && command -v journalctl >/dev/null 2>&1; then
      journalctl -u "$unit" -n 1 --quiet --no-pager >/dev/null 2>&1 && return 0
    fi
  fi
  return 1
}

# WHY: an array passes multiple files to tail without unquoted-word splitting,
# and sanitizing strips secrets/timestamps unless raw output is requested.
show_file_logs() {
  local svc="$1" lines="$2" raw="$3" instance="${4:-}"
  local files
  files="$(service_log_files "$svc" "$instance")"
  [ -z "$files" ] && return 1
  local sanitize_cmd="log_sanitize"
  "$raw" && sanitize_cmd="cat"
  local -a files_arr=()
  while IFS= read -r _file; do
    files_arr+=("$_file")
  done <<<"$files"
  tail -n "$lines" "${files_arr[@]}" | "$sanitize_cmd"
}

# WHY: journald is the authoritative log store on NixOS; --since is carried
# as a single array element so the timestamp stays atomic.
show_journald_logs() {
  local svc="$1" lines="$2" raw="$3" since="$4" instance="${5:-}"
  local unit
  unit="$(service_unit "$svc" "$instance")"
  [ -z "$unit" ] && return 1
  local since_arg=()
  [ -n "$since" ] && since_arg=(--since "$since")
  local sanitize_cmd="log_sanitize"
  "$raw" && sanitize_cmd="cat"
  journalctl -u "$unit" -n "$lines" --no-pager -o cat "${since_arg[@]}" | "$sanitize_cmd"
}

# WHY: logs parses its own value-bearing flags out of service_names because
# the main parser treats everything after the action as plain service names.
do_logs() {
  local lines=10 since="" raw=false
  local parsed_args=()
  while [ "${#service_names[@]}" -gt 0 ]; do
    case "${service_names[0]}" in
    -n | --lines)
      lines="${service_names[1]}"
      service_names=("${service_names[@]:2}")
      ;;
    --since)
      since="${service_names[1]}"
      service_names=("${service_names[@]:2}")
      ;;
    --raw)
      raw=true
      service_names=("${service_names[@]:1}")
      ;;
    --)
      service_names=("${service_names[@]:1}")
      break
      ;;
    -*)
      error "logs: unknown option '${service_names[0]}'"
      exit 1
      ;;
    *)
      parsed_args+=("${service_names[0]}")
      service_names=("${service_names[@]:1}")
      ;;
    esac
  done
  service_names=("${parsed_args[@]}")

  local registry entries
  registry=$(read_registry)
  entries=$(resolve_service_names "$registry" "${service_names[@]}")

  if [ "${#service_names[@]}" -eq 0 ]; then
    if $json_output; then
      local ids=""
      while IFS=$'\t' read -r key display svc_json instance row_class; do
        ids="$ids$instance"$'\n'
      done <<<"$entries"
      printf '%s' "$ids" | jq -n -R -c '[inputs | select(length > 0)]'
    else
      printf 'Available services:\n\n'
      while IFS=$'\t' read -r key display svc_json instance row_class; do
        # WHY: log helpers want an instance id or empty for a whole-service row.
        local capture instance_qualifier="" marker=""
        capture="$(get_capture "$key")"
        if [ "$instance" != "$key" ]; then instance_qualifier="$instance"; fi
        if [ "$row_class" = "pseudo" ]; then
          marker='  (no instances)'
        elif ! service_has_logs "$key" "$instance_qualifier"; then
          marker='  (no logs yet)'
        fi
        printf '  %-30s capture=%-7s%s\n' "$instance" "$capture" "$marker"
      done <<<"$entries"
    fi
    return
  fi

  while IFS=$'\t' read -r key display svc_json instance row_class; do
    local instance_qualifier=""
    if [ "$instance" != "$key" ]; then instance_qualifier="$instance"; fi

    if [ "$row_class" = "error" ]; then
      error "logs: $instance — $(printf '%s' "$svc_json" | jq -r '.error')"
      exit 1
    fi
    if [ "$row_class" = "pseudo" ]; then
      warn "$instance — no instances found (prefix '$(printf '%s' "$svc_json" | jq -r '.service // ""')')"
      continue
    fi

    case "$HOST" in
    MacBook)
      if ! show_file_logs "$key" "$lines" "$raw" "$instance_qualifier"; then
        if [ "$row_class" = "configured" ]; then
          warn "$instance — no log files found (configured but not loaded)"
        else
          warn "$instance — no log files found"
        fi
      fi
      ;;
    NixOS)
      local unit
      unit="$(service_unit "$key" "$instance_qualifier")"
      if [ -n "$unit" ] && command -v journalctl >/dev/null 2>&1; then
        if ! show_journald_logs "$key" "$lines" "$raw" "$since" "$instance_qualifier"; then
          if [ "$row_class" = "configured" ]; then
            warn "$instance — no journald logs (configured but not loaded)"
          else
            warn "$instance — no journald logs"
          fi
        fi
      elif [ "$row_class" = "configured" ]; then
        warn "$instance — no journald logs (configured but not loaded)"
      elif ! show_file_logs "$key" "$lines" "$raw" "$instance_qualifier"; then
        warn "$instance — no log files found"
      fi
      ;;
    esac
  done <<<"$entries"
}

# WHY: printing paths (not content) lets users open logs in their preferred tool
# and keeps this action side-effect free. Instance rows resolve to their own
# per-instance directories so the paths match what the service writes.
do_log_paths() {
  local registry entries
  registry=$(read_registry)
  entries=$(resolve_service_names "$registry" "${service_names[@]}")

  while IFS=$'\t' read -r key display svc_json instance row_class; do
    local instance_qualifier=""
    if [ "$instance" != "$key" ]; then instance_qualifier="$instance"; fi
    if [ "$row_class" = "error" ]; then
      error "log-paths: $instance — $(printf '%s' "$svc_json" | jq -r '.error')"
      exit 1
    fi
    [ "$row_class" = "pseudo" ] && continue
    service_log_files "$key" "$instance_qualifier"
  done <<<"$entries"
}

# WHY: platform-specific values override top-level defaults per key; showing
# the merged result lets users predict rotation and retention behavior.
do_log_config() {
  local parsed_args=()
  while [ "${#service_names[@]}" -gt 0 ]; do
    case "${service_names[0]}" in
    --json)
      json_output=true
      service_names=("${service_names[@]:1}")
      ;;
    --)
      service_names=("${service_names[@]:1}")
      break
      ;;
    -*)
      error "log-config: unknown option '${service_names[0]}'"
      exit 1
      ;;
    *)
      parsed_args+=("${service_names[0]}")
      service_names=("${service_names[@]:1}")
      ;;
    esac
  done
  service_names=("${parsed_args[@]}")

  # Instance rows share their registry entry's logging configuration, so the
  # key list is de-duplicated: one config block per registry entry.
  local targets="" key
  local registry entries
  registry=$(read_registry)
  entries=$(resolve_service_names "$registry" "${service_names[@]}")
  while IFS=$'\t' read -r key display svc_json instance row_class; do
    if [ "$row_class" = "error" ]; then
      error "log-config: $instance — $(printf '%s' "$svc_json" | jq -r '.error')"
      exit 1
    fi
    case "$targets" in
    *"$key"$'\n') ;;
    *) targets="$targets$key"$'\n' ;;
    esac
  done <<<"$entries"

  while IFS= read -r svc; do
    [ -n "$svc" ] || continue
    local entry
    entry=$(jq -c --arg svc "$svc" --arg host "$HOST" '
      # First non-null candidate wins, else the fallback. `//` must not be used
      # for the boolean options: it also skips `false`, so an explicit host-level
      # false would silently fall through to the service value or the default.
      def firstSet($fallback): first((.[] | select(. != null)), $fallback);
      {
        capture: (.[$svc].hosts[$host].logging.capture // .[$svc].logging.capture // "all"),
        maxSize: (.[$svc].hosts[$host].logging.maxSize // .[$svc].logging.maxSize // 10000000), # bytes
        maxFiles: (.[$svc].hosts[$host].logging.maxFiles // .[$svc].logging.maxFiles // 4),
        compress: ([.[$svc].hosts[$host].logging.compress, .[$svc].logging.compress] | firstSet(true)),
        sanitize: ([.[$svc].hosts[$host].logging.sanitize, .[$svc].logging.sanitize] | firstSet(true)),
        level: (.[$svc].hosts[$host].logging.level // .[$svc].logging.level // null),
        eventLog: (.[$svc].hosts[$host].logging.eventLog // .[$svc].logging.eventLog // null)
      }
    ' "$SERVICES_JSON")
    if $json_output; then
      printf '%s\n' "$entry" | jq -c --argjson version 1 --arg svc "$svc" '{version: $version, ($svc): .}'
    else
      printf '%s:\n' "$svc"
      echo "$entry" | jq -r '
        to_entries[]
        | select(.value != null)
        | "  \(.key): \(.value)"
      '
    fi
  done <<<"$targets"
}

json_output=false
list_services=false
verbose_mode=false
stop_disable=false
start_enable=false
action_unblock=false
domain_filter=""
action=""
service_names=()
# Memoized user-registry mounts for prefix-match discovery (configured_mounts).
_configured_mounts=""
_configured_mounts_set=false

while [ "$#" -gt 0 ]; do
  case "$1" in
  -h | --help)
    usage
    exit 0
    ;;
  --list-services)
    list_services=true
    shift
    ;;
  --json)
    json_output=true
    shift
    ;;
  --verbose)
    verbose_mode=true
    shift
    ;;
  --user)
    domain_filter="user"
    shift
    ;;
  --system)
    domain_filter="system"
    shift
    ;;
  endpoint | logs | log-paths | log-config | verify)
    action="$1"
    shift
    service_names=("$@")
    break
    ;;
  list | status | start | stop | restart | enable | disable | unblock)
    action="$1"
    shift
    service_names=("$@")
    break
    ;;
  *)
    error "unsupported argument '$1'"
    usage >&2
    exit 1
    ;;
  esac
done

filtered_service_names=()
for arg in "${service_names[@]}"; do
  if [ "$arg" = "--json" ]; then
    json_output=true
  elif [ "$arg" = "--verbose" ]; then
    verbose_mode=true
  elif [ "$arg" = "--user" ]; then
    domain_filter="user"
  elif [ "$arg" = "--system" ]; then
    domain_filter="system"
  elif [ "$arg" = "--disable" ]; then
    stop_disable=true
  elif [ "$arg" = "--enable" ]; then
    start_enable=true
  elif [ "$arg" = "--unblock" ]; then
    action_unblock=true
  else
    filtered_service_names+=("$arg")
  fi
done
service_names=("${filtered_service_names[@]}")

# WHY: both orders parse (`stop caddy --disable` and `stop --disable caddy`), so
# the flag reaches the loop as a service name on one of them. Rejecting it on any
# other action keeps it from being dropped on the floor as an unknown service.
if [ "$stop_disable" = true ] && [ "$action" != "stop" ]; then
  error "--disable is only valid with stop"
  exit 1
fi
if [ "$start_enable" = true ] && [ "$action" != "start" ]; then
  error "--enable is only valid with start"
  exit 1
fi
if [ "$action_unblock" = true ] && [ "$action" != "start" ] && [ "$action" != "restart" ]; then
  error "--unblock is only valid with start and restart"
  exit 1
fi

: "${SVC_DOMAIN_FILTER:=all}"
case "$SVC_DOMAIN_FILTER" in
user | system | all) ;;
*)
  error "SVC_DOMAIN_FILTER=$SVC_DOMAIN_FILTER: must be user, system, or all"
  exit 1
  ;;
esac
domain_filter="${domain_filter:-$SVC_DOMAIN_FILTER}"

if [ "$domain_filter" = "system" ] && [ "$EUID" -ne 0 ] && ! $SUDO_BIN_AVAILABLE; then
  error "--system requires sudo; run as root or with sudo"
  exit 1
fi

domain_filter_warning=""
if [ "$domain_filter" = "user" ]; then
  domain_filter_warning="listing user-domain services only"
elif [ "$domain_filter" = "system" ]; then
  domain_filter_warning="listing system-domain services only"
elif [ "$domain_filter" = "all" ] && [ "$EUID" -ne 0 ] && ! $SUDO_BIN_AVAILABLE; then
  error "system-domain operations require sudo; run as root or with sudo"
fi

[ -z "$action" ] && {
  if [ "$list_services" = true ]; then
    if [ "$domain_filter" = "all" ]; then
      service_targets_for_host "$SERVICES_JSON" "$HOST"
      exit 0
    fi
    # WHY: scope filtering is display state, not target enumeration, so it runs
    # on the shared list instead of repeating the registry expansion here.
    registry="$(read_registry)"
    while IFS= read -r target; do
      [ -n "$target" ] || continue
      scope="$(printf '%s' "$registry" | jq -r --arg target "$target" '
        first(
          (.[$target].hostEntry.scope // empty),
          ([ .[] | .value.hostEntry as $entry
             | select($entry.prefixMatch == true)
             | select($target | startswith($entry.service))
             | $entry.scope ][0] // empty)
        ) // "system"
      ')"
      if [ "$scope" = "$domain_filter" ]; then
        printf '%s\n' "$target"
      fi
    done < <(service_targets_for_host "$SERVICES_JSON" "$HOST")
    exit 0
  fi
  error "missing action (list, status, start, stop, restart, enable, disable, unblock, verify, endpoint, logs, log-paths, log-config)"
  usage >&2
  exit 1
}

# WHY: list/status/logs dispatch via "do_$action" because their handler names
# match the subcommand verb; the hyphenated subcommands need explicit mapping.
init_configured_mounts "$(read_registry)"

case "$action" in
list | status | logs) "do_$action" ;;
log-paths) do_log_paths ;;
log-config) do_log_config ;;
verify | endpoint) "do_$action" ;;
start | stop | restart | enable | disable | unblock) do_action ;;
esac
