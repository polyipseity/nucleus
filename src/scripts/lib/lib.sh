# shellcheck shell=sh
# Source at the top of nucleus POSIX shell scripts after setting SCRIPT_DIR.
# Re-sourcing is redundant: step files source this independently, and a second
# pass re-exports PARALLEL_JOBS and redefines the functions.
[ -n "${_NUCLEUS_LIB_SOURCED-}" ] && return
_NUCLEUS_LIB_SOURCED=1

: "${PARALLEL_JOBS:=$(getconf _NPROCESSORS_ONLN 2>/dev/null || nproc 2>/dev/null || echo 2)}"
export PARALLEL_JOBS

# Mirrors nucleusUserRootFor in src/modules/lib/nucleus-roots.nix. All
# user-scoped data lives here, never under ~/.config/nucleus (legacy
# migration source only).
derive_nucleus_user_root() {
  case "$(uname -s)" in
  Darwin) printf '%s\n' "$HOME/Library/Application Support/nucleus" ;;
  *) printf '%s\n' "$HOME/.local/share/nucleus" ;;
  esac
}

: "${NUCLEUS_USER_ROOT:=$(derive_nucleus_user_root)}"
export NUCLEUS_USER_ROOT

usage_std() {
  _us_name="$1"
  _us_opts="${2:-}"
  shift 2 2>/dev/null

  printf 'usage: %s %s\n' "$_us_name" "$_us_opts"
  if [ "$#" -gt 0 ]; then
    printf '  %s\n' "$1"
  fi
}

# WHY: only set if unset, tests export a correct prefix before subshells source
# this file, and unconditionally overwriting it breaks the label a caller pinned.
: "${_nuc_prefix:=$(basename "$0")}"
_nuc_prefix="${_nuc_prefix%.sh}"
case "$_nuc_prefix" in
nucleus-*) _nuc_prefix="${_nuc_prefix#nucleus-}" ;;
esac
# The label every `nucleus-utils output` call in this script inherits.
export NUCLEUS_OUTPUT_LABEL="$_nuc_prefix"

# NUCLEUS_REPO_ROOT, then <SYSTEM root>/repo-root, SCRIPT_DIR walk, then git.
derive_repo_root() {
  if [ -n "${NUCLEUS_REPO_ROOT:-}" ] && [ -d "$NUCLEUS_REPO_ROOT" ]; then
    case "$NUCLEUS_REPO_ROOT" in
    /nix/store/*)
      nucleus-utils output warn "NUCLEUS_REPO_ROOT points to Nix store path ($NUCLEUS_REPO_ROOT); ignoring — use system repo-root file instead"
      ;;
    *)
      NUCLEUS_REPO_ROOT="$(CDPATH='' cd -- "$NUCLEUS_REPO_ROOT" && pwd -P)"
      printf '%s\n' "$NUCLEUS_REPO_ROOT"
      return 0
      ;;
    esac
  fi
  case "$(uname -s)" in
  Darwin) _drr_default_system_file="/Library/Application Support/nucleus/repo-root" ;;
  *) _drr_default_system_file="/var/lib/nucleus/repo-root" ;;
  esac
  _drr_system_file="${NUCLEUS_REPO_ROOT_SYSTEM_FILE:-$_drr_default_system_file}"
  if [ -f "$_drr_system_file" ]; then
    # WHY: sudo/su reset the environment, and <SYSTEM root>/repo-root is
    # materialized at apply time, so it gives all-process availability.
    IFS= read -r _drr_system_root <"$_drr_system_file" ||
      _drr_system_root="" # check-suppress:suppression_doc: unreadable system file treated as absent.
    case "$_drr_system_root" in
    /nix/store/*)
      # WHY: Nix evaluation can only ever yield a store snapshot; accepting it
      # silently would deploy symlinks into a read-only tree.
      nucleus-utils output warn "system repo-root file points to Nix store path ($_drr_system_root); ignoring — run nucleus-apply to re-materialize the live path"
      _drr_system_root=""
      ;;
    /*) ;;
    *) _drr_system_root="" ;; # reject empty/relative system file paths
    esac
    if [ -n "$_drr_system_root" ] && [ -f "$_drr_system_root/src/flake.nix" ]; then
      printf '%s\n' "$_drr_system_root"
      return 0
    fi
  fi
  # WHY: physical path first, or a symlink chain such as /Users or iCloud Drive
  # breaks the climb.
  _drr_base="$(CDPATH='' cd -P -- "${SCRIPT_DIR:?}" 2>/dev/null && pwd)" || true # check-suppress:suppression_doc: SCRIPT_DIR may not exist or be unset; fall through to git fallback.
  if [ -n "$_drr_base" ]; then
    for _drr_offset in ".." "../.." "../../.."; do
      _drr_candidate="$(CDPATH='' cd -P -- "${_drr_base}/${_drr_offset}" 2>/dev/null && pwd)" || continue
      if [ -f "$_drr_candidate/src/flake.nix" ]; then
        printf '%s\n' "$_drr_candidate"
        return 0
      fi
    done
  fi
  if command -v git >/dev/null 2>&1; then
    _drr_git_root="$(git rev-parse --show-toplevel 2>/dev/null)" || true # check-suppress:suppression_doc: git rev-parse may fail outside a git repo; fallback continues with error message.
    if [ -n "${_drr_git_root:-}" ] && [ -f "$_drr_git_root/src/flake.nix" ]; then
      printf '%s\n' "$_drr_git_root"
      return 0
    fi
  fi
  printf '%s\n' "derive_repo_root: cannot determine nucleus repository root. Set NUCLEUS_REPO_ROOT or run from within the nucleus repo" >&2
  return 1
}

merge_nix_config() {
  # WHY: min-free = 0 disables Nix automatic GC for scripted pipelines. On APFS
  # the whole container sets free space, so a full Data volume makes every nix
  # command trigger auto-GC and delete flake-input source trees mid-pipeline.
  # Store cleanup is explicit instead (nixStoreGc, gc-weekly, post-apply run_gc),
  # and NIX_CONFIG lines override min-free/max-free in nix.custom.conf.
  _mnc_base="${1:-experimental-features = nix-command flakes}"
  if [ -n "${NIX_CONFIG:-}" ]; then
    printf '%s\n%s\nmin-free = 0' "$NIX_CONFIG" "$_mnc_base"
  else
    printf '%s\nmin-free = 0' "$_mnc_base"
  fi
}

# WHY: targeted repair for one named defect class, tracked as NixOS/nix PR
# #15616: a keep-derivations GC pass can remove a derivation the eval cache
# still names, and that combination reports the signature below. This is not a
# fallback: the signature must match before the single eval-cache-disabled retry.
NUCLEUS_EVAL_CACHE_REPAIR_SIGNATURE="don't know how to recreate store derivation"

run_nix_with_eval_cache_repair() {
  # WHY: the body is a subshell so the retry's NIX_CONFIG stays local, and it
  # exits (never returns) so the EXIT trap removes the temp files on every path.
  (
    _nwecr_stderr="$(mktemp "${TMPDIR:-/tmp}/nucleus-eval-cache-repair.XXXXXX")" || exit 1
    trap 'rm -f -- "$_nwecr_stderr"' EXIT
    _nwecr_status="$(mktemp "${TMPDIR:-/tmp}/nucleus-eval-cache-repair-status.XXXXXX")" || exit 1
    trap 'rm -f -- "$_nwecr_stderr" "$_nwecr_status"' EXIT

    # WHY: fd 3 keeps the caller's stdout while tee copies the command's
    # stderr to the caller's stderr; the status file carries the command's
    # exit code out of the pipeline, since POSIX sh has no PIPESTATUS.
    (
      exec 3>&1
      (
        "$@" 2>&1 >&3
        printf '%s\n' "$?" >"$_nwecr_status"
      ) | tee "$_nwecr_stderr" >&2
    )
    _nwecr_rc="$(cat "$_nwecr_status")" || exit 1
    if [ "$_nwecr_rc" -eq 0 ]; then
      exit 0
    fi

    grep -q -F -- "$NUCLEUS_EVAL_CACHE_REPAIR_SIGNATURE" "$_nwecr_stderr" ||
      exit "$_nwecr_rc"

    nucleus-utils output warn "detected $NUCLEUS_EVAL_CACHE_REPAIR_SIGNATURE (NixOS/nix PR #15616, keep-derivations GC); retrying once with eval-cache = false"
    _nwecr_retry_config="eval-cache = false"
    if [ -n "${NIX_CONFIG:-}" ]; then
      _nwecr_retry_config="$NIX_CONFIG
$_nwecr_retry_config"
    fi
    (
      exec 3>&1
      (
        NIX_CONFIG="$_nwecr_retry_config" "$@" 2>&1 >&3
        printf '%s\n' "$?" >"$_nwecr_status"
      ) | tee "$_nwecr_stderr" >&2
    )
    _nwecr_retry_rc="$(cat "$_nwecr_status")" || exit 1
    if [ "$_nwecr_retry_rc" -eq 0 ]; then
      exit 0
    fi
    exit "$_nwecr_rc"
  )
}

require_command() {
  if ! command -v "$1" >/dev/null 2>&1; then
    nucleus-utils output die "$1 is required but was not found in PATH" || exit 1
  fi
}

sha256_of_file() {
  _sof_file="$1"

  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum "$_sof_file" | awk '{ print $1 }'
    return
  fi

  if command -v shasum >/dev/null 2>&1; then
    shasum -a 256 "$_sof_file" | awk '{ print $1 }'
    return
  fi

  require_command openssl
  openssl dgst -sha256 "$_sof_file" | awk '{ print $2 }'
}

# Copy-truncate keeps the inode, so open launchd/systemd descriptors stay valid.
# Archives are <base>.<N>.log, gzipped as <base>.<N>.log.gz when compress is true,
# with .1 newest and .$maxfiles oldest.
rotate_log_file() {
  _rlf_logfile="$1"
  _rlf_maxsize="${2:-10000000}" # bytes
  _rlf_maxfiles="${3:-4}"
  _rlf_compress="${4:-true}"

  [ -f "$_rlf_logfile" ] || return 0

  _rlf_size=$(wc -c <"$_rlf_logfile")
  [ "$_rlf_size" -le "$_rlf_maxsize" ] && return 0

  _rlf_logdir=$(dirname -- "$_rlf_logfile")
  if [ ! -w "$_rlf_logfile" ] || [ ! -w "$_rlf_logdir" ]; then
    nucleus-utils output error "log rotation requires write access to '$_rlf_logfile' and '$_rlf_logdir'; run as root or with sudo"
    return 1
  fi

  if [ "$_rlf_maxfiles" -gt 0 ]; then
    _rlf_archive="${_rlf_logfile%.log}"
    for _rlf_old in "$_rlf_archive.$_rlf_maxfiles.log" "$_rlf_archive.$_rlf_maxfiles.log.gz"; do
      [ -e "$_rlf_old" ] || continue
      if command -v safe-rm >/dev/null 2>&1; then
        safe-rm -f -- "$_rlf_old"
      elif command -v rip >/dev/null 2>&1; then
        rip -f -- "$_rlf_old"
      else
        rm -f -- "$_rlf_old" # check-suppress:suppression_doc: recoverable deletion tool unavailable in this runtime; log archive expiry is best-effort
      fi
    done

    _rlf_i=$((_rlf_maxfiles - 1))
    while [ "$_rlf_i" -ge 1 ]; do
      [ -f "$_rlf_archive.$_rlf_i.log" ] && mv "$_rlf_archive.$_rlf_i.log" "$_rlf_archive.$((_rlf_i + 1)).log"
      [ -f "$_rlf_archive.$_rlf_i.log.gz" ] && mv "$_rlf_archive.$_rlf_i.log.gz" "$_rlf_archive.$((_rlf_i + 1)).log.gz"
      _rlf_i=$((_rlf_i - 1))
    done

    if ! cp "$_rlf_logfile" "$_rlf_archive.1.log"; then
      nucleus-utils output warn "failed to rotate '$_rlf_logfile': archive copy failed"
      return 0
    fi
    if ! : >"$_rlf_logfile"; then
      nucleus-utils output warn "failed to rotate '$_rlf_logfile': truncate failed"
      return 0
    fi

    if [ "$_rlf_compress" = "true" ]; then
      # check-suppress:suppression_doc: archived log may not exist yet on first rotation; gzip -f exits 1 for missing files.
      gzip -f "$_rlf_archive.1.log" 2>/dev/null || true
    fi
  else
    : >"$_rlf_logfile"
  fi
}
