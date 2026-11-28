#!/usr/bin/env bash
# Focused tests for the apply-time cmudict provisioning entrypoint.
# Network is never used: curl, sha256sum, and unzip are local stubs and the
# archive fixture is built with Python's stdlib zipfile.
set -euo pipefail

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)"
REPO_ROOT="$(CDPATH='' cd -- "$SCRIPT_DIR/../.." && pwd -P)"
# shellcheck source=./test-lib.sh
. "$SCRIPT_DIR/test-lib.sh"

require_command python3 "the zip fixture is built with Python's zipfile"
require_command jq "the pin assertions read JSON"

ENTRYPOINT="$REPO_ROOT/src/scripts/agents/provision-nltk-corpus.sh"
PIN_FILE="$REPO_ROOT/src/modules/configs/nltk-corpus.json"
EXPECTED_URL='https://raw.githubusercontent.com/nltk/nltk_data/gh-pages/packages/corpora/cmudict.zip'
EXPECTED_SHA='d07cca47fd72ad32ea9d8ad1219f85301eeaf4568f8b6b73747506a71fb5afd6'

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
FIXTURE_SHA="$STUB_SHA"

cat >"$STUBS/curl" <<'STUB'
#!/usr/bin/env bash
set -euo pipefail
printf 'curl' >>"$STUB_CURL_COUNT"
out=""
while [ "$#" -gt 0 ]; do
  case "$1" in
  -o | --output)
    out="$2"
    shift 2
    ;;
  --max-time)
    shift 2
    ;;
  *)
    shift
    ;;
  esac
done
if [ -z "$out" ]; then
  echo 'stub curl: no --output argument' >&2
  exit 1
fi
cp "$STUB_ZIP" "$out"
STUB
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
chmod +x "$STUBS/curl" "$STUBS/sha256sum" "$STUBS/unzip"
export STUB_ZIP STUB_SHA STUBS

out="$WORK/out"
err="$WORK/err"
count_of() { # <counter-file>
  if [ -f "$1" ]; then
    cat "$1"
  else
    printf 'missing'
  fi
}

run_provision() { # <data-dir>
  (
    export STUB_CURL_COUNT="$1.curl-count"
    export STUB_SHA_COUNT="$1.sha-count"
    export STUB_UNZIP_COUNT="$1.unzip-count"
    "$ENTRYPOINT" "$1" "$STUBS/curl" "$STUBS/sha256sum" "$STUBS/unzip" \
      "$EXPECTED_URL" "${PIN_SHA_FOR_TEST:-$STUB_SHA}"
  ) >"$out" 2>"$err"
}

DATA="$WORK/nltk-data"
if run_provision "$DATA"; then
  assert_pass 'provisioning accepts an explicit managed NLTK_DATA directory'
else
  assert_fail 'provisioning accepts an explicit managed NLTK_DATA directory' "rc=$? out=$(cat "$out") err=$(cat "$err")"
fi

if [ -f "$DATA/corpora/cmudict/cmudict" ]; then
  assert_pass 'provisioning unpacks cmudict under corpora/'
else
  assert_fail 'provisioning unpacks cmudict under corpora/' 'corpora/cmudict/cmudict is absent'
fi

if [ "$(count_of "$DATA.curl-count")" = 'curl' ] && [ "$(count_of "$DATA.unzip-count")" = 'unzip' ]; then
  assert_pass 'a clean run fetches and unpacks once'
else
  assert_fail 'a clean run fetches and unpacks once' 'curl or unzip was not called exactly once'
fi

if [ -f "$DATA/corpora/cmudict/cmudict" ]; then
  cp "$DATA/corpora/cmudict/cmudict" "$WORK/corpus.snapshot"
else
  : >"$WORK/corpus.snapshot"
fi
if run_provision "$DATA"; then
  assert_pass 'a repeated apply succeeds'
else
  assert_fail 'a repeated apply succeeds' "rc=$? out=$(cat "$out") err=$(cat "$err")"
fi

if [ "$(count_of "$DATA.curl-count")" = 'curl' ] && [ "$(count_of "$DATA.unzip-count")" = 'unzip' ]; then
  assert_pass 'a repeated apply performs no fetch or unpack'
else
  assert_fail 'a repeated apply performs no fetch or unpack' 'the stubs recorded a second call'
fi

if cmp -s "$WORK/corpus.snapshot" "$DATA/corpora/cmudict/cmudict"; then
  assert_pass 'a repeated apply leaves the corpus unchanged'
else
  assert_fail 'a repeated apply leaves the corpus unchanged' 'corpus bytes changed'
fi

BAD_DATA="$WORK/bad-hash-data"
if STUB_SHA='0000000000000000000000000000000000000000000000000000000000000000' PIN_SHA_FOR_TEST="$FIXTURE_SHA" run_provision "$BAD_DATA"; then
  assert_fail 'an archive hash mismatch is a hard error' "rc=0 out=$(cat "$out") err=$(cat "$err")"
elif [ ! -f "$BAD_DATA/corpora/cmudict/cmudict" ] && [[ "$(cat "$err")" == *sha256* ]]; then
  assert_pass 'an archive hash mismatch is a hard error'
else
  assert_fail 'an archive hash mismatch is a hard error' "err=$(cat "$err")"
fi

WRONG_ZIP="$WORK/wrong-layout.zip"
python3 - "$WRONG_ZIP" <<'PY'
import sys
import zipfile

with zipfile.ZipFile(sys.argv[1], "w") as archive:
    archive.writestr("cmudict.txt", "not a corpus directory\n")
PY
WRONG_DATA="$WORK/wrong-layout-data"
if STUB_ZIP="$WRONG_ZIP" STUB_SHA="$(sha256sum "$WRONG_ZIP" | cut -d' ' -f1)" run_provision "$WRONG_DATA"; then
  assert_fail 'an archive without corpora/cmudict is a hard error' "rc=0 out=$(cat "$out") err=$(cat "$err")"
elif [[ "$(cat "$err")" == *"corpora/cmudict"* ]]; then
  assert_pass 'an archive without corpora/cmudict is a hard error'
else
  assert_fail 'an archive without corpora/cmudict is a hard error' "err=$(cat "$err")"
fi

if [ -f "$PIN_FILE" ]; then
  pin_url="$(jq -r '.cmudict.url' "$PIN_FILE")"
  pin_sha="$(jq -r '.cmudict.sha256' "$PIN_FILE")"
  if [ "$pin_url" = "$EXPECTED_URL" ] && [ "$pin_sha" = "$EXPECTED_SHA" ]; then
    assert_pass 'the shared pin matches the NLTK cmudict index entry'
  else
    assert_fail 'the shared pin matches the NLTK cmudict index entry' "url=$pin_url sha=$pin_sha"
  fi
else
  assert_fail 'the shared pin matches the NLTK cmudict index entry' "$PIN_FILE is absent"
fi

finish_tests
