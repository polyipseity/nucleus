"""Shared repository-policy path inventories.

The pattern and data-driven policy steps read these paths, so a path that moves
has one definition to update. The removed-skip inventory is one tuple: directory
entries end with a slash, which is both the scoped path prefix and the
whole-tree pathspec once the slash is stripped.
"""

"""Public API of this module."""
__all__ = ("RELEASE_AGES", "REMOVED_SKIP_PATHS")

# check-suppress:config-method: read at runtime by the check that compares the
# declared ages against the package managers' own settings; nothing is deployed
# to a host path, so there is no symlink, merge or writable-copy decision here.
"""The declarative release ages both package managers are checked against."""
RELEASE_AGES = "src/nucleus_check/release-ages.json"

"""The directory and file paths the removed-skip scan reads."""
REMOVED_SKIP_PATHS = (
    "scripts/",
    "src/nucleus/core/merge_harness_models.py",
    "src/nucleus_ai/litellm_aliases.py",
    "src/nucleus_check/instruction_byte_cap.py",
    "src/nucleus_macos/wallpaper_store.py",
    "src/nucleus_utils/shell/",
    "src/nucleus_utils/trust_pi.py",
    "src/nucleus_utils/trust_vscode.py",
    "tests/",
)
