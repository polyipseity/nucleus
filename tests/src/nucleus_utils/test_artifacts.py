"""Behaviour of ``artifacts``: the pinned model and corpus deploy verbs."""

import json
import sys
import zipfile
from pathlib import Path

import pytest

from nucleus_utils import artifacts
from tests.scripts_support import REPO_ROOT
from tests.src.nucleus_utils.support import invoke_utils

"""Public API of this test module (empty)."""
__all__: tuple[str, ...] = ()

"""The Nix authoring reference recording the refetch repair path."""
_REPAIR_GUIDANCE = (
    REPO_ROOT / ".agents/skills/nucleus-platform/references/nix-authoring.md"
)

"""The three model files the qmd lockfile pins."""
MODELS = (
    "embeddinggemma-300M-Q8_0.gguf",
    "qmd-query-expansion-1.7B-q4_k_m.gguf",
    "qwen3-reranker-0.6b-q8_0.gguf",
)


def _sources(directory: Path) -> Path:
    """Write one fixture file per pinned model and return their directory."""
    directory.mkdir(parents=True)
    for name in MODELS:
        (directory / name).write_text(f"GGUF fixture {name}\n")
    return directory


def _manifest(sources: Path) -> str:
    """Return the manifest document naming every fixture source."""
    return json.dumps(
        [{"file": name, "source": str(sources / name)} for name in MODELS]
    )


def test_deploy_copies_every_pinned_model(tmp_path: Path) -> None:
    """Each row lands in the model directory with the source's bytes."""
    sources = _sources(tmp_path / "store")
    target = tmp_path / "models" / "qmd"
    assert (
        invoke_utils(artifacts, ("deploy-models", str(target), _manifest(sources))) == 0
    )
    for name in MODELS:
        assert (target / name).read_bytes() == (sources / name).read_bytes()
    # WHY: POSIX permission bits do not exist on Windows, which reports 0o666.
    if sys.platform != "win32":
        assert (target / MODELS[0]).stat().st_mode & 0o777 == 0o644


def test_deploy_is_idempotent(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An unchanged target is reported as current rather than rewritten."""
    sources = _sources(tmp_path / "store")
    target = tmp_path / "models"
    assert (
        invoke_utils(artifacts, ("deploy-models", str(target), _manifest(sources))) == 0
    )
    before = (target / MODELS[0]).stat().st_mtime_ns
    capsys.readouterr()
    assert (
        invoke_utils(artifacts, ("deploy-models", str(target), _manifest(sources))) == 0
    )
    assert "already current" in capsys.readouterr().out
    assert (target / MODELS[0]).stat().st_mtime_ns == before


def test_deploy_rewrites_a_target_whose_hash_differs(tmp_path: Path) -> None:
    """A changed pin replaces the deployed bytes."""
    sources = _sources(tmp_path / "store")
    target = tmp_path / "models"
    target.mkdir()
    (target / MODELS[0]).write_text("stale\n")
    assert (
        invoke_utils(artifacts, ("deploy-models", str(target), _manifest(sources))) == 0
    )
    assert (target / MODELS[0]).read_bytes() == (sources / MODELS[0]).read_bytes()


def test_a_missing_source_is_an_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An unrealised fetchurl derivation stops the activation."""
    document = json.dumps([{"file": "x.gguf", "source": str(tmp_path / "absent.gguf")}])
    assert (
        invoke_utils(artifacts, ("deploy-models", str(tmp_path / "models"), document))
        == 1
    )
    assert "model source missing" in capsys.readouterr().err


def test_an_empty_source_is_an_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An empty artifact is refused rather than deployed."""
    empty = tmp_path / "empty.gguf"
    empty.write_text("")
    document = json.dumps([{"file": "x.gguf", "source": str(empty)}])
    assert (
        invoke_utils(artifacts, ("deploy-models", str(tmp_path / "models"), document))
        == 1
    )
    assert "model source empty" in capsys.readouterr().err


def test_an_empty_copy_is_an_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The post-copy size assert fires when a copy lands nothing."""
    sources = _sources(tmp_path / "store")

    def truncating(source: Path, target: Path) -> None:
        """Stand in for a copy that produced no bytes."""
        Path(target).write_bytes(b"")

    monkeypatch.setattr("nucleus_utils.artifacts.shutil.copyfile", truncating)
    assert (
        invoke_utils(
            artifacts, ("deploy-models", str(tmp_path / "models"), _manifest(sources))
        )
        == 1
    )
    assert "deployed model empty" in capsys.readouterr().err


def test_a_malformed_manifest_is_an_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A manifest that is not an array of pairs never reads as empty."""
    assert (
        invoke_utils(artifacts, ("deploy-models", str(tmp_path), '{"file": "x"}')) == 1
    )
    assert "must be a JSON array" in capsys.readouterr().err


def _archive(path: Path, entries: dict[str, str]) -> Path:
    """Write a zip file holding ``entries`` and return its path."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as archive:
        for name, text in entries.items():
            archive.writestr(name, text)
    return path


def test_unpack_places_the_corpus_under_corpora(tmp_path: Path) -> None:
    """The archive's cmudict directory lands where NLTK looks for it."""
    source = _archive(
        tmp_path / "corpus.zip",
        {"cmudict/cmudict": "HELLO  HH AH LOW\n", "cmudict/README": "fixture\n"},
    )
    data = tmp_path / "nltk"
    assert invoke_utils(artifacts, ("unpack-corpus", str(data), str(source))) == 0
    assert (data / "corpora" / "cmudict" / "cmudict").read_text() == (
        "HELLO  HH AH LOW\n"
    )
    marker = data / "corpora" / "cmudict" / ".nucleus-sha256"
    assert len(marker.read_text().strip()) == 64


def test_unpack_skips_a_repeat_apply(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A marker matching the archive leaves the unpacked corpus alone."""
    source = _archive(tmp_path / "corpus.zip", {"cmudict/cmudict": "HELLO\n"})
    data = tmp_path / "nltk"
    assert invoke_utils(artifacts, ("unpack-corpus", str(data), str(source))) == 0
    corpus = data / "corpora" / "cmudict" / "cmudict"
    before = corpus.stat().st_mtime_ns
    capsys.readouterr()
    assert invoke_utils(artifacts, ("unpack-corpus", str(data), str(source))) == 0
    assert "already provisioned" in capsys.readouterr().out
    assert corpus.stat().st_mtime_ns == before


def test_unpack_reruns_when_the_archive_changed(tmp_path: Path) -> None:
    """A different archive hash replaces the corpus."""
    source = _archive(tmp_path / "corpus.zip", {"cmudict/cmudict": "FIRST\n"})
    data = tmp_path / "nltk"
    assert invoke_utils(artifacts, ("unpack-corpus", str(data), str(source))) == 0
    changed = _archive(tmp_path / "changed.zip", {"cmudict/cmudict": "SECOND\n"})
    assert invoke_utils(artifacts, ("unpack-corpus", str(data), str(changed))) == 0
    assert (data / "corpora" / "cmudict" / "cmudict").read_text() == "SECOND\n"


def test_a_missing_archive_is_an_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An unrealised archive is a hard error, not a skipped step."""
    assert (
        invoke_utils(
            artifacts,
            ("unpack-corpus", str(tmp_path / "nltk"), str(tmp_path / "no.zip")),
        )
        == 1
    )
    assert "source missing" in capsys.readouterr().err


def test_an_empty_archive_is_an_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An archive with no bytes is refused."""
    empty = tmp_path / "empty.zip"
    empty.write_text("")
    assert (
        invoke_utils(artifacts, ("unpack-corpus", str(tmp_path / "nltk"), str(empty)))
        == 1
    )
    assert "source empty" in capsys.readouterr().err


def test_an_archive_without_the_corpus_is_an_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A layout the consumer cannot read is reported after the unpack."""
    source = _archive(tmp_path / "wrong.zip", {"cmudict.txt": "not a directory\n"})
    assert (
        invoke_utils(artifacts, ("unpack-corpus", str(tmp_path / "nltk"), str(source)))
        == 1
    )
    assert "did not produce corpora/cmudict/cmudict" in capsys.readouterr().err


def test_a_malformed_archive_is_an_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Bytes that are not a zip are reported rather than raised."""
    broken = tmp_path / "broken.zip"
    broken.write_text("not a zip\n")
    assert (
        invoke_utils(artifacts, ("unpack-corpus", str(tmp_path / "nltk"), str(broken)))
        == 1
    )
    assert "not a zip" in capsys.readouterr().err


def test_an_unknown_verb_exits_non_zero(capsys: pytest.CaptureFixture[str]) -> None:
    """A mistyped verb reports itself instead of deploying nothing."""
    assert invoke_utils(artifacts, ("deploy-models-v2",)) == 2
    assert "unknown command 'deploy-models-v2'" in capsys.readouterr().err


def test_repair_guidance_records_the_rerun_path() -> None:
    """The Nix guide says a corrupt provisioned artifact is repaired by a rerun."""
    text = _REPAIR_GUIDANCE.read_text(encoding="utf-8")
    assert "repair a corrupt provisioned artifact" in text
    assert "rerun of the provision" in text
