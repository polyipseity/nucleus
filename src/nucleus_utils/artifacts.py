"""``artifacts``: deploy a Nix-realised pinned artifact into the USER root.

The ``deploy-models`` verb copies the GGUF files the lockfile's ``qmd`` section
pins into ``<USER root>/models/qmd``, and the ``unpack-corpus`` verb unpacks the
cmudict archive under ``NLTK_DATA/corpora``. Both files arrive as
``pkgs.fetchurl`` derivations, so Nix verified every SRI hash while the
activation was built; these verbs only deploy the bytes and assert both ends
are present. A missing or empty artifact is a hard error, never a warning and
never a fallback to a runtime download.

Windows converges the same lockfile sections by fetching the URLs itself, in
:mod:`nucleus_windows.artifacts`, because that host has no Nix activation to
realise them.

WHY the repeated hash checks: the deploy has to be idempotent, and a repeated
apply must not rewrite a file LibreOffice-style consumers may have open. The
source hash decides, so an updated pin redeploys and an unchanged one does not.
"""

import hashlib
import shutil
import sys
import zipfile
from collections.abc import Mapping
from pathlib import Path

from nucleus.core import cli as core_cli
from nucleus.core import fs, jsonio, output
from nucleus.core.cli import Parsed
from nucleus.core.jsonio import JSON
from nucleus.core.output import Printer
from nucleus_utils.spec import require_action

"""Public API of this module."""
__all__ = ("run",)

"""The mode every deployed model file is given."""
_MODEL_MODE = 0o644

"""The corpus directory, below the NLTK data root, the archive unpacks into."""
_CORPORA = "corpora"

"""The corpus the archive must produce, below that directory."""
_CORPUS = "cmudict"

"""The file the corpus is named by, and the proof the unpack worked."""
_CORPUS_FILE = "cmudict"

"""The marker recording which archive produced the unpacked corpus."""
_MARKER = ".nucleus-sha256"


class ArtifactError(RuntimeError):
    """A pinned artifact cannot be deployed, so the activation must stop."""


def run(parsed: Parsed) -> int:
    """Dispatch one ``artifacts`` verb from the parsed invocation."""
    verb = require_action(parsed, ("deploy-models", "unpack-corpus"))
    printer = Printer(
        command=verb,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )
    try:
        if verb == "deploy-models":
            return _deploy_models(parsed, printer)
        if verb == "unpack-corpus":
            return _unpack_corpus(parsed, printer)
        raise RuntimeError(f"unexpected artifacts command {verb}")
    except (ArtifactError, OSError, zipfile.BadZipFile) as cause:
        return printer.error(str(cause))


def _deploy_models(parsed: Parsed, printer: Printer) -> int:
    """Copy each pinned model file into the model directory it belongs in."""
    directory = Path(core_cli.value(parsed, "model-dir"))
    document = core_cli.value(parsed, "models-json")
    fs.ensure_dir(directory)
    for file, source in _models(document):
        target = directory / file
        if not source.is_file():
            raise ArtifactError(
                f"model source missing at {source}: "
                "the fetchurl derivation was not realised"
            )
        if source.stat().st_size == 0:
            raise ArtifactError(
                f"model source empty at {source}: refusing to deploy an empty artifact"
            )
        if target.is_file() and _digest(target) == _digest(source):
            printer.say(f"{file} already current")
            continue
        shutil.copyfile(source, target)
        target.chmod(_MODEL_MODE)
        if target.stat().st_size == 0:
            raise ArtifactError(
                f"deployed model empty at {target}: "
                "refusing to finish with an empty artifact"
            )
        printer.say(f"deployed {file}")
    printer.done()
    return 0


def _unpack_corpus(parsed: Parsed, printer: Printer) -> int:
    """Unpack the pinned archive into the NLTK data root, once per archive."""
    data = Path(core_cli.value(parsed, "data-dir"))
    source = Path(core_cli.value(parsed, "source-zip"))
    if not source.is_file():
        raise ArtifactError(
            f"source missing at {source}: the fetchurl derivation was not realised"
        )
    if source.stat().st_size == 0:
        raise ArtifactError(
            f"source empty at {source}: refusing to unpack an empty artifact"
        )
    digest = _digest(source)
    corpora = data / _CORPORA
    corpus = corpora / _CORPUS / _CORPUS_FILE
    marker = corpora / _CORPUS / _MARKER
    if (
        _is_present(corpus)
        and marker.is_file()
        and marker.read_text().strip() == digest
    ):
        printer.say(f"cmudict already provisioned at {corpora}")
        printer.done()
        return 0
    fs.ensure_dir(corpora)
    with zipfile.ZipFile(source) as archive:
        archive.extractall(corpora)
    if not _is_present(corpus):
        raise ArtifactError(
            f"cmudict.zip did not produce {_CORPORA}/{_CORPUS}/{_CORPUS_FILE} "
            f"under {data}"
        )
    fs.write_text(marker, f"{digest}\n")
    printer.say(f"unpacked cmudict under {corpora}")
    printer.done()
    return 0


def _models(document: str) -> tuple[tuple[str, Path], ...]:
    """Return each ``(file, source)`` pair the manifest declares.

    Raises:
        ArtifactError: When the document is not an array of those pairs, so a
            malformed manifest never reads as an empty one.
    """
    parsed: JSON = _parse(document)
    if not isinstance(parsed, list):
        raise ArtifactError("model manifest must be a JSON array")
    pairs: list[tuple[str, Path]] = []
    for entry in parsed:
        if not isinstance(entry, Mapping):
            raise ArtifactError(f"model manifest row is not an object: {entry!r}")
        row = dict(entry)
        file = row.get("file")
        source = row.get("source")
        if not isinstance(file, str) or not isinstance(source, str):
            raise ArtifactError(
                f"model manifest row needs a string 'file' and 'source': {entry!r}"
            )
        pairs.append((file, Path(source)))
    return tuple(pairs)


def _parse(document: str) -> JSON:
    """Parse a manifest document, reporting a malformed one as an artifact error.

    Raises:
        ArtifactError: When the document is not JSON.
    """
    try:
        return jsonio.loads(document, source="model manifest")
    except ValueError as cause:
        raise ArtifactError(str(cause)) from cause


def _is_present(path: Path) -> bool:
    """Answer whether ``path`` exists with at least one byte."""
    return path.is_file() and path.stat().st_size > 0


def _digest(path: Path) -> str:
    """Return the SHA-256 of ``path`` in lowercase hexadecimal.

    Raises:
        ArtifactError: When the file cannot be read, because a digest of nothing
            would let an empty file pass as current.
    """
    digest = hashlib.sha256()
    try:
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 256), b""):
                digest.update(chunk)
    except OSError as cause:
        raise ArtifactError(f"cannot hash {path}: {cause}") from cause
    return digest.hexdigest()
