#!/usr/bin/env bash
# Policy: tests must not reference real src/users/<username>/ identities, use test-user fixture only.

set -euo pipefail

FIXTURE_SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)"
FIXTURE_REPO_ROOT="$(CDPATH='' cd -- "$FIXTURE_SCRIPT_DIR/../fixtures/user-registry" && pwd)"
REAL_REPO_ROOT="$(CDPATH='' cd -- "$FIXTURE_SCRIPT_DIR/../.." && pwd)"
readonly FIXTURE_REPO_ROOT REAL_REPO_ROOT
FIXTURE_USERNAME=test-user
# WHY exported: the suite that sources this file is what reads them, so this
# file never reads them itself. REAL_REPO_ROOT is not about this fixture: three
# suites that source it use it to reach the script each one exercises, so it
# stays here rather than being reintroduced in each of them.
export FIXTURE_REPO_ROOT FIXTURE_USERNAME REAL_REPO_ROOT
