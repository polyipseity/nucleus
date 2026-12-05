"""The Python steps, as one readable table from step number to body.

Each module beside this one implements a step; this table is the only place the
numbers, ids, and display names live, so the registry order, the
``--list-steps`` output, and the modules cannot drift apart. The order is the
order ``--list-steps`` prints and the order a run dispatches, which is what the
shell step files' ``NN-`` prefixes decided.
"""

from nucleus_test.checks import nix_tests as nix_tests
from nucleus_test.checks import powershell_lint as powershell_lint
from nucleus_test.checks import (
    script_and_framework_tests as script_and_framework_tests,
)
from nucleus_test.checks import system_config_eval as system_config_eval
from nucleus_test.registration import registered

"""Public API of this module: the populated registry, read by the runner."""
__all__ = ("registered",)
