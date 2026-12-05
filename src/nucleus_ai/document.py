"""Reading the registry documents ``nucleus ai`` reports on.

The shell entry point asked ``jq`` for every value, so a missing or malformed
document surfaced as a ``jq`` error. This module narrows the same documents in
process and reports the shape it expected, which is the only thing that changes:
the accepted JSON is the same JSON the ``jq`` programs accepted.
"""

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from nucleus.core import jsonio
from nucleus.core.jsonio import JSON
from nucleus_ai import console

"""Public API of this module."""
__all__ = (
    "Digest",
    "Models",
    "Services",
    "compact",
    "digest_for",
    "pretty",
    "read_digests",
    "read_models",
    "read_services",
)


@dataclass(frozen=True, slots=True)
class Models:
    """The model catalog: each profile and the model tags it declares, in file order."""

    profiles: tuple[tuple[str, tuple[str, ...]], ...]

    def get(self, profile: str) -> tuple[str, ...] | None:
        """Return the models ``profile`` declares, or ``None`` when it is absent."""
        for name, models in self.profiles:
            if name == profile:
                return models
        return None


@dataclass(frozen=True, slots=True)
class Digest:
    """One lockfile row: the model name, its tag, and the digest it pinned."""

    name: str
    tag: str
    digest: str


@dataclass(frozen=True, slots=True)
class Services:
    """The services registry, with the two network objects the command reads."""

    document: Mapping[str, JSON]

    def network(self, service: str) -> JSON:
        """Return the whole ``network`` object of ``service``, or ``None``."""
        service_document = self.document.get(service)
        if service_document is None:
            return None
        narrowed = _mapping(service_document, source=f"services.json: {service}")
        return narrowed.get("network")

    def endpoints(self, service: str) -> tuple[tuple[str, str], ...]:
        """Return ``(key, url)`` for every network entry of ``service``, in file order."""
        network = self.network(service)
        if network is None:
            return ()
        source = f"services.json: {service}.network"
        entries: list[tuple[str, str]] = []
        for key, raw in _mapping(network, source=source).items():
            binding = _mapping(raw, source=f"{source}.{key}")
            protocol = _string(
                binding.get("protocol"), source=f"{source}.{key}.protocol"
            )
            host = _string(binding.get("host"), source=f"{source}.{key}.host")
            port = _integer(binding.get("port"), source=f"{source}.{key}.port")
            entries.append((key, f"{protocol}://{host}:{port}"))
        return tuple(entries)

    def default_binding(self, service: str) -> str | None:
        """Return ``host:port`` of the ``default`` network entry, or ``None``."""
        network = self.network(service)
        if network is None:
            return None
        source = f"services.json: {service}.network.default"
        raw = _mapping(network, source=f"services.json: {service}.network").get(
            "default"
        )
        if raw is None:
            return None
        binding = _mapping(raw, source=source)
        host = _string(binding.get("host"), source=f"{source}.host")
        port = _integer(binding.get("port"), source=f"{source}.port")
        return f"{host}:{port}"


def read_models(path: Path) -> Models:
    """Parse the model catalog at ``path``."""
    document = _document(path)
    section = _mapping(document.get("models"), source=f"{path}: models")
    profiles: list[tuple[str, tuple[str, ...]]] = []
    for profile, raw in section.items():
        source = f"{path}: models.{profile}"
        profiles.append((profile, _strings(raw, source=source)))
    return Models(tuple(profiles))


def read_services(path: Path) -> Services:
    """Parse the services registry at ``path``."""
    return Services(_document(path))


def read_digests(path: Path, profile: str) -> tuple[Digest, ...]:
    """Return the lockfile rows pinned for ``profile``, empty when none are pinned."""
    if not path.is_file():
        return ()
    section = _document(path).get("ollama")
    if section is None:
        return ()
    pinned = _mapping(section, source=f"{path}: ollama").get(profile)
    if pinned is None:
        return ()
    rows: list[Digest] = []
    for index, raw in enumerate(_array(pinned, source=f"{path}: ollama.{profile}")):
        row = _mapping(raw, source=f"{path}: ollama.{profile}[{index}]")
        name = _optional_string(row.get("name"))
        tag = _optional_string(row.get("tag"))
        digest = _optional_string(row.get("digest"))
        if name is not None and tag is not None and digest is not None:
            rows.append(Digest(name=name, tag=tag, digest=digest))
    return tuple(rows)


def digest_for(digests: Sequence[Digest], model: str) -> str | None:
    """Return the digest pinned for ``model``, or ``None`` when the lockfile pins none."""
    name, _, tag = model.partition(":")
    if not tag:
        tag = "latest"
    for digest in digests:
        if digest.name == name and digest.tag == tag:
            return digest.digest
    return None


def pretty(value: JSON) -> str:
    """Serialize ``value`` the way ``jq`` pretty-prints it, keys in written order."""
    return json.dumps(value, ensure_ascii=False, indent=2) + "\n"


def compact(value: JSON) -> str:
    """Serialize ``value`` the way ``jq -c`` prints it, keys in written order."""
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")) + "\n"


def _document(path: Path) -> Mapping[str, JSON]:
    """Parse the JSON object at ``path``, reporting an unreadable file as one error."""
    try:
        return _mapping(jsonio.read(path), source=str(path))
    except OSError as failure:
        raise console.AiError(f"cannot read {path}: {failure}") from failure
    except ValueError as failure:
        raise console.AiError(f"cannot parse {path}: {failure}") from failure


def _mapping(value: JSON, *, source: str) -> Mapping[str, JSON]:
    """Return ``value`` as an object, or raise naming what expected one."""
    if not isinstance(value, Mapping):
        raise console.AiError(f"{source}: expected a JSON object")
    # WHY: narrowing the recursive `JSON` alias drops the type arguments of its
    # `Mapping` member, so restore what `isinstance` just proved.
    return cast("Mapping[str, JSON]", value)


def _array(value: JSON, *, source: str) -> Sequence[JSON]:
    """Return ``value`` as an array, or raise naming what expected one."""
    if isinstance(value, str) or not isinstance(value, Sequence):
        raise console.AiError(f"{source}: expected a JSON array")
    # WHY: narrowing the recursive `JSON` alias drops the type arguments of its
    # `Sequence` member, so restore what `isinstance` just proved.
    return cast("Sequence[JSON]", value)


def _string(value: JSON, *, source: str) -> str:
    """Return ``value`` as a string, or raise naming what expected one."""
    if not isinstance(value, str):
        raise console.AiError(f"{source}: expected a JSON string")
    return value


def _optional_string(value: JSON) -> str | None:
    """Return ``value`` when it is a string, ``None`` otherwise."""
    return value if isinstance(value, str) else None


def _integer(value: JSON, *, source: str) -> int:
    """Return ``value`` as an integer, or raise naming what expected one."""
    if not isinstance(value, int) or isinstance(value, bool):
        raise console.AiError(f"{source}: expected a JSON integer")
    return value


def _strings(value: JSON, *, source: str) -> tuple[str, ...]:
    """Return every item of the array ``value`` as a string."""
    return tuple(
        _string(item, source=f"{source}[{index}]")
        for index, item in enumerate(_array(value, source=source))
    )
