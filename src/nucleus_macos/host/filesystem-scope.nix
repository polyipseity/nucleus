# src/nucleus_macos/host/filesystem-scope.nix: Documents host filesystem policy; no managed options.
#
# WHY: nix-darwin cannot repartition or reformat APFS volumes during
# nucleus apply. APFS (and legacy HFS+ local folders) are the desired macOS
# defaults: see .agents/instructions/host-filesystem-scope.instructions.md.
#
# /nix is materialised via /etc/synthetic.conf during nucleus bootstrap
# (ensure_macos_nix_mount in src/nucleus_bootstrap/posix.py), not during apply.
#
# Removable NTFS read-write is managed via ntfs-3g built against fuse-t, plus
# Mounty for auto-mounting (homebrew.nix, ntfs-3g.nix).
{ ... }: { }
