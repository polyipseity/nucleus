#!/usr/bin/env bash
# Focused tests for the apply-time cmudict provisioning entrypoint.
# Network is never used: a local fixture stands in for the fetchurl store path.
set -euo pipefail

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)"
REPO_ROOT="$(CDPATH='' cd -- "$SCRIPT_DIR/../.." && pwd -P)"
# shellcheck source=./test-lib.sh
. "$SCRIPT_DIR/test-lib.sh"

require_command python3 "the zip fixture is built with Python's zipfile"
require_command jq "the lockfile pin assertions read JSON"

ENTRYPOINT="$REPO_ROOT/src/scripts/agents/provision-nltk-corpus.sh"
LOCKFILE="$REPO_ROOT/src/lockfiles/lockfile.json"
OLD_PIN="$REPO_ROOT/src/modules/configs/nltk-corpus.json"
EXPECTED_URL='https://raw.githubusercontent.com/nltk/nltk_data/gh-pages/packages/corpora/cmudict.zip'
EXPECTED_HASH='sha256-0HzKR/1yrTLqnYrRIZ+FMB7q9FaPi2tzdHUGpx+1r9Y='

WORK="$(mktemp -d)"
HOME_DIR="$WORK/home"
mkdir -p "$HOME_DIR"
export HOME="$HOME_DIR"
export NUCLEUS_REPO_ROOT="$REPO_ROOT"

STUBS="$WORK/stubs"
mkdir -p "$STUBS"
python3 - "$WORK/corpus.zip" <<'PY'
import sys
import zipfile

with zipfile.ZipFile(sys.argv[1], "w") as archive:
    archive.writestr("cmudict/cmudict", "HELLO  HH AH LOW\n")
    archive.writestr("cmudict/README", "fixture\n")
PY
STUB_ZIP="$WORK/corpus.zip"
STUB_SHA="$(sha256sum "$STUB_ZIP" | cut -d' ' -f1)"

cat >"$STUBS/sha256sum" <<'STUB'
#!/usr/bin/env bash
set -euo pipefail
printf 'sha256sum' >>"$STUB_SHA_COUNT"
printf '%s  %s\n' "$STUB_SHA" "$1"
STUB
cat >"$STUBS/unzip" <<'STUB'
#!/usr/bin/env bash
set -euo pipefail
printf 'unzip' >>"$STUB_UNZIP_COUNT"
exec /usr/bin/unzip "$@"
STUB
chmod +x "$STUBS/sha256sum" "$STUBS/unzip"
export STUB_SHA STUBS

out="$WORK/out"
err="$WORK/err"
count_of() { # <counter-file>
  if [ -f "$1" ]; then
    wc -c <"$1" | tr -d '[:space:]'
  else
    printf '0'
  fi
}

run_provision() { # <data-dir> <source-path>
  (
    export STUB_SHA_COUNT="$1.sha-count"
    export STUB_UNZIP_COUNT="$1.unzip-count"
    "$ENTRYPOINT" "$1" "$STUBS/sha256sum" "$STUBS/unzip" "$2"
  ) >"$out" 2>"$err"
}

DATA="$WORK/nltk-data"
if run_provision "$DATA" "$STUB_ZIP"; then
  assert_pass 'provisioning accepts an explicit managed NLTK_DATA directory'
else
  assert_fail 'provisioning accepts an explicit managed NLTK_DATA directory' "rc=$? out=$(cat "$out") err=$(cat "$err")"
fi

if [ -f "$DATA/corpora/cmudict/cmudict" ]; then
  assert_pass 'provisioning unpacks cmudict under corpora/'
else
  assert_fail 'provisioning unpacks cmudict under corpora/' 'corpora/cmudict/cmudict is absent'
fi

if [ "$(count_of "$DATA.unzip-count")" = 5 ] && [ "$(count_of "$DATA.sha-count")" -ge 9 ]; then
  assert_pass 'a clean run hashes and unpacks the source once'
else
  assert_fail 'a clean run hashes and unpacks the source once' "sha=$(count_of "$DATA.sha-count") unzip=$(count_of "$DATA.unzip-count")"
fi

cp "$DATA/corpora/cmudict/cmudict" "$WORK/corpus.snapshot"
if run_provision "$DATA" "$STUB_ZIP"; then
  assert_pass 'a repeated apply succeeds'
else
  assert_fail 'a repeated apply succeeds' "rc=$? out=$(cat "$out") err=$(cat "$err")"
fi

if [ "$(count_of "$DATA.unzip-count")" = 5 ]; then
  assert_pass 'a repeated apply performs no unpack'
else
  assert_fail 'a repeated apply performs no unpack' "unzip=$(count_of "$DATA.unzip-count")"
fi

if cmp -s "$WORK/corpus.snapshot" "$DATA/corpora/cmudict/cmudict"; then
  assert_pass 'a repeated apply leaves the corpus unchanged'
else
  assert_fail 'a repeated apply leaves the corpus unchanged' 'corpus bytes changed'
fi

if STUB_SHA='0000000000000000000000000000000000000000000000000000000000000000' run_provision "$DATA" "$STUB_ZIP"; then
  assert_pass 'a changed source hash re-unpacks the corpus'
else
  assert_fail 'a changed source hash re-unpacks the corpus' "rc=$? out=$(cat "$out") err=$(cat "$err")"
fi
if [ "$(count_of "$DATA.unzip-count")" = 10 ]; then
  assert_pass 'a changed source hash triggers exactly one more unpack'
else
  assert_fail 'a changed source hash triggers exactly one more unpack' "unzip=$(count_of "$DATA.unzip-count")"
fi

MISSING_DATA="$WORK/missing-source-data"
if run_provision "$MISSING_DATA" "$WORK/absent.zip"; then
  assert_fail 'a missing source is a hard error' "rc=0 out=$(cat "$out") err=$(cat "$err")"
elif [[ "$(cat "$err")" == *"source missing"* ]]; then
  assert_pass 'a missing source is a hard error'
else
  assert_fail 'a missing source is a hard error' "err=$(cat "$err")"
fi

: >"$WORK/empty.zip"
EMPTY_DATA="$WORK/empty-source-data"
if run_provision "$EMPTY_DATA" "$WORK/empty.zip"; then
  assert_fail 'an empty source is a hard error' "rc=0 out=$(cat "$out") err=$(cat "$err")"
elif [[ "$(cat "$err")" == *"source empty"* ]]; then
  assert_pass 'an empty source is a hard error'
else
  assert_fail 'an empty source is a hard error' "err=$(cat "$err")"
fi

python3 - "$WORK/wrong-layout.zip" <<'PY'
import sys
import zipfile

with zipfile.ZipFile(sys.argv[1], "w") as archive:
    archive.writestr("cmudict.txt", "not a corpus directory\n")
PY
WRONG_DATA="$WORK/wrong-layout-data"
if run_provision "$WRONG_DATA" "$WORK/wrong-layout.zip"; then
  assert_fail 'an archive without corpora/cmudict is a hard error' "rc=0 out=$(cat "$out") err=$(cat "$err")"
elif [[ "$(cat "$err")" == *"corpora/cmudict"* ]]; then
  assert_pass 'an archive without corpora/cmudict is a hard error'
else
  assert_fail 'an archive without corpora/cmudict is a hard error' "err=$(cat "$err")"
fi

pin_url="$(jq -r '.nltk.cmudict.url' "$LOCKFILE")"
pin_hash="$(jq -r '.nltk.cmudict.hash' "$LOCKFILE")"
if [ "$pin_url" = "$EXPECTED_URL" ] && [ "$pin_hash" = "$EXPECTED_HASH" ]; then
  assert_pass 'the lockfile pin matches the NLTK cmudict index entry'
else
  assert_fail 'the lockfile pin matches the NLTK cmudict index entry' "url=$pin_url hash=$pin_hash"
fi

if [ ! -e "$OLD_PIN" ] && [ ! -e "$REPO_ROOT/src/modules/configs/nltk-corpus.schema.json" ]; then
  assert_pass 'the old config pin is gone'
else
  assert_fail 'the old config pin is gone' 'src/modules/configs still carries a cmudict pin file'
fi

finish_tests
