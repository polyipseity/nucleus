"""The ntfs-3g build tool path carries the GNU tools its autotools build calls.

The build runs from activation with only the store paths listed in
``buildToolsPath`` on PATH, so a tool the build calls that is not listed falls
back to the system copy, which the host need not have.
"""

import re
from pathlib import Path

"""Public API of this test module (empty)."""
__all__ = ()

"""The repository root, from this file's location."""
_REPO_ROOT = Path(__file__).resolve().parents[3]

"""The host module that declares the ntfs-3g build tool path."""
_NTFS3G_NIX = _REPO_ROOT / "src" / "nucleus_macos" / "host" / "ntfs-3g.nix"

"""The package list inside ``buildToolsPath``."""
_BUILD_TOOLS = re.compile(
    r"buildToolsPath\s*=\s*lib\.makeBinPath\s*\(\s*with pkgs;\s*\[([^\]]*)\]"
)


def test_the_build_tools_provide_gm4_gnused_and_gnugrep() -> None:
    """libtoolize runs ``gm4 --version`` and configure calls GNU sed and grep."""
    listed = _BUILD_TOOLS.search(_NTFS3G_NIX.read_text(encoding="utf-8"))
    assert listed is not None

    tools = set(listed.group(1).split())

    assert {"gnum4", "gnugrep", "gnused"} <= tools


def test_the_gnu_tool_paths_reach_the_build_environment_only() -> None:
    """M4, SED, and GREP name store tools for the build environment, not the fingerprint."""
    text = _NTFS3G_NIX.read_text(encoding="utf-8")

    assert 'm4 = "${pkgs.gnum4}/bin/m4";' in text
    assert 'sed = "${pkgs.gnused}/bin/sed";' in text
    assert 'grep = "${pkgs.gnugrep}/bin/grep";' in text
    assert (
        "            m4\n            sed\n            grep\n            cppFlags"
        in text
    )
    assert "buildFingerprint" not in text
    assert "buildModulePath" not in text


def test_the_nix_expression_exports_the_stable_semantic_inputs() -> None:
    """The fingerprint inputs are source identity, SDK identity, flags, and patches."""
    text = _NTFS3G_NIX.read_text(encoding="utf-8")

    assert 'sourceRevision = "f0e5cb0274e30334dd03aefb4fd5a14c239e6756";' in text
    assert 'sourceHash = "sha256-35c5H2q1/YsKiyFXC/nd5Ax3fngpcGL0J1TkX2Vk+5M=";' in text
    assert "rev = sourceRevision;" in text
    assert "hash = sourceHash;" in text
    assert "sdkIdentity = pkgs.apple-sdk_27.name;" in text
    assert (
        "            sdkIdentity\n            sourceHash\n            sourceRevision\n"
        in text
    )
    assert "builtins.hashString" not in text
    assert "ntfs3gSrc.outPath" not in text


def test_the_impure_fuse_t_link_why_comment_remains() -> None:
    """The fork links fuse-t outside the store, so its WHY comment stays."""
    text = _NTFS3G_NIX.read_text(encoding="utf-8")

    assert "the fork links" in text
    assert "impure dependency" in text
    assert "patches/ntfs-3g-fuse-provider.patch" in text
