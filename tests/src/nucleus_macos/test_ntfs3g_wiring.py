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


def test_the_gnu_tool_paths_reach_the_build_environment_and_fingerprint() -> None:
    """M4, SED, and GREP name the store tools and gate a rebuild when they change."""
    text = _NTFS3G_NIX.read_text(encoding="utf-8")

    assert 'm4 = "${pkgs.gnum4}/bin/m4";' in text
    assert 'sed = "${pkgs.gnused}/bin/sed";' in text
    assert 'grep = "${pkgs.gnugrep}/bin/grep";' in text
    assert "      m4\n      sed\n      grep\n      clangBin" in text
    assert (
        "            m4\n            sed\n            grep\n            cppFlags"
        in text
    )
