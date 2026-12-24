"""Hermes profile payloads, activation wiring, and skill registry contracts.

The CLI and gateway profiles keep their own terminal backends and validate
against the channel schema, the Nix module orders directory preparation before
config seeding, Hermes owns its provider block, and the skill registry stays
schema-validated with six links.
"""

import json
import re
from collections.abc import Mapping
from pathlib import Path
from typing import cast

from tests.scripts_support import REPO_ROOT, capture, require_tool

"""Public API of this test module (empty)."""
__all__ = ()

"""The CLI Hermes config."""
_CLI_CONFIG = REPO_ROOT / "src/users/default/hermes/config.yml"

"""The gateway Hermes config."""
_GATEWAY_CONFIG = REPO_ROOT / "src/users/default/hermes/profiles/gateway/config.yml"

"""The schema the Hermes channel definitions validate against."""
_CHANNEL_SCHEMA = REPO_ROOT / "src/users/default/hermes/config.schema.json"

"""The Hermes-owned identity file that must not be tracked."""
_SOUL = REPO_ROOT / "src/users/default/hermes/SOUL.md"

"""The Nix module that provisions Hermes profiles and skills."""
_MODULE = REPO_ROOT / "src/nucleus_utils/hermes-agent.nix"

"""The macOS launchd agents module carrying the Hermes backup PATH."""
_LAUNCHD_AGENTS = REPO_ROOT / "src/nucleus_macos/platform/launchd-agents.nix"

"""The harness model registry."""
_REGISTRY = REPO_ROOT / "src/nucleus_utils/configs/harness-models.json"

"""The Hermes skill registry."""
_SKILLS_REGISTRY = REPO_ROOT / "src/nucleus_utils/configs/hermes-skills.json"

"""The Hermes skill registry schema."""
_SKILLS_SCHEMA = REPO_ROOT / "src/nucleus_utils/configs/hermes-skills.schema.json"

"""The Nix activation entries in the Hermes module."""
_ACTIVATION_START = re.compile(
    r"^  home\.activation\.([A-Za-z0-9_]+)\s*=", re.MULTILINE
)

"""The six project skill links the registry is expected to declare."""
_EXPECTED_LINKS = {
    "nucleus-citation": ".agents/skills/nucleus-citation",
    "nucleus-harness": ".agents/skills/nucleus-harness",
    "nucleus-platform": ".agents/skills/nucleus-platform",
    "nucleus-policy": ".agents/skills/nucleus-policy",
    "nucleus-service": ".agents/skills/nucleus-service",
    "nucleus-vm": ".agents/skills/nucleus-vm",
}


def _module_text() -> str:
    """Return the Hermes Nix module text."""
    return _MODULE.read_text(encoding="utf-8")


def _services_hermes_agent_block(text: str) -> str:
    """Return the body of the ``services.hermes-agent = { ... };`` block."""
    marker = "services.hermes-agent = {"
    start = text.find(marker)
    assert start != -1, f"missing {marker}"
    end = text.find("\n  };", start)
    assert end != -1, "services.hermes-agent block has no closing };"
    return text[start + len(marker) : end]


def _activation_blocks(text: str) -> dict[str, str]:
    """Map each ``home.activation.<name>`` entry to its source body."""
    starts = list(_ACTIVATION_START.finditer(text))
    return {
        match.group(1): text[
            match.end() : starts[i + 1].start() if i + 1 < len(starts) else len(text)
        ]
        for i, match in enumerate(starts)
    }


def _quoted_names(value: str) -> set[str]:
    """Return the double-quoted names in a Nix list fragment."""
    return set(re.findall(r'"([^"]+)"', value))


def test_cli_config_exists() -> None:
    """The CLI profile config is tracked."""
    assert _CLI_CONFIG.is_file(), "missing src/users/default/hermes/config.yml"


def test_gateway_config_exists() -> None:
    """The gateway profile config is tracked."""
    assert _GATEWAY_CONFIG.is_file(), (
        "missing src/users/default/hermes/profiles/gateway/config.yml"
    )


def test_cli_terminal_is_local() -> None:
    """The CLI profile runs its terminal backend locally."""
    assert _CLI_CONFIG.is_file() and "backend: local" in _CLI_CONFIG.read_text(
        encoding="utf-8"
    ), "no 'backend: local' in src/users/default/hermes/config.yml"


def test_gateway_terminal_is_docker() -> None:
    """The gateway profile runs its terminal backend in docker."""
    assert _GATEWAY_CONFIG.is_file() and "backend: docker" in _GATEWAY_CONFIG.read_text(
        encoding="utf-8"
    ), "no 'backend: docker' in gateway config.yaml"


def test_gateway_uses_smart_approvals() -> None:
    """The gateway profile uses smart approval mode."""
    assert _GATEWAY_CONFIG.is_file() and "mode: smart" in _GATEWAY_CONFIG.read_text(
        encoding="utf-8"
    ), "no 'mode: smart' in gateway config.yaml"


def test_repo_does_not_carry_hermes_owned_soul() -> None:
    """Hermes seeds ``SOUL.md`` itself, so the repo must not track one."""
    assert not _SOUL.exists(), f"{_SOUL} should be absent; Hermes seeds it when absent"


def test_prepare_precedes_sops_nix_and_seed_follows_prepare_and_link_generation() -> (
    None
):
    """Activation ordering keeps directory preparation ahead of seeding."""
    blocks = _activation_blocks(_module_text())
    prepare = blocks.get("prepareHermesProfileDirs")
    assert prepare is not None, "no prepareHermesProfileDirs activation entry"
    before = re.search(r"lib\.hm\.dag\.entryBefore\s+\[\s*([^\]]*)\]", prepare)
    assert before is not None, "prepare has no entryBefore ordering"
    names = _quoted_names(before.group(1))
    assert names == {"sops-nix"}, (
        "prepare does not run only before sops-nix: " + ", ".join(sorted(names))
    )
    assert "mkdir -p" in prepare, "prepare does not create directories"
    dirs = set(
        re.findall(r"\$\{config\.home\.homeDirectory\}(/[A-Za-z0-9_./-]+)", prepare)
    )
    assert dirs == {"/.hermes", "/.hermes/profiles/gateway"}, (
        "prepare creates unexpected paths: " + ", ".join(sorted(dirs))
    )
    seed = blocks.get("seedHermesUserConfig")
    assert seed is not None, "no seedHermesUserConfig activation entry"
    between = re.search(
        r"lib\.hm\.dag\.entryBetween\s+\[\s*([^\]]*)\]\s+\[\s*([^\]]*)\]",
        seed,
        re.DOTALL,
    )
    assert between is not None, "seed has no entryBetween ordering"
    missing_before = {"hermesAgentSetup"} - _quoted_names(between.group(1))
    assert not missing_before, "seed does not run before: " + ", ".join(
        sorted(missing_before)
    )
    missing_after = {"prepareHermesProfileDirs", "linkGeneration"} - _quoted_names(
        between.group(2)
    )
    assert not missing_after, "seed does not run after: " + ", ".join(
        sorted(missing_after)
    )


def test_both_config_files_are_linked_and_soul_is_not_seeded() -> None:
    """Activation writes two writable config links and leaves SOUL to Hermes."""
    text = _module_text()
    blocks = _activation_blocks(text)
    seed = blocks.get("seedHermesUserConfig")
    assert seed is not None, "no seedHermesUserConfig activation entry"
    assert seed.count("symlinks seed-writable") == 2, (
        "expected two writable-symlink seeds"
    )
    for rel in ("config.yaml", "profiles/gateway/config.yaml"):
        assert f'"$HOME/.hermes/{rel}"' in seed, f"no writable-symlink seed for {rel}"
    for rel in ("SOUL.md", "profiles/gateway/SOUL.md"):
        assert f'_seed_local "$HOME/.hermes/{rel}"' not in seed, (
            f"activation seeds Hermes-owned {rel}"
        )
    assert 'selectFile "hermes" "SOUL.md"' not in seed, (
        "activation selects Hermes-owned SOUL.md for seeding"
    )


def test_hermes_rows_are_gone_and_profile_owns_its_provider_block() -> None:
    """Hermes no longer merges through harness-models or a stale payload."""
    loaded: object = json.loads(_REGISTRY.read_text(encoding="utf-8"))
    assert isinstance(loaded, Mapping), "harness-models.json is not an object"
    raw_rows = cast("Mapping[str, object]", loaded).get("harnesses")
    assert isinstance(raw_rows, list), "harness-models.json has no harness list"
    hermes_rows: list[Mapping[str, object]] = []
    for row in raw_rows:
        assert isinstance(row, Mapping), "harness-models.json has a non-object row"
        row_map = cast("Mapping[str, object]", row)
        harness = row_map["harness"]
        assert isinstance(harness, str), "harness-models.json has a non-text harness"
        if harness.startswith("hermes"):
            hermes_rows.append(row_map)
    assert not hermes_rows, (
        "harness-models.json still merges Hermes rows: "
        f"{[row.get('harness') for row in hermes_rows]}"
    )
    payload = REPO_ROOT / "src/users/default/hermes/litellm-config.yml"
    assert not payload.exists(), f"stale merge payload still present: {payload}"
    cli = _CLI_CONFIG.read_text(encoding="utf-8")
    assert "providers:" in cli and "custom_providers:" not in cli, (
        "the CLI profile must define providers: and no legacy custom_providers:"
    )


def test_skill_bundles_resolve_through_agents_skills() -> None:
    """The module pins the registry and every registered bundle exists."""
    text = _module_text()
    assert "src/nucleus_utils/configs/hermes-skills.json" in text, (
        "activation does not pin the Hermes skill registry"
    )
    assert 'overlay.selectFirstLevelEntry "hermes" "skills"' not in text, (
        "hermes skills still seed the whole overlay directory"
    )
    assert "${name}-reference" not in text, (
        "transitional -reference link names remain in the activation"
    )
    assert "hermesSkills.allowBuiltinSkills" in text, (
        "activation does not read allowBuiltinSkills"
    )
    loaded: object = json.loads(_SKILLS_REGISTRY.read_text(encoding="utf-8"))
    assert isinstance(loaded, Mapping), "hermes-skills.json is not an object"
    raw_links = cast("Mapping[str, object]", loaded).get("links")
    assert isinstance(raw_links, list), "registry has no links array"
    skills_dir = REPO_ROOT / ".agents/skills"
    for raw_entry in raw_links:
        assert isinstance(raw_entry, Mapping), str(raw_entry)
        entry = cast("Mapping[str, object]", raw_entry)
        source = REPO_ROOT / str(entry["source"])
        assert source.is_dir(), f"no skill bundle at {entry['source']}"
        assert (skills_dir / str(entry["name"])).is_dir(), (
            f"registry name has no matching bundle: {entry['name']}"
        )


def test_registry_declares_six_links_both_blacklists_and_default_true_option() -> None:
    """The skill registry shape and the Nix option body stay truthful."""
    assert _SKILLS_REGISTRY.name == "hermes-skills.json"
    loaded: object = json.loads(_SKILLS_REGISTRY.read_text(encoding="utf-8"))
    assert isinstance(loaded, Mapping), "registry is not an object"
    registry = cast("Mapping[str, object]", loaded)
    assert registry.get("$schema") == "./hermes-skills.schema.json"
    assert set(registry) == {"$schema", "blacklist", "links"}, (
        f"unexpected registry keys: {sorted(registry)}"
    )
    raw_links = registry.get("links")
    assert isinstance(raw_links, list), "links is not an array"
    links: dict[str, str] = {}
    for raw_entry in raw_links:
        assert isinstance(raw_entry, Mapping), str(raw_entry)
        entry = cast("Mapping[str, object]", raw_entry)
        assert set(entry) == {"name", "source"}, (
            f"unexpected link keys: {sorted(entry)}"
        )
        name = str(entry["name"])
        source = str(entry["source"])
        links[name] = source
        assert (REPO_ROOT / source).is_dir(), f"registry source is missing: {source}"
    assert links == _EXPECTED_LINKS, f"registry links {links} != {_EXPECTED_LINKS}"
    raw_blacklist = registry.get("blacklist")
    assert isinstance(raw_blacklist, Mapping), "blacklist is not an object"
    blacklist = cast("Mapping[str, object]", raw_blacklist)
    assert set(blacklist) == {"categories", "names"}, (
        f"unexpected blacklist keys: {sorted(blacklist)}"
    )
    for key in ("categories", "names"):
        assert isinstance(blacklist.get(key), list), f"blacklist.{key} is not an array"
    module_text = _module_text()
    assert "options.hermesSkills.allowBuiltinSkills = lib.mkOption {" in module_text, (
        "no hermesSkills.allowBuiltinSkills option declaration"
    )
    option = re.search(
        r"options\.hermesSkills\.allowBuiltinSkills = lib\.mkOption \{(.*?)\n  \};",
        module_text,
        re.DOTALL,
    )
    assert option is not None, "could not read the allowBuiltinSkills option body"
    assert "type = lib.types.bool;" in option.group(1), (
        "allowBuiltinSkills is not a boolean option"
    )
    assert "default = true;" in option.group(1), (
        "allowBuiltinSkills does not default to true"
    )
    assert "src/nucleus_utils/configs/hermes-skills.json" in module_text, (
        "activation does not pin the skill registry path"
    )


def test_launchd_hermes_agent_path_prepends_the_nucleus_bin_directory() -> None:
    """The launchd Hermes backup agents find nucleus on their explicit PATH."""
    text = _LAUNCHD_AGENTS.read_text(encoding="utf-8")
    match = re.search(r'hermesAgentPath\s*=\s*"([^"]+)"', text)
    assert match is not None, "no hermesAgentPath assignment in launchd-agents.nix"
    value = match.group(1)
    assert value.startswith("${nucleusApps.nucleus}/bin:"), (
        f"hermesAgentPath does not begin with nucleus bin: {value}"
    )
    for entry in (
        "${config.home.profileDirectory}/bin",
        "${pkgs.coreutils}/bin",
        "${pkgs.bash}/bin",
    ):
        assert entry in value, f"hermesAgentPath lacks {entry}: {value}"


def test_hermes_gateway_service_packages_nucleus_on_its_path() -> None:
    """The Hermes gateway service unit receives the nucleus package."""
    block = _services_hermes_agent_block(_module_text())
    assert re.search(
        r"extraPackages\s*=\s*\[\s*nucleusApps\.nucleus\s*\]\s*;", block
    ), "services.hermes-agent block does not declare extraPackages with nucleus"


def test_shipped_registry_validates_against_its_schema() -> None:
    """The shipped registry passes its co-located schema."""
    checker = require_tool("check-jsonschema")
    completed = capture(
        (
            checker,
            "--schemafile",
            str(_SKILLS_SCHEMA),
            str(_SKILLS_REGISTRY),
        )
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr


def test_schema_rejects_registry_missing_blacklist_categories(
    tmp_path: Path,
) -> None:
    """A registry missing ``blacklist.categories`` is rejected."""
    fixture = tmp_path / "bad-registry.json"
    fixture.write_text(
        '{"$schema": "./hermes-skills.schema.json", "links": [], '
        '"blacklist": {"names": []}}\n',
        encoding="utf-8",
    )
    checker = require_tool("check-jsonschema")
    completed = capture((checker, "--schemafile", str(_SKILLS_SCHEMA), str(fixture)))
    assert completed.returncode != 0, (
        "check-jsonschema accepted the fixture missing blacklist.categories"
    )


def test_shipped_gateway_profile_validates_against_the_channel_schema() -> None:
    """The shipped gateway configuration matches the channel schema."""
    checker = require_tool("check-jsonschema")
    completed = capture(
        (checker, "--schemafile", str(_CHANNEL_SCHEMA), str(_GATEWAY_CONFIG))
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr


def test_channel_schemas_reject_misspelled_keys(tmp_path: Path) -> None:
    """Misspelled channel keys fail validation while being named."""
    checker = require_tool("check-jsonschema")
    cases = (
        (
            "telegram-misspelled",
            (
                "  telegram:\n"
                "    enabld: true\n"
                "    allow_from: []\n"
                "    group_allow_from: []\n"
                "    group_allowed_chats: []\n"
                "    extra:\n"
                "      unauthorized_dm_behavior: pair"
            ),
        ),
        (
            "discord-misspelled",
            (
                "  discord:\n"
                "    enabled: true\n"
                "    extra:\n"
                "      allow_from: []\n"
                "      allowed_roles: []\n"
                "      allowed_channel: []\n"
                "      require_mention: true\n"
                "      require_admin_for_exec_approval: true\n"
                "      allow_admin_from: []"
            ),
        ),
        (
            "ntfy-misspelled",
            (
                "  ntfy:\n"
                "    enable: true\n"
                "    allow_from: []\n"
                "    extra:\n"
                "      markdown: true"
            ),
        ),
        (
            "channel-misspelled",
            ("  telegra:\n    enabled: true"),
        ),
    )
    for name, body in cases:
        fixture = tmp_path / f"{name}.yml"
        fixture.write_text(
            f"$schema: {_CHANNEL_SCHEMA}\nplatforms:\n{body}\n", encoding="utf-8"
        )
        completed = capture(
            (checker, "--schemafile", str(_CHANNEL_SCHEMA), str(fixture))
        )
        assert completed.returncode != 0, f"{name} validation passed"
