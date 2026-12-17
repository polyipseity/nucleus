"""Focused tests for Task 10 deferred decisions and the YAML extension addendum."""

import os
from pathlib import Path

from tests.scripts_support import REPO_ROOT, project_tool

"""Public API of this test module (empty)."""
__all__ = ()

"""The Hermes channel schema fixture the gateway profile validates against."""
_SCHEMA = REPO_ROOT / "src/users/default/hermes/config.schema.json"

"""The shipped Hermes gateway profile."""
_GATEWAY = REPO_ROOT / "src/users/default/hermes/profiles/gateway/config.yml"

"""The guidance recording workspace skill scope."""
_AGENTS_AND_SKILLS = (
    REPO_ROOT / ".agents/skills/nucleus-harness/references/agents-and-skills.md"
)

"""The guidance recording the refetch repair path."""
_NIX_AUTHORING = (
    REPO_ROOT / ".agents/skills/nucleus-platform/references/nix-authoring.md"
)

"""Directories a tracked-file walk never descends into."""
_PRUNED_DIRECTORIES = frozenset(
    {".git", ".venv", "__pycache__", "node_modules", ".mypy_cache", ".ruff_cache"}
)


def test_only_sops_yaml_keeps_the_yaml_extension() -> None:
    """No repository-owned ``.yaml`` file exists besides ``.sops.yaml``."""
    offenders: list[str] = []
    for root, directories, files in os.walk(REPO_ROOT):
        directories[:] = sorted(
            name for name in directories if name not in _PRUNED_DIRECTORIES
        )
        for name in sorted(files):
            if not name.endswith(".yaml"):
                continue
            relative = (Path(root) / name).relative_to(REPO_ROOT)
            if relative.as_posix() == ".sops.yaml":
                continue
            offenders.append(f"./{relative.as_posix()}")
    assert not offenders, (
        "no repo-owned .yaml remains: "
        + ", ".join(offenders)
        + "; rename to .yml or document an upstream-default exception"
    )


def test_the_shipped_gateway_profile_validates_against_the_channel_schema() -> None:
    """The shipped gateway configuration matches the schema."""
    completed = project_tool(
        "check-jsonschema", ("--schemafile", str(_SCHEMA), str(_GATEWAY))
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr


def test_channel_schemas_reject_misspelled_keys(tmp_path: Path) -> None:
    """Misspelled channel keys fail validation while being named."""
    version = project_tool("check-jsonschema", ("--version",))
    assert version.returncode == 0, version.stdout + version.stderr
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
            f"$schema: {_SCHEMA}\nplatforms:\n{body}\n", encoding="utf-8"
        )
        completed = project_tool(
            "check-jsonschema", ("--schemafile", str(_SCHEMA), str(fixture))
        )
        assert completed.returncode != 0, f"{name} validation passed"


def test_recorded_scope_and_repair_guidance_is_present() -> None:
    """The skill guidance records both deferred decisions."""
    agents_text = _AGENTS_AND_SKILLS.read_text(encoding="utf-8")
    assert "Workspace-scoped skills belong to project scope" in agents_text, (
        "missing rule text"
    )
    nix_text = _NIX_AUTHORING.read_text(encoding="utf-8")
    assert "repair a corrupt provisioned artifact" in nix_text
    assert "rerun of the provision" in nix_text
