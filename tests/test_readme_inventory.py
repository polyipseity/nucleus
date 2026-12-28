"""README inventory checks for the consolidated documentation tree."""

import os
from pathlib import Path

from tests.scripts_support import REPO_ROOT

"""Public API of this test module (empty)."""
__all__ = ()

"""The root documentation file, the only README outside explicit exceptions."""
_ROOT_README = "README.md"

"""The README file name the inventory searches for."""
_README_NAME = "README.md"

"""The VM template README exception."""
_TEMPLATE_README = "src/nucleus_vm/templates/README.md"

"""Ephemeral or ignored directory names skipped during the inventory walk."""
_SKIPPED_DIRECTORY_NAMES = frozenset(
    {
        ".git",
        ".mypy_cache",
        ".pi",
        ".pytest_cache",
        ".ruff_cache",
        ".rumdl_cache",
        ".superpowers",
        ".venv",
        "__pycache__",
        "node_modules",
    }
)

"""Relative directories excluded from the main walk and checked as exceptions."""
_EXCEPTION_DIRECTORIES = frozenset(
    {
        "vendor",
        "src/nucleus_vm/templates",
        "src/users/default/agents/skills",
    }
)

"""Allowed README exceptions that are always required outside the main walk."""
_REQUIRED_EXCEPTIONS = frozenset(
    {
        "src/nucleus_vm/templates/README.md",
        "src/users/default/agents/skills/humanizer/README.md",
    }
)

"""Vendor submodules and the README each contributes when initialized."""
_VENDOR_SUBMODULE_READMES = {
    "vendor/Fido": "vendor/Fido/README.md",
    "vendor/qvm-create-windows-qube": "vendor/qvm-create-windows-qube/README.md",
}

"""The deleted README locations composed so this test does not name them literally."""
_DELETED_README_PATHS = tuple(
    f"{directory}/{_README_NAME}" for directory in ("src", "src/users", "scripts")
)


def _is_allowed_readme(relative: str) -> bool:
    """Return whether a repository-relative README path matches an allowed rule."""
    if relative in (_ROOT_README, _TEMPLATE_README):
        return True
    parts = relative.split("/")
    if len(parts) == 3 and parts[0] == "vendor" and parts[2] == _README_NAME:
        return True
    return len(parts) >= 3 and parts[-3] == "skills" and parts[-1] == _README_NAME


def _skipped(name: str, relative_current: str) -> bool:
    """Return whether the inventory walk prunes directory ``name``."""
    if name in _SKIPPED_DIRECTORY_NAMES:
        return True
    relative = name if relative_current == "." else f"{relative_current}/{name}"
    return relative in _EXCEPTION_DIRECTORIES


def _walk_readmes() -> tuple[str, ...]:
    """Return repository-relative README paths outside exception directories."""
    found: list[str] = []
    for current, directories, files in os.walk(REPO_ROOT):
        relative_current = Path(current).relative_to(REPO_ROOT).as_posix()
        directories[:] = sorted(
            name for name in directories if not _skipped(name, relative_current)
        )
        for name in sorted(files):
            if name != _README_NAME:
                continue
            relative = name if relative_current == "." else f"{relative_current}/{name}"
            found.append(relative)
    return tuple(sorted(found))


def _exception_readmes() -> tuple[str, ...]:
    """Return repository-relative README paths inside the exception directories."""
    found: list[str] = []
    for relative_root in sorted(_EXCEPTION_DIRECTORIES):
        root = REPO_ROOT / relative_root
        if not root.is_dir():
            continue
        for current, directories, files in os.walk(root):
            directories[:] = sorted(
                name for name in directories if name not in _SKIPPED_DIRECTORY_NAMES
            )
            for name in sorted(files):
                if name == _README_NAME:
                    found.append(
                        (Path(current) / name).relative_to(REPO_ROOT).as_posix()
                    )
    return tuple(sorted(found))


def _required_exceptions() -> frozenset[str]:
    """Return the README exceptions required in this checkout."""
    # WHY: CI does not fetch submodules, so vendor READMEs are required only
    # when their submodule is initialized (marked by `.git`).
    required = set(_REQUIRED_EXCEPTIONS)
    for submodule, readme in _VENDOR_SUBMODULE_READMES.items():
        if (REPO_ROOT / submodule / ".git").exists():
            required.add(readme)
    return frozenset(required)


def test_only_root_readme_outside_exception_directories() -> None:
    """The main walk finds the root README and no other README files."""
    found = _walk_readmes()
    unexpected = sorted(path for path in found if path != _ROOT_README)
    missing = [] if _ROOT_README in found else [_ROOT_README]
    assert not unexpected and not missing, (
        f"unexpected README files: {unexpected}; missing README files: {missing}"
    )


def test_allowed_readme_exceptions_exist_and_follow_path_rules() -> None:
    """Required README exceptions exist for this checkout and follow path rules."""
    present = set(_exception_readmes())
    missing = sorted(_required_exceptions() - present)
    disallowed = sorted(path for path in present if not _is_allowed_readme(path))
    assert not missing and not disallowed, (
        f"missing README exceptions: {missing}; "
        f"disallowed README paths in exception directories: {disallowed}"
    )


def test_deleted_readme_paths_are_absent() -> None:
    """The old source, users, and scripts README files do not exist."""
    present = [path for path in _DELETED_README_PATHS if (REPO_ROOT / path).exists()]
    assert not present, f"deleted README paths still exist: {present}"


def test_readme_documents_strict_privilege_and_shell_policy() -> None:
    """The root README names the strict flag, launchers, and both policy references."""
    text = (REPO_ROOT / _ROOT_README).read_text(encoding="utf-8")
    for phrase in (
        "`--non-interactive`",
        ".agents/skills/nucleus-policy/references/privilege-policy.md",
        ".agents/skills/nucleus-platform/references/shell-execution-policy.md",
        "scripts/apply.py",
        "scripts/bootstrap.sh",
        "scripts/bootstrap.ps1",
    ):
        assert phrase in text, f"README does not document {phrase!r}"
