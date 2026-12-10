"""``artifacts``: deploy a Nix-realised pinned artifact into the USER root.

Two POSIX activation steps did this: ``provision-qmd-models.sh`` copied the
GGUF files the lockfile's ``qmd`` section pins into ``<USER root>/models/qmd``,
and ``provision-nltk-corpus.sh`` unpacked the cmudict archive under
``NLTK_DATA/corpora``. Both files arrive as ``pkgs.fetchurl`` derivations, so Nix
verified every SRI hash while the activation was built; these verbs only deploy
the bytes and assert both ends are present. A missing or empty artifact is a
hard error, never a warning and never a fallback to a runtime download.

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
from collections.abc import Callable, Mapping
from pathlib import Path

from nucleus.core import fs, jsonio, output
from nucleus.core.jsonio import JSON
from nucleus.core.output import Printer
from nucleus_utils import usage
from nucleus_utils.console import error

"""Public API of this module."""
__all__ = ("run",)

"""The mode ``install -m 644`` gave every deployed model file."""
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


def run(args: tuple[str, ...]) -> int:
    """Dispatch one ``artifacts`` verb and return its exit code.

    A bare invocation and ``-h``/``--help`` print the verb usage and exit 0, and
    an unknown verb is refused with status 1. A deploy that cannot finish reports
    why through the F1 grammar and exits 1, which is what the script's ``die``
    call did.
    """
    if not args or args[0] in ("-h", "--help"):
        sys.stdout.write(usage.ARTIFACTS)
        return 0
    verb = args[0]
    handler = _HANDLERS.get(verb)
    if handler is None:
        error(f"unknown verb: {verb}")
        sys.stderr.write(usage.ARTIFACTS)
        return 1
    printer = Printer(
        command=verb,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )
    try:
        return handler(args[1:], printer)
    except (ArtifactError, OSError, zipfile.BadZipFile) as cause:
        return printer.error(str(cause))


def _deploy_models(args: tuple[str, ...], printer: Printer) -> int:
    """Copy each pinned model file into the model directory it belongs in.

    Raises:
        ArtifactError: When a source is missing or empty, or the copy lands
            empty. An empty model would be loaded as a corrupt one at run time,
            so it never reaches the target directory.
    """
    directory_text, document = _arguments(args, 2, "deploy-models")
    directory = Path(directory_text)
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


def _unpack_corpus(args: tuple[str, ...], printer: Printer) -> int:
    """Unpack the pinned archive into the NLTK data root, once per archive.

    Raises:
        ArtifactError: When the source is missing or empty, or the archive does
            not produce the corpus its consumer reads.
    """
    data_text, source_text = _arguments(args, 2, "unpack-corpus")
    data = Path(data_text)
    source = Path(source_text)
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
    """Return the SHA-256 of ``path`` in hexadecimal, as ``sha256sum`` printed it.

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


def _arguments(args: tuple[str, ...], count: int, verb: str) -> tuple[str, ...]:
    """Return exactly ``count`` arguments, or report the verb's usage.

    Raises:
        ArtifactError: When the count differs, so a verb never half-deploys.
    """
    if len(args) != count:
        raise ArtifactError(f"usage: nucleus utils artifacts {_USAGES[verb]}")
    return args


"""The argument line each verb accepts, as its usage block prints it."""
_USAGES: Mapping[str, str] = {
    "deploy-models": "deploy-models <model-dir> <models-json>",
    "unpack-corpus": "unpack-corpus <data-dir> <source-zip>",
}

"""The verbs this command dispatches, keyed by the token a caller writes."""
_HANDLERS: Mapping[str, Callable[[tuple[str, ...], Printer], int]] = {
    "deploy-models": _deploy_models,
    "unpack-corpus": _unpack_corpus,
}
