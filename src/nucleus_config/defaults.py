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
        ValueError: If ``TEXT`` stops parsing as a JSON object, which no caller
            can recover from because the declaration above is malformed.
    """
    parsed = jsonio.loads(TEXT, source="nucleus_config.defaults")
    if not isinstance(parsed, Mapping):
        raise ValueError(f"nucleus_config.defaults.TEXT is {type(parsed).__name__}")
    # WHY: narrowing the recursive `JSON` alias drops the type arguments of its
    # `Mapping` member, so restore what `isinstance` just proved.
    return cast("Mapping[str, JSON]", parsed)
