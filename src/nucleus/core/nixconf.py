"""Merge the Nix configuration every nucleus child receives.

A caller's ``NIX_CONFIG`` may carry settings the host depends on, so this
merges into it instead of replacing it: inherited lines keep their order, the
required features are added to an existing ``experimental-features`` line or a
new line, and ``min-free = 0`` is added unless the caller already sets
``min-free``.
"""

"""Public API of this module."""
__all__ = ("nix_config",)

"""The Nix features every nucleus child needs enabled."""
_REQUIRED_NIX_FEATURES = ("nix-command", "flakes")

"""The Nix setting that carries those features."""
_NIX_FEATURES_KEY = "experimental-features"

"""The setting that disables Nix automatic GC for the child."""
_NIX_FREE_KEY = "min-free"

"""The ``min-free`` value every nucleus child applies unless the caller sets one."""
_NIX_FREE_VALUE = "0"


def nix_config(inherited: str | None) -> str:
    """Return ``inherited`` with the required features and ``min-free`` added.

    Every inherited setting survives verbatim and in order. The required
    features are merged into an existing ``experimental-features`` line so the
    caller's extra features stay enabled; ``min-free = 0`` is added only when
    the caller names no ``min-free`` of its own.
    """
    required = " ".join(_REQUIRED_NIX_FEATURES)
    if inherited is None or not inherited.strip():
        return f"{_NIX_FEATURES_KEY} = {required}\n{_NIX_FREE_KEY} = {_NIX_FREE_VALUE}"
    lines = inherited.splitlines()
    for index, line in enumerate(lines):
        key, separator, value = line.partition("=")
        if not separator or key.strip() != _NIX_FEATURES_KEY:
            continue
        features = value.split()
        missing = [item for item in _REQUIRED_NIX_FEATURES if item not in features]
        if not missing:
            return _with_free_threshold("\n".join(lines))
        lines[index] = f"{_NIX_FEATURES_KEY} = {' '.join([*features, *missing])}"
        return _with_free_threshold("\n".join(lines))
    return _with_free_threshold(
        f"{inherited.rstrip()}\n{_NIX_FEATURES_KEY} = {required}"
    )


def _with_free_threshold(config: str) -> str:
    """Return ``config`` with ``min-free = 0`` unless it names ``min-free``."""
    if _NIX_FREE_KEY in {
        line.partition("=")[0].strip() for line in config.splitlines()
    }:
        return config
    return f"{config.rstrip()}\n{_NIX_FREE_KEY} = {_NIX_FREE_VALUE}"
