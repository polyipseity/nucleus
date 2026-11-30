#!/usr/bin/env bash
# Hermes profile config, identity, and skill payloads must exist in user scope.

set -Eeuo pipefail

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)"
# shellcheck source=./test-lib.sh
. "$SCRIPT_DIR/test-lib.sh"
ensure_safe_rm_env

REPO_ROOT="$(CDPATH='' cd -- "$SCRIPT_DIR/../.." && pwd -P)"
readonly REPO_ROOT

require_command python3 "registry and activation wiring checks are Python-based"
require_command check-jsonschema "Hermes skill registry validation needs check-jsonschema"

CLI_CONFIG="$REPO_ROOT/src/users/default/hermes/config.yml"
GATEWAY_CONFIG="$REPO_ROOT/src/users/default/hermes/profiles/gateway/config.yml"
SOUL="$REPO_ROOT/src/users/default/hermes/SOUL.md"
MODULE="$REPO_ROOT/src/modules/hermes-agent.nix"
REGISTRY="$REPO_ROOT/src/modules/configs/harness-models.json"
SKILLS_REGISTRY="$REPO_ROOT/src/modules/configs/hermes-skills.json"
SKILLS_SCHEMA="$REPO_ROOT/src/modules/configs/hermes-skills.schema.json"
MERGE_PY="$REPO_ROOT/src/scripts/agents/merge-harness-models.py"
readonly CLI_CONFIG GATEWAY_CONFIG SOUL MODULE REGISTRY SKILLS_REGISTRY SKILLS_SCHEMA MERGE_PY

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

if test -f "$SOUL"; then
  assert_pass "soul exists" test -f "$SOUL"
else
  assert_fail "soul exists" "missing src/users/default/hermes/SOUL.md"
fi

section 2 "Activation wiring"

if _order_check="$(
  python3 - "$MODULE" 2>&1 <<'PY'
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
  python3 - "$MODULE" 2>&1 <<'PY'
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
for rel in ("config.yaml", "profiles/gateway/config.yaml"):
    call = f'"$_seed" "$HOME/.hermes/{rel}"'
    if call not in seed:
        raise SystemExit(f"no writable-symlink seed for {rel}")
for rel in ("SOUL.md", "profiles/gateway/SOUL.md"):
    call = f'_seed_local "$HOME/.hermes/{rel}"'
    if call not in seed:
        raise SystemExit(f"no local-file seed for {rel}")
PY
)"; then
  assert_pass "both config.yaml files are linked and both SOUL.md files stay local"
else
  assert_fail "both config.yaml files are linked and both SOUL.md files stay local" "$_provision_check"
fi

section 3 "Hermes harness model registry"

if _registry_check="$(
  python3 - "$REPO_ROOT" "$REGISTRY" "$MERGE_PY" 2>&1 <<'PY'
import json
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

repo = Path(sys.argv[1])
registry = Path(sys.argv[2])
merge_py = Path(sys.argv[3])
entries = json.loads(registry.read_text(encoding="utf-8"))["harnesses"]
rows = {entry["harness"]: entry for entry in entries if entry["harness"].startswith("hermes")}
expected_paths = {
    "hermes": "~/.hermes/config.yaml",
    "hermes-gateway": "~/.hermes/profiles/gateway/config.yaml",
}
if set(rows) != set(expected_paths):
    raise SystemExit(
        f"expected Hermes ids {sorted(expected_paths)}, got {sorted(rows)}"
    )

for harness, path in expected_paths.items():
    row = rows[harness]
    if row["path"] != path:
        raise SystemExit(f"{harness}: path is {row['path']}, expected {path}")
    if row["format"] != "yaml":
        raise SystemExit(f"{harness}: format is {row['format']}, expected yaml")
    slot = row["slot"]
    actual_slot = (
        slot.get("kind"),
        slot.get("listKey"),
        slot.get("itemKey"),
        slot.get("itemName"),
    )
    if actual_slot != ("yaml-named-item", "custom_providers", "name", "litellm"):
        raise SystemExit(f"{harness}: wrong slot {actual_slot}")

if rows["hermes"]["payload"] != rows["hermes-gateway"]["payload"]:
    raise SystemExit("the two Hermes rows name different payloads")
payload = yaml.safe_load((repo / rows["hermes"]["payload"]).read_text(encoding="utf-8"))

with tempfile.TemporaryDirectory(prefix="hermes-harness-rows-") as tmp:
    home = Path(tmp)
    targets = {}
    for harness, path in expected_paths.items():
        target = home / path[2:]
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            "custom_providers:\n  - name: litellm\n    base_url: http://old\n",
            encoding="utf-8",
        )
        targets[harness] = target

    result = subprocess.run(
        [
            sys.executable,
            str(merge_py),
            "--registry", str(registry),
            "--repo-root", str(repo),
            "--home", str(home),
            "--harness", "hermes",
            "--harness", "hermes-gateway",
        ],
        capture_output=True,
        text=True,
    )
    if result.returncode:
        raise SystemExit(f"merge failed: {result.stderr.strip()}")
    for harness, target in targets.items():
        merged = yaml.safe_load(target.read_text(encoding="utf-8"))
        owned = [item for item in merged["custom_providers"] if item.get("name") == "litellm"]
        if len(owned) != 1:
            raise SystemExit(f"{harness}: found {len(owned)} litellm items")
        if owned[0] != payload:
            raise SystemExit(f"{harness}: merged item {owned[0]} != payload {payload}")
PY
)"; then
  assert_pass "both Hermes paths merge their registered payload"
else
  assert_fail "both Hermes paths merge their registered payload" "$_registry_check"
fi

section 4 "Hermes skill bundle sources"

if _skill_check="$(
  python3 - "$REPO_ROOT" "$MODULE" 2>&1 <<'PY'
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
  python3 - "$REPO_ROOT" "$SKILLS_REGISTRY" "$MODULE" 2>&1 <<'PY'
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
