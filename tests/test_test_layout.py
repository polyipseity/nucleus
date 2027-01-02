"""Guard that tests mirror the source layout under ``tests/src`` and ``tests/scripts``.

Every test outside ``tests/fixtures/`` and the allowlisted root helpers must
live under ``tests/src`` or ``tests/scripts`` at the path mirroring its source
directory, so ``tests/src/nucleus/core/test_cli.py`` mirrors
``src/nucleus/core/`` and ``tests/scripts/test_apply.py`` mirrors
``scripts/apply.py``. The root holds only shared helpers, fixtures, and named
cross-repo meta-tests; legacy top-level test directories are rejected if they
return.
"""

from pathlib import Path

"""Public API of this test module (empty)."""
__all__ = ()

"""The repository root these tests resolve layout paths under."""
_REPO_ROOT = Path(__file__).resolve().parents[1]

"""Files and directories allowed directly under ``tests/``."""
_ROOT_ALLOWLIST = frozenset(
    {
        "__init__.py",
        "conftest.py",
        "fixtures",
        "lib.nix",
        "scripts",
        "scripts_support.py",
        "src",
        "test_agents_prompt_parity.py",
        "test_anyio_backend.py",
        "test_command_discovery.py",
        "test_dead_reference.py",
        "test_docstrings.py",
        "test_git_executable.py",
        "test_harness_capability_truth.py",
        "test_identity_contract.py",
        "test_manual.py",
        "test_module_exports.py",
        "test_nucleus_app_layout.py",
        "test_package_registration.py",
        "test_readme_inventory.py",
        "test_repo_layout.py",
        "test_script_references.py",
        "test_script_support.py",
        "test_sops_config.py",
        "test_test_layout.py",
        "test_typescript_extensions.py",
        "test_user_coupling.py",
    }
)

"""Legacy tests-root directory names that may not reappear."""
_FORBIDDEN_ROOT_DIRECTORIES = frozenset(
    {"hosts", "integration", "modules", "platforms", "users"}
)

"""Build and cache names the layout walk ignores."""
_IGNORED_NAMES = frozenset({".DS_Store", ".pytest_cache", "__pycache__"})


def _relative(path: Path, repo_root: Path) -> str:
    """Return ``path`` relative to ``repo_root`` with forward slashes."""
    return path.relative_to(repo_root).as_posix()


def _is_forbidden_legacy(name: str) -> bool:
    """Return whether a tests-root directory name is a forbidden legacy path."""
    return name.startswith("nucleus") or name in _FORBIDDEN_ROOT_DIRECTORIES


def _root_violations(tests_root: Path, repo_root: Path) -> list[str]:
    """Return violations for tests-root entries outside the allowlist."""
    violations: list[str] = []
    for entry in sorted(tests_root.iterdir(), key=lambda path: path.name):
        if entry.name in _IGNORED_NAMES or entry.name in _ROOT_ALLOWLIST:
            continue
        offending = _relative(entry, repo_root)
        destination = f"tests/src/{entry.name}{'/' if entry.is_dir() else ''}"
        if entry.is_dir() and _is_forbidden_legacy(entry.name):
            violations.append(
                f"{offending}: forbidden legacy tests directory; expected test "
                f"files under {destination} mirroring src/"
            )
        else:
            violations.append(
                f"{offending}: unexpected tests root entry; expected test files "
                f"under {destination} or an allowlisted root helper/meta-test"
            )
    return violations


def _entry_violations(tests_root: Path, src_root: Path, repo_root: Path) -> list[str]:
    """Return violations for every tests path outside the root and fixtures."""
    violations: list[str] = []
    for path in sorted(tests_root.rglob("*"), key=lambda item: item.as_posix()):
        relative = path.relative_to(tests_root)
        if any(part in _IGNORED_NAMES for part in relative.parts):
            continue
        if relative.parts[0] == "fixtures" or len(relative.parts) == 1:
            continue
        offending = _relative(path, repo_root)
        if relative.parts[0] == "scripts":
            inside = Path(*relative.parts[1:])
            if path.is_dir():
                expected = repo_root / "scripts" / inside
                if not expected.is_dir():
                    violations.append(
                        f"{offending}: no scripts/{inside.as_posix()} source directory"
                    )
                continue
            if inside.name == "__init__.py" and inside.parent == Path("."):
                continue
            if inside.suffix != ".py" or not inside.name.startswith("test_"):
                violations.append(
                    f"{offending}: script tests must be test_<source>.py "
                    "under tests/scripts/"
                )
                continue
            source_name = inside.stem.removeprefix("test_")
            source_parent = repo_root / "scripts" / inside.parent
            if not source_parent.is_dir() or not any(
                item.is_file() and item.name == f"{source_name}.py"
                for item in source_parent.iterdir()
            ):
                source_relative = (inside.parent / f"{source_name}.py").as_posix()
                violations.append(
                    f"{offending}: no matching scripts/{source_relative} source"
                )
            continue
        if relative.parts[0] == "src":
            inside = Path(*relative.parts[1:])
            if inside == Path("__init__.py"):
                continue
            if not path.is_dir() and inside.parent == Path("."):
                violations.append(
                    f"{offending}: test file directly under tests/src; expected "
                    f"tests under a directory mirroring src/"
                )
                continue
            mirrored = src_root / (inside if path.is_dir() else inside.parent)
            if not mirrored.is_dir():
                violations.append(
                    f"{offending}: expected mirrored source directory "
                    f"{_relative(mirrored, repo_root)}/ for "
                    f"tests/src/{inside.as_posix()}"
                )
            continue
        destination = Path("tests/src") / relative
        mirror_parent = src_root / relative.parent
        if mirror_parent.is_dir():
            violations.append(
                f"{offending}: misplaced tests path; expected destination "
                f"{destination.as_posix()}"
            )
        else:
            violations.append(
                f"{offending}: misplaced tests path; expected destination "
                f"{destination.as_posix()} with parent mirror "
                f"{_relative(mirror_parent, repo_root)}/"
            )
    return violations


def _layout_violations(repo_root: Path) -> tuple[str, ...]:
    """Return every tests-layout violation in the checkout at ``repo_root``."""
    tests_root = repo_root / "tests"
    if not tests_root.is_dir():
        return ("tests/: missing tests directory with a mirrored tests/src layout",)
    src_root = repo_root / "src"
    violations = [
        *_root_violations(tests_root, repo_root),
        *_entry_violations(tests_root, src_root, repo_root),
    ]
    return tuple(sorted(set(violations)))


def _write_files(repo_root: Path, paths: tuple[str, ...]) -> None:
    """Create each repository-relative file under ``repo_root`` with empty content."""
    for relative in paths:
        path = repo_root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("", encoding="utf-8")


def test_repository_tests_mirror_src_layout() -> None:
    """The checkout's tests tree follows the mirror layout with no violations."""
    violations = _layout_violations(_REPO_ROOT)
    assert not violations, f"tests layout violations ({len(violations)}): " + "; ".join(
        violations
    )


def test_every_root_allowlist_entry_exists() -> None:
    """No allowlist entry is stale, so the guard cannot hide a missing helper."""
    missing = sorted(
        name for name in _ROOT_ALLOWLIST if not (_REPO_ROOT / "tests" / name).exists()
    )
    assert missing == []


def test_layout_violations_rejects_file_directly_under_tests_src(
    tmp_path: Path,
) -> None:
    """A stray file directly under tests/src is rejected while __init__.py stays allowed."""
    _write_files(
        tmp_path,
        (
            "tests/__init__.py",
            "tests/src/__init__.py",
            "tests/src/test_stray.py",
        ),
    )
    violations = _layout_violations(tmp_path)
    assert any(
        "tests/src/test_stray.py" in violation
        and "directly under tests/src" in violation
        for violation in violations
    ), f"expected stray tests/src violation: {violations}"
    assert not any("tests/src/__init__.py" in violation for violation in violations), (
        f"expected tests/src/__init__.py to be accepted: {violations}"
    )


def test_layout_violations_accepts_mirrored_tests(tmp_path: Path) -> None:
    """A mirrored test under tests/src passes when its source directory exists."""
    _write_files(
        tmp_path,
        (
            "scripts/apply.py",
            "src/nucleus/core/__init__.py",
            "tests/.DS_Store",
            "tests/.pytest_cache/ignored",
            "tests/__init__.py",
            "tests/conftest.py",
            "tests/fixtures/data.txt",
            "tests/lib.nix",
            "tests/scripts/__init__.py",
            "tests/scripts/test_apply.py",
            "tests/scripts_support.py",
            "tests/src/__init__.py",
            "tests/src/nucleus/__init__.py",
            "tests/src/nucleus/core/__pycache__/ignored.pyc",
            "tests/src/nucleus/core/test_ok.py",
            "tests/test_repo_layout.py",
        ),
    )
    assert _layout_violations(tmp_path) == ()


def test_layout_violations_rejects_misplaced_legacy_path(tmp_path: Path) -> None:
    """A legacy tests/nucleus path names its offending file and mirrored destination."""
    _write_files(
        tmp_path,
        (
            "src/nucleus/core/__init__.py",
            "tests/__init__.py",
            "tests/nucleus/core/test_x.py",
            "tests/src/__init__.py",
        ),
    )
    violations = _layout_violations(tmp_path)
    assert any(
        "tests/nucleus/core/test_x.py" in violation
        and "tests/src/nucleus/core/test_x.py" in violation
        for violation in violations
    ), f"expected misplaced-path violation naming source and destination: {violations}"


def test_layout_violations_rejects_unmirrored_source_package(
    tmp_path: Path,
) -> None:
    """A tests/src path whose source directory is missing reports its expected mirror."""
    _write_files(
        tmp_path,
        (
            "src/nucleus/other/__init__.py",
            "tests/__init__.py",
            "tests/src/__init__.py",
            "tests/src/nucleus/missing/test_x.py",
        ),
    )
    violations = _layout_violations(tmp_path)
    assert any(
        "tests/src/nucleus/missing/test_x.py" in violation
        and "src/nucleus/missing/" in violation
        for violation in violations
    ), f"expected missing-mirror violation: {violations}"


def test_layout_violations_rejects_forbidden_legacy_directory(tmp_path: Path) -> None:
    """A legacy tests-root directory is named as forbidden, not merely unexpected."""
    _write_files(
        tmp_path,
        (
            "src/nucleus/core/__init__.py",
            "tests/__init__.py",
            "tests/integration/one-tests.nix",
            "tests/src/__init__.py",
        ),
    )
    violations = _layout_violations(tmp_path)
    assert any(
        "tests/integration: forbidden legacy tests directory" in violation
        and "tests/src/integration/" in violation
        for violation in violations
    ), f"expected forbidden-legacy violation: {violations}"


def test_layout_violations_rejects_unknown_root_test(tmp_path: Path) -> None:
    """An unlisted root test is rejected with its expected tests/src destination."""
    _write_files(
        tmp_path,
        (
            "tests/__init__.py",
            "tests/src/__init__.py",
            "tests/test_mystery.py",
        ),
    )
    violations = _layout_violations(tmp_path)
    assert any(
        "tests/test_mystery.py" in violation
        and "tests/src/test_mystery.py" in violation
        for violation in violations
    ), f"expected root-allowlist violation naming destination: {violations}"


def test_layout_violations_rejects_unmirrored_script_test(tmp_path: Path) -> None:
    """A script test without its scripts source reports the missing source path."""
    _write_files(
        tmp_path,
        (
            "scripts/apply.py",
            "tests/__init__.py",
            "tests/scripts/__init__.py",
            "tests/scripts/test_missing.py",
        ),
    )
    violations = _layout_violations(tmp_path)
    assert any(
        "tests/scripts/test_missing.py" in violation
        and "scripts/missing.py" in violation
        for violation in violations
    ), f"expected unmirrored script test violation: {violations}"


def test_layout_violations_rejects_unmirrored_script_directory(
    tmp_path: Path,
) -> None:
    """A script test directory with no scripts mirror names the missing source."""
    _write_files(
        tmp_path,
        (
            "scripts/apply.py",
            "tests/__init__.py",
            "tests/scripts/__init__.py",
            "tests/scripts/missing/test_apply.py",
        ),
    )
    violations = _layout_violations(tmp_path)
    assert any(
        "tests/scripts/missing/test_apply.py" in violation
        and "scripts/missing/apply.py" in violation
        for violation in violations
    ), f"expected unmirrored script directory violation: {violations}"
    assert "tests/scripts/missing: no scripts/missing source directory" in violations, (
        f"expected missing script directory violation: {violations}"
    )


def test_layout_violations_rejects_script_directory_helper(tmp_path: Path) -> None:
    """A bare helper under tests/scripts is rejected as a script test."""
    _write_files(
        tmp_path,
        (
            "tests/__init__.py",
            "tests/scripts/__init__.py",
            "tests/scripts/helper.py",
        ),
    )
    violations = _layout_violations(tmp_path)
    assert any(
        "tests/scripts/helper.py" in violation
        and "script tests must be test_<source>.py under tests/scripts/" in violation
        for violation in violations
    ), f"expected non-test script helper violation: {violations}"
