"""The shipped runtime-configuration defaults and the text they were declared in.

``TEXT`` is byte-identical to the ``DEFAULTS`` heredoc ``scripts/config.sh``
carried: a host with no config file prints it verbatim, and ``jq`` never
reformatted it, so the fallback keeps its inline arrays. ``document`` parses the
same text, so the shipped values have one declaration.
"""

from collections.abc import Mapping
from typing import cast

from nucleus.core import jsonio
from nucleus.core.jsonio import JSON
from nucleus_config import console

"""Public API of this module."""
__all__ = ("TEXT", "document")

"""The fallback document, byte-identical to the shell's heredoc."""
TEXT = """{
  "applyHistoryLimit": 256,
  "camilladsp": {
    "enable": true,
    "heartbeat": true
  },
  "harness-approval": {
    "sources": ["prompt", "hermes"],
    "timeout-seconds": {
      "hermes": 300,
      "prompt": 600
    }
  },
  "harness-drive": {
    "enable": true
  },
  "harness-notify": {
    "enable": true,
    "channels": ["telegram", "ntfy", "discord"],
    "max-chars": 1200
  },
  "sandbox-context": {
    "inject-on-change": true
  }
}"""


def document() -> Mapping[str, JSON]:
    """Return the shipped defaults as the object a merge starts from.

    Raises:
        console.ConfigError: If ``TEXT`` stops parsing as a JSON object. No
            caller can recover from a malformed declaration, so it surfaces as
            the command's own one-line error instead of a traceback.
    """
    try:
        parsed = jsonio.loads(TEXT, source="nucleus_config.defaults")
    except ValueError as error:
        raise console.ConfigError(str(error)) from error
    if not isinstance(parsed, Mapping):
        raise console.ConfigError(
            f"nucleus_config.defaults.TEXT is not a JSON object, found {type(parsed).__name__}"
        )
    # WHY: narrowing the recursive `JSON` alias drops the type arguments of its
    # `Mapping` member, so restore what `isinstance` just proved.
    return cast("Mapping[str, JSON]", parsed)
