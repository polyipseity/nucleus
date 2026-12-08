#!/usr/bin/env bash
# shellcheck shell=bash
# Service health for the POSIX activation scripts, answered by python.
#
# The record format, the boot identity, and the block rules live in
# nucleus_svc.health_records, which Windows reads too. This file is the one
# shell entry to that owner; there is no second implementation of the format.
#
# Every function here is a thin wrapper so a caller reads as it did before:
# `svc_health_is_blocked <instance>` still answers by exit status, and
# `svc_health_get <instance> <field>` still prints the field.

_nucleus_health_python() {
  local repo_root
  repo_root="$(CDPATH='' cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../../.." && pwd -P)"
  python3 -c 'import sys; sys.path.insert(0, sys.argv[1]); from nucleus_windows.service_entries import run; raise SystemExit(run(tuple(sys.argv[2:])))' \
    "$repo_root" health "$@"
}

# 0 when the instance is blocked, 1 otherwise.
svc_health_is_blocked() {
  _nucleus_health_python --verb is-blocked --instance "$1"
}

# Print one field of the instance's record.
svc_health_get() {
  _nucleus_health_python --verb field --instance "$1" --field "$2"
}

# Record that the supervisor started the instance again.
svc_health_record_restart() {
  _nucleus_health_python --verb record-run --instance "$1"
}

# Record that the instance did work.
svc_health_record_success() {
  _nucleus_health_python --verb record-success --instance "$1"
}

# Record that the instance answered its liveness probe.
svc_health_record_live() {
  _nucleus_health_python --verb record-live --instance "$1"
}
