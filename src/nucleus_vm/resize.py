"""``resize``: grow the writable disk, or shrink it with an explicit opt-in.

The disk's virtual size changes only by resizing the image itself, and shrinking
can destroy data beyond the new end of the image, so ``--allow-shrink`` is
required before ``qemu-img resize`` is ever passed ``--shrink``.
"""

import sys

from nucleus_vm import console, context, disk, manifest, tools
from nucleus_vm.options import Options
from nucleus_vm.sizes import parse_size

"""Public API of this module."""
__all__ = ("run",)


def run(options: Options) -> int:
    """Resize the writable disk named by ``<vm> <size>``."""
    resolved = context.build(options)
    tools.require("qemu-img")
    if len(options.arguments) != 2:
        console.error(
            "resize requires a VM name and a size "
            "(e.g. 'nucleus vm resize NixOS 64GB')",
            show_usage=True,
        )
    vm = manifest.require(resolved.vms, options.arguments[0])
    size = parse_size(options.arguments[1])
    target = resolved.disk(vm.id)
    if not target.is_file():
        console.error(
            f"writable disk not found for '{vm.id}': {target} "
            "(run 'nucleus vm setup' first)"
        )
    old_size = disk.virtual_size(target)
    if size <= old_size and not options.allow_shrink:
        console.error(
            "shrink requires --allow-shrink "
            f"(current {old_size} bytes, target {size} bytes)"
        )
    running = manifest.running_ids(resolved.host, platform=sys.platform)
    if vm.id in running:
        console.error(f"VM '{vm.id}' is running; stop it before resizing")
    disk.resize(target, size, shrink=size < old_size)
    console.say(f"resized '{vm.id}' disk: {old_size} -> {size} bytes")
    console.done()
    return 0
