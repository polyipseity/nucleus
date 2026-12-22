"""Hermes skill links come from the registry, not from a tracked symlink tree.

The shipped registry validates against its schema, the Nix module carries the
linking script and option wiring, and the extracted POSIX shell linker probes
name/category blacklists, opt-out markers, late blacklist changes, and case
sensitivity against a temporary home.
"""

import json
import os
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import pytest

from tests.scripts_support import REPO_ROOT, capture, environment, require_tool

"""Public API of this test module (empty)."""
__all__ = ()

"""The skill registry."""
_REGISTRY = REPO_ROOT / "src/nucleus_utils/configs/hermes-skills.json"

"""The skill registry schema."""
_SCHEMA = REPO_ROOT / "src/nucleus_utils/configs/hermes-skills.schema.json"

"""The Hermes Nix module."""
_MODULE = REPO_ROOT / "src/nucleus_utils/hermes-agent.nix"

"""The six project-scope bundles the registry links."""
_PROJECT_SKILLS = (
    "nucleus-citation",
    "nucleus-harness",
    "nucleus-platform",
    "nucleus-policy",
    "nucleus-service",
    "nucleus-vm",
)


@dataclass(frozen=True, slots=True)
class _LinkingCase:
    """A temporary home, fixture repository, and extracted linking script."""

    tmp: Path
    fixture_repo: Path
    skills_sh: Path
    stub_seed: Path
    stub_rip: Path
    graveyard: Path
    cli: Path
    gateway: Path
    jq: str

    def write_registry(self, names: list[str], categories: list[str]) -> None:
        """Write the two-link registry with the requested blacklist entries."""
        document = {
            "$schema": "./hermes-skills.schema.json",
            "blacklist": {"categories": categories, "names": names},
            "links": [
                {
                    "name": "nucleus-policy",
                    "source": ".agents/skills/nucleus-policy",
                },
                {"name": "nucleus-vm", "source": ".agents/skills/nucleus-vm"},
            ],
        }
        (self.tmp / "registry.json").write_text(
            json.dumps(document) + "\n", encoding="utf-8"
        )

    def run_linking(
        self, allow_builtins: bool, cli: Path | None = None, gateway: Path | None = None
    ) -> int:
        """Run the extracted linker with stubbed seed and rip helpers."""
        sh = require_tool("sh")
        cli_path = self.cli if cli is None else cli
        gateway_path = self.gateway if gateway is None else gateway
        completed = capture(
            (
                sh,
                str(self.skills_sh),
                str(self.tmp / "registry.json"),
                str(cli_path),
                str(gateway_path),
                "true" if allow_builtins else "false",
                str(self.stub_seed),
                str(self.stub_rip),
                self.jq,
                "MacBook",
            ),
            cwd=self.tmp,
            env=environment(
                FIXTURE_REPO=str(self.fixture_repo),
                RIP_GRAVEYARD_TEST=str(self.graveyard),
            ),
        )
        return completed.returncode


def _extract_linking_script(destination: Path) -> None:
    """Extract the marked shell block from the Nix module, dedented four spaces."""
    text = _MODULE.read_text(encoding="utf-8")
    start_marker = "# hermes-skills-shell-begin"
    end_marker = "# hermes-skills-shell-end"
    assert start_marker in text and end_marker in text, (
        "module does not carry the linking script markers"
    )
    start = text.index(start_marker)
    end = text.index(end_marker, start) + len(end_marker)
    body = text[start:end]
    lines = [line.removeprefix("    ") for line in body.splitlines()]
    destination.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _prepare_case(tmp_path: Path) -> _LinkingCase:
    """Build the fixture repo, extracted linker, and stub helpers."""
    fixture_repo = tmp_path / "repo"
    skills_sh = tmp_path / "hermes-skills.sh"
    stub_seed = tmp_path / "stub-seed.sh"
    stub_rip = tmp_path / "stub-rip.sh"
    graveyard = tmp_path / "graveyard"
    fixture_repo.mkdir(parents=True)
    graveyard.mkdir(parents=True)
    for name in ("nucleus-policy", "nucleus-vm"):
        skill_dir = fixture_repo / ".agents" / "skills" / name
        skill_dir.mkdir(parents=True)
        (skill_dir / "SKILL.md").write_text(f"name: {name}\n", encoding="utf-8")
    _extract_linking_script(skills_sh)
    stub_seed.write_text(
        "#!/bin/sh\n"
        "set -eu\n"
        'if [ "$1" != utils ] || [ "$2" != symlinks ] || [ "$3" != seed-writable ]; then\n'
        "  printf '%s\\n' \"hermes-agent: unexpected seed verbs: $1 $2 $3\" >&2\n"
        "  exit 1\n"
        "fi\n"
        "shift 3\n"
        "target=$1\n"
        "source=$2\n"
        'mkdir -p "$(dirname "$target")"\n'
        'ln -sfn "$FIXTURE_REPO/$source" "$target"\n',
        encoding="utf-8",
    )
    stub_rip.write_text(
        "#!/bin/sh\n"
        "set -eu\n"
        "while [ \"$1\" != '--' ]; do\n"
        "  shift\n"
        "done\n"
        "shift\n"
        "target=$1\n"
        'base=$(basename "$target")\n'
        'mv "$target" "$RIP_GRAVEYARD_TEST/$base-$(date +%s%N)"\n',
        encoding="utf-8",
    )
    stub_seed.chmod(0o700)
    stub_rip.chmod(0o700)
    home = tmp_path / "home"
    gateway_parent = home / ".hermes" / "profiles" / "gateway"
    gateway_parent.mkdir(parents=True)
    return _LinkingCase(
        tmp=tmp_path,
        fixture_repo=fixture_repo,
        skills_sh=skills_sh,
        stub_seed=stub_seed,
        stub_rip=stub_rip,
        graveyard=graveyard,
        cli=home / ".hermes" / "skills",
        gateway=gateway_parent / "skills",
        jq=require_tool("jq"),
    )


def _suppressed_lines(skills_dir: Path) -> list[str]:
    """Return the exact lines recorded in a profile's suppression file."""
    path = skills_dir / ".curator_suppressed"
    return path.read_text(encoding="utf-8").splitlines() if path.is_file() else []


def _symlink_target(path: Path) -> str:
    """Return the symlink target text, or empty when ``path`` is not a symlink."""
    return os.readlink(path) if path.is_symlink() else ""


def test_shipped_registry_matches_its_schema() -> None:
    """The shipped registry passes its co-located schema."""
    checker = require_tool("check-jsonschema")
    completed = capture((checker, "--schemafile", str(_SCHEMA), str(_REGISTRY)))
    assert completed.returncode == 0, completed.stdout + completed.stderr


def test_tracked_hermes_skills_symlink_tree_is_gone() -> None:
    """The old tracked skills tree must not exist."""
    legacy = REPO_ROOT / "src/users/default/hermes/skills"
    assert not legacy.exists() and not legacy.is_symlink(), (
        "src/users/default/hermes/skills still exists"
    )


@pytest.mark.parametrize("name", _PROJECT_SKILLS)
def test_project_skill_exists(name: str) -> None:
    """Each registered project skill bundle carries its ``SKILL.md``."""
    assert (REPO_ROOT / ".agents" / "skills" / name / "SKILL.md").is_file(), (
        f"missing .agents/skills/{name}/SKILL.md"
    )


def test_registry_lists_exactly_six_nucleus_links() -> None:
    """The registry's link array has exactly six entries."""
    loaded: object = json.loads(_REGISTRY.read_text(encoding="utf-8"))
    assert isinstance(loaded, Mapping), "registry is not an object"
    links = cast("Mapping[str, object]", loaded).get("links")
    assert isinstance(links, list) and len(links) == 6, (
        f"unexpected link count: {links!r}"
    )


def test_module_declares_allow_builtin_skills() -> None:
    """The module declares the ``allowBuiltinSkills`` option."""
    assert (
        "options.hermesSkills.allowBuiltinSkills = lib.mkOption {"
        in _MODULE.read_text(encoding="utf-8")
    ), f"no option declaration in {_MODULE}"


def test_activation_pins_the_skill_registry() -> None:
    """The module's activation references the shared skill registry."""
    assert "src/nucleus_utils/configs/hermes-skills.json" in _MODULE.read_text(
        encoding="utf-8"
    ), f"no registry path in {_MODULE}"


def test_transitional_cli_link_names_are_gone() -> None:
    """The old ``-reference`` CLI link names no longer appear."""
    assert "${name}-reference" not in _MODULE.read_text(encoding="utf-8"), (
        f"found ${{name}}-reference in {_MODULE}"
    )


def test_whole_overlay_skills_directory_is_no_longer_linked() -> None:
    """The activation no longer seeds the whole overlay skills directory."""
    assert 'overlay.selectFirstLevelEntry "hermes" "skills"' not in _MODULE.read_text(
        encoding="utf-8"
    ), "selectFirstLevelEntry still present"


@pytest.mark.parametrize(
    "marker", ("hermes-skills-shell-begin", "hermes-skills-shell-end")
)
def test_linking_script_has_marker(marker: str) -> None:
    """The linking shell script carries both extraction markers."""
    assert f"# {marker}" in _MODULE.read_text(encoding="utf-8"), (
        f"missing marker in {_MODULE}: {marker}"
    )


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the extracted Hermes skill linker is the POSIX shell activation",
)
def test_registry_linking_links_profiles_and_applies_blacklists(
    tmp_path: Path,
) -> None:
    """Links, name/category suppression, and opt-out markers follow the registry."""
    case = _prepare_case(tmp_path)
    policy_source = str(case.fixture_repo / ".agents" / "skills" / "nucleus-policy")
    case.write_registry(["nucleus-vm"], [])
    assert case.run_linking(True) == 0, "linking script failed with builtins allowed"
    assert _symlink_target(case.cli / "nucleus-policy") == policy_source, (
        "CLI link uses the registry source and name"
    )
    assert _symlink_target(case.gateway / "nucleus-policy") == policy_source, (
        "gateway link follows the CLI registry name"
    )
    for skills_dir in (case.cli, case.gateway):
        assert (
            not (skills_dir / "nucleus-vm").exists()
            and not (skills_dir / "nucleus-vm").is_symlink()
        ), "name blacklist link survived"
        assert "nucleus-vm" in _suppressed_lines(skills_dir), (
            f"nucleus-vm missing from suppression in {skills_dir}"
        )
    for marker in (
        case.tmp / "home" / ".hermes" / ".no-bundled-skills",
        case.tmp / "home" / ".hermes" / "profiles" / "gateway" / ".no-bundled-skills",
    ):
        assert not marker.exists(), "marker written with allow=true"

    case.write_registry(["seed-by-name"], ["risky"])
    for skills_dir in (case.cli, case.gateway):
        for relative, text in (
            ("seed-by-name/SKILL.md", "name: seed-by-name\n"),
            ("risky/seed-by-category/SKILL.md", "name: seed-by-category\n"),
            ("keep-me/SKILL.md", "name: keep-me\n"),
        ):
            target = skills_dir / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
    assert case.run_linking(True) == 0, "linking script failed applying blacklists"
    for skills_dir in (case.cli, case.gateway):
        assert (
            not (skills_dir / "seed-by-name").exists()
            and not (skills_dir / "risky" / "seed-by-category").exists()
        ), "seeded copies survived"
        assert (skills_dir / "keep-me" / "SKILL.md").is_file(), (
            "unmatched skill was removed"
        )
        lines = _suppressed_lines(skills_dir)
        assert "seed-by-name" in lines and "seed-by-category" in lines, (
            f"suppression file is missing an entry in {skills_dir}"
        )

    assert case.run_linking(False) == 0, "linking script failed with builtins disabled"
    cli_marker = case.tmp / "home" / ".hermes" / ".no-bundled-skills"
    gateway_marker = (
        case.tmp / "home" / ".hermes" / "profiles" / "gateway" / ".no-bundled-skills"
    )
    assert cli_marker.is_file() and gateway_marker.is_file(), "opt-out marker missing"
    assert case.run_linking(True) == 0, "linking script failed re-enabling builtins"
    assert not cli_marker.exists() and not gateway_marker.exists(), (
        "stale opt-out marker survived allow=true"
    )


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the extracted Hermes skill linker is the POSIX shell activation",
)
def test_late_blacklist_unlinks_deployed_links_and_keeps_unblacklisted(
    tmp_path: Path,
) -> None:
    """Blacklisting a deployed link removes and suppresses it in both profiles."""
    case = _prepare_case(tmp_path)
    after_home = tmp_path / "after-home"
    after_cli = after_home / ".hermes" / "skills"
    after_gateway = after_home / ".hermes" / "profiles" / "gateway" / "skills"
    after_cli.parent.mkdir(parents=True)
    after_gateway.parent.mkdir(parents=True)
    case.write_registry([], [])
    assert case.run_linking(True, after_cli, after_gateway) == 0, (
        "linking script failed before blacklist change"
    )
    assert (after_cli / "nucleus-vm").is_symlink() and (
        after_gateway / "nucleus-vm"
    ).is_symlink(), "a link was not deployed"
    case.write_registry(["nucleus-vm"], [])
    assert case.run_linking(True, after_cli, after_gateway) == 0, (
        "linking script failed after name blacklisted"
    )
    for skills_dir in (after_cli, after_gateway):
        assert (
            not (skills_dir / "nucleus-vm").exists()
            and not (skills_dir / "nucleus-vm").is_symlink()
        ), "link survived blacklisting"
        assert "nucleus-vm" in _suppressed_lines(skills_dir), (
            f"suppression missing in {skills_dir}"
        )
        assert (skills_dir / "nucleus-policy").is_symlink(), (
            "unblacklisted link was removed"
        )


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the extracted Hermes skill linker is the POSIX shell activation",
)
def test_blacklist_matching_is_case_sensitive_and_appends_exact_entries(
    tmp_path: Path,
) -> None:
    """Differently cased blacklists do not match; exact entries append."""
    case = _prepare_case(tmp_path)
    case_home = tmp_path / "case-home"
    case_cli = case_home / ".hermes" / "skills"
    case_gateway = case_home / ".hermes" / "profiles" / "gateway" / "skills"
    case_cli.parent.mkdir(parents=True)
    case_gateway.parent.mkdir(parents=True)
    for skills_dir in (case_cli, case_gateway):
        target = skills_dir / "risky" / "seed-by-category"
        target.mkdir(parents=True, exist_ok=True)
        (target / "SKILL.md").write_text("name: seed-by-category\n", encoding="utf-8")
        (skills_dir / ".curator_suppressed").write_text(
            "NUCLEUS-VM\nRISKY\n", encoding="utf-8"
        )
    case.write_registry(["NUCLEUS-VM"], ["RISKY"])
    assert case.run_linking(True, case_cli, case_gateway) == 0, (
        "linking script failed with differently cased entries"
    )
    for skills_dir in (case_cli, case_gateway):
        assert (skills_dir / "nucleus-vm").is_symlink(), (
            "differently cased name blacklist matched"
        )
        assert (skills_dir / "risky" / "seed-by-category" / "SKILL.md").is_file(), (
            "differently cased category blacklist matched"
        )
    case.write_registry(["nucleus-vm"], ["risky"])
    assert case.run_linking(True, case_cli, case_gateway) == 0, (
        "linking script failed with exact-case entries"
    )
    for skills_dir in (case_cli, case_gateway):
        lines = _suppressed_lines(skills_dir)
        assert "NUCLEUS-VM" in lines and "nucleus-vm" in lines, (
            f"case-different entry blocked the exact match in {skills_dir}: {lines}"
        )
