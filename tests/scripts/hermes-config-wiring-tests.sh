#!/usr/bin/env bash
# Hermes profile config, identity, and skill payloads must exist in user scope.

set -Eeuo pipefail

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)"
# shellcheck source=./test-lib.sh
. "$SCRIPT_DIR/test-lib.sh"
ensure_safe_rm_env

REPO_ROOT="$(CDPATH='' cd -- "$SCRIPT_DIR/../.." && pwd -P)"
readonly REPO_ROOT

require_command uv "registry and activation wiring checks are Python-based"
require_command check-jsonschema "Hermes skill registry validation needs check-jsonschema"

CLI_CONFIG="$REPO_ROOT/src/users/default/hermes/config.yml"
GATEWAY_CONFIG="$REPO_ROOT/src/users/default/hermes/profiles/gateway/config.yml"
SOUL="$REPO_ROOT/src/users/default/hermes/SOUL.md"
MODULE="$REPO_ROOT/src/modules/hermes-agent.nix"
REGISTRY="$REPO_ROOT/src/modules/configs/harness-models.json"
SKILLS_REGISTRY="$REPO_ROOT/src/modules/configs/hermes-skills.json"
SKILLS_SCHEMA="$REPO_ROOT/src/modules/configs/hermes-skills.schema.json"
readonly CLI_CONFIG GATEWAY_CONFIG SOUL MODULE REGISTRY SKILLS_REGISTRY SKILLS_SCHEMA

section 1 "Hermes profile payloads"

if test -f "$CLI_CONFIG"; then
  assert_pass "cli config exists" test -f "$CLI_CONFIG"
else
  assert_fail "cli config exists" "missing src/users/default/hermes/config.yml"
fi

if test -f "$GATEWAY_CONFIG"; then
  assert_pass "gateway config exists" test -f "$GATEWAY_CONFIG"
else
  assert_fail "gateway config exists" "missing src/users/default/hermes/profiles/gateway/config.yml"
fi

if test -f "$CLI_CONFIG" && grep -q 'backend: local' "$CLI_CONFIG"; then
  assert_pass "cli terminal is local" grep -q 'backend: local' "$CLI_CONFIG"
else
  assert_fail "cli terminal is local" "no 'backend: local' in src/users/default/hermes/config.yml"
fi

if test -f "$GATEWAY_CONFIG" && grep -q 'backend: docker' "$GATEWAY_CONFIG"; then
  assert_pass "gateway terminal is docker" grep -q 'backend: docker' "$GATEWAY_CONFIG"
else
  assert_fail "gateway terminal is docker" "no 'backend: docker' in gateway config.yaml"
fi

if test -f "$GATEWAY_CONFIG" && grep -q 'mode: smart' "$GATEWAY_CONFIG"; then
  assert_pass "gateway uses smart approvals" grep -q 'mode: smart' "$GATEWAY_CONFIG"
else
  assert_fail "gateway uses smart approvals" "no 'mode: smart' in gateway config.yaml"
fi

if [ ! -e "$SOUL" ]; then
  assert_pass "repo does not carry Hermes-owned SOUL.md"
else
  assert_fail "repo does not carry Hermes-owned SOUL.md" "$SOUL should be absent; Hermes seeds it when absent"
fi

section 2 "Activation wiring"

if _order_check="$(
  project_python - "$MODULE" 2>&1 <<'PY'
import re
import sys

text = open(sys.argv[1], encoding="utf-8").read()
starts = list(re.finditer(r'^  home\.activation\.([A-Za-z0-9_]+)\s*=', text, re.M))
blocks = {
    match.group(1): text[match.end() : starts[i + 1].start() if i + 1 < len(starts) else len(text)]
    for i, match in enumerate(starts)
}
failures = []

def quoted_names(value):
    return set(re.findall(r'"([^"]+)"', value))

prepare = blocks.get("prepareHermesProfileDirs")
if prepare is None:
    failures.append("no prepareHermesProfileDirs activation entry")
else:
    before = re.search(r'lib\.hm\.dag\.entryBefore\s+\[\s*([^\]]*)\]', prepare)
    if before is None:
        failures.append("prepare has no entryBefore ordering")
    else:
        names = quoted_names(before.group(1))
        if names != {"sops-nix"}:
            failures.append("prepare does not run only before sops-nix: " + ", ".join(sorted(names)))
    if "mkdir -p" not in prepare:
        failures.append("prepare does not create directories")
    dirs = set(re.findall(r'\$\{config\.home\.homeDirectory\}(/[A-Za-z0-9_./-]+)', prepare))
    if dirs != {"/.hermes", "/.hermes/profiles/gateway"}:
        failures.append("prepare creates unexpected paths: " + ", ".join(sorted(dirs)))

seed = blocks.get("seedHermesUserConfig")
if seed is None:
    failures.append("no seedHermesUserConfig activation entry")
else:
    between = re.search(
        r'lib\.hm\.dag\.entryBetween\s+\[\s*([^\]]*)\]\s+\[\s*([^\]]*)\]',
        seed,
        re.S,
    )
    if between is None:
        failures.append("seed has no entryBetween ordering")
    else:
        missing_before = {"hermesAgentSetup"} - quoted_names(between.group(1))
        if missing_before:
            failures.append("seed does not run before: " + ", ".join(sorted(missing_before)))
        missing_after = {"prepareHermesProfileDirs", "linkGeneration"} - quoted_names(between.group(2))
        if missing_after:
            failures.append("seed does not run after: " + ", ".join(sorted(missing_after)))

if failures:
    raise SystemExit("; ".join(failures))
PY
)"; then
  assert_pass "prepare precedes sops-nix and seed follows prepare and linkGeneration"
else
  assert_fail "prepare precedes sops-nix and seed follows prepare and linkGeneration" "$_order_check"
fi

if _provision_check="$(
  project_python - "$MODULE" 2>&1 <<'PY'
import re
import sys
from pathlib import Path

text = Path(sys.argv[1]).read_text(encoding="utf-8")
starts = list(re.finditer(r'^  home\.activation\.([A-Za-z0-9_]+)\s*=', text, re.M))
seed = next(
    (
        text[match.end() : starts[i + 1].start() if i + 1 < len(starts) else len(text)]
        for i, match in enumerate(starts)
        if match.group(1) == "seedHermesUserConfig"
    ),
    None,
)
if seed is None:
    raise SystemExit("no seedHermesUserConfig activation entry")
if seed.count("symlinks seed-writable") != 2:
    raise SystemExit("expected two writable-symlink seeds")
for rel in ("config.yaml", "profiles/gateway/config.yaml"):
    if f'"$HOME/.hermes/{rel}"' not in seed:
        raise SystemExit(f"no writable-symlink seed for {rel}")
for rel in ("SOUL.md", "profiles/gateway/SOUL.md"):
    if f'_seed_local "$HOME/.hermes/{rel}"' in seed:
        raise SystemExit(f"activation seeds Hermes-owned {rel}")
if 'selectFile "hermes" "SOUL.md"' in seed:
    raise SystemExit("activation selects Hermes-owned SOUL.md for seeding")
PY
)"; then
  assert_pass "both config.yaml files are linked and SOUL.md is not seeded"
else
  assert_fail "both config.yaml files are linked and SOUL.md is not seeded" "$_provision_check"
fi

section 3 "Hermes owns its provider block"

if _registry_check="$(
  project_python - "$REGISTRY" "$REPO_ROOT" <<'PY'
import json
import sys
from pathlib import Path

registry, repo = Path(sys.argv[1]), Path(sys.argv[2])
rows = json.loads(registry.read_text(encoding="utf-8"))["harnesses"]
hermes = [row for row in rows if row["harness"].startswith("hermes")]
if hermes:
    raise SystemExit(f"harness-models.json still merges Hermes rows: {[r['harness'] for r in hermes]}")
payload = repo / "src/users/default/hermes/litellm-config.yml"
if payload.exists():
    raise SystemExit(f"stale merge payload still present: {payload}")
cli = (repo / "src/users/default/hermes/config.yml").read_text(encoding="utf-8")
if "providers:" not in cli or "custom_providers:" in cli:
    raise SystemExit("the CLI profile must define providers: and no legacy custom_providers:")
PY
)"; then
  assert_pass "Hermes rows are gone and the profile owns its provider block"
else
  assert_fail "Hermes rows are gone and the profile owns its provider block" "$_registry_check"
fi

section 4 "Hermes skill bundle sources"

if _skill_check="$(
  project_python - "$REPO_ROOT" "$MODULE" 2>&1 <<'PY'
import json
import re
import sys
from pathlib import Path

repo = Path(sys.argv[1])
text = Path(sys.argv[2]).read_text(encoding="utf-8")
registry = json.loads((repo / "src/modules/configs/hermes-skills.json").read_text(encoding="utf-8"))

if 'src/modules/configs/hermes-skills.json' not in text:
    raise SystemExit('activation does not pin the Hermes skill registry')
if 'overlay.selectFirstLevelEntry "hermes" "skills"' in text:
    raise SystemExit('hermes skills still seed the whole overlay directory')
if '${name}-reference' in text:
    raise SystemExit('transitional -reference link names remain in the activation')
if 'hermesSkills.allowBuiltinSkills' not in text:
    raise SystemExit('activation does not read allowBuiltinSkills')

skills_dir = repo / ".agents/skills"
for entry in registry["links"]:
    source = repo / entry["source"]
    if not source.is_dir():
        raise SystemExit(f"no skill bundle at {entry['source']}")
    if not (skills_dir / entry["name"]).is_dir():
        raise SystemExit(f"registry name has no matching bundle: {entry['name']}")
PY
)"; then
  assert_pass "skill bundles resolve through .agents/skills"
else
  assert_fail "skill bundles resolve through .agents/skills" "$_skill_check"
fi

section 5 "Hermes skill registry and schema"

if _skills_registry_check="$(
  project_python - "$REPO_ROOT" "$SKILLS_REGISTRY" "$MODULE" 2>&1 <<'PY'
import json
import re
import sys
from pathlib import Path

repo = Path(sys.argv[1])
registry_path = Path(sys.argv[2])
module_text = Path(sys.argv[3]).read_text(encoding="utf-8")

if registry_path.name != "hermes-skills.json":
    raise SystemExit("registry file has the wrong name")
registry = json.loads(registry_path.read_text(encoding="utf-8"))
if registry.get("$schema") != "./hermes-skills.schema.json":
    raise SystemExit("registry does not name its co-located schema")
if set(registry) != {"$schema", "blacklist", "links"}:
    raise SystemExit(f"unexpected registry keys: {sorted(registry)}")

expected = {
    "nucleus-citation": ".agents/skills/nucleus-citation",
    "nucleus-harness": ".agents/skills/nucleus-harness",
    "nucleus-platform": ".agents/skills/nucleus-platform",
    "nucleus-policy": ".agents/skills/nucleus-policy",
    "nucleus-service": ".agents/skills/nucleus-service",
    "nucleus-vm": ".agents/skills/nucleus-vm",
}
links = {entry["name"]: entry["source"] for entry in registry["links"]}
if links != expected:
    raise SystemExit(f"registry links {links} != {expected}")
for entry in registry["links"]:
    if set(entry) != {"name", "source"}:
        raise SystemExit(f"unexpected link keys: {sorted(entry)}")
    if not (repo / entry["source"]).is_dir():
        raise SystemExit(f"registry source is missing: {entry['source']}")

blacklist = registry["blacklist"]
if set(blacklist) != {"categories", "names"}:
    raise SystemExit(f"unexpected blacklist keys: {sorted(blacklist)}")
for key in ("categories", "names"):
    if not isinstance(blacklist[key], list):
        raise SystemExit(f"blacklist.{key} is not an array")

if "options.hermesSkills.allowBuiltinSkills = lib.mkOption {" not in module_text:
    raise SystemExit("no hermesSkills.allowBuiltinSkills option declaration")
option = re.search(
    r"options\.hermesSkills\.allowBuiltinSkills = lib\.mkOption \{(.*?)\n  \};",
    module_text,
    re.S,
)
if option is None:
    raise SystemExit("could not read the allowBuiltinSkills option body")
if "type = lib.types.bool;" not in option.group(1):
    raise SystemExit("allowBuiltinSkills is not a boolean option")
if "default = true;" not in option.group(1):
    raise SystemExit("allowBuiltinSkills does not default to true")
if "src/modules/configs/hermes-skills.json" not in module_text:
    raise SystemExit("activation does not pin the skill registry path")
PY
)"; then
  assert_pass "registry declares six links, both blacklists, and a default-true option"
else
  assert_fail "registry declares six links, both blacklists, and a default-true option" "$_skills_registry_check"
fi

if check-jsonschema --schemafile "$SKILLS_SCHEMA" "$SKILLS_REGISTRY" >/dev/null 2>&1; then
  assert_pass "shipped registry validates against its co-located schema"
else
  assert_fail "shipped registry validates against its co-located schema" "check-jsonschema rejected $SKILLS_REGISTRY"
fi

_bad_registry="$(mktemp)"
# shellcheck disable=SC2016 # reason: the JSON fixture carries a literal schema key
printf '%s\n' '{"$schema": "./hermes-skills.schema.json", "links": [], "blacklist": {"names": []}}' >"$_bad_registry"
if check-jsonschema --schemafile "$SKILLS_SCHEMA" "$_bad_registry" >/dev/null 2>&1; then
  assert_fail "schema rejects a registry missing blacklist.categories" "check-jsonschema accepted the fixture"
else
  assert_pass "schema rejects a registry missing blacklist.categories"
fi
rm -f -- "$_bad_registry"

finish_tests
