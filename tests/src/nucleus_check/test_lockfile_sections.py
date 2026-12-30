"""The lockfile's model and module sections: what they pin, and the schema that decides shape.

``whisper`` and ``deepfilternet`` pin data files no package manager ships, so the
lockfile is the only version pin those weights have and a bare version string
could not carry a content hash. ``psgallery`` is named for the source its entries
come from, because ``pwsh`` is a tool name and a PowerShell check step id that
keeps that spelling elsewhere; its entries are a version string or a
``{version, hash}`` object, because PSGallery has no release-age delay and a
version alone cannot pin the nupkg.

The live-file cases assert only what the schema cannot say: that the file names
the schema step 07 validates it against, that each section still pins something,
and that every model url embeds the revision it records. Entry shape belongs to
the candidate cases, which show the schema rejecting each malformed form; the
live entries are then covered by step 07, which validates this file against that
schema on every run. The candidates run ``check-jsonschema`` through step 07's own
wrapper, because that validator is what "valid" means to the check, and a second
schema engine in the test would be a second answer to one question.
"""

import json
from collections.abc import Mapping
from pathlib import Path

import pytest

from nucleus.core import jsonio
from nucleus.core.jsonio import JSON
from nucleus_check.checks import schema_validation
from nucleus_update import document
from tests.src.nucleus_check.checks._steps import make_context

"""Public API of this test module (empty)."""
__all__ = ()

"""The repository root these tests read the live lockfile through."""
_REPO_ROOT = Path(__file__).resolve().parents[3]

"""The lockfile whose sections these tests answer for."""
_LOCKFILE = "src/lockfiles/lockfile.json"

"""The schema that lockfile names as its own."""
_SCHEMA = "src/lockfiles/lockfile.schema.json"

"""A real SRI SHA256 of ``abc``, as ``nix store prefetch-file`` records it."""
_SRI = "sha256-ungWv48Bz+pBQUDeXa4iI7ADYaOWF3qctBD/YfIAFa0="

"""The upstream commit the model pins below embed in their url."""
_REVISION = "5359861c739e955e79d9a303bcbc70fb988958b1"

"""The file name each model section pins in the schema candidates."""
_MODEL = {
    "whisper": "ggml-base.en.bin",
    "deepfilternet": "DeepFilterNet3_onnx.tar.gz",
}


def _live() -> document.Object:
    """Return the repository's own lockfile document, which must be an object."""
    body = document.as_object(jsonio.read(_REPO_ROOT / _LOCKFILE))
    if body is None:
        raise TypeError(f"{_LOCKFILE} is not a JSON object")
    return body


def _model_pin() -> dict[str, JSON]:
    """Return a complete model pin whose url embeds the revision it records."""
    return {
        "hash": _SRI,
        "revision": _REVISION,
        "url": f"https://example.invalid/resolve/{_REVISION}/model.bin",
    }


def _revises_itself(section: str, pins: Mapping[str, JSON]) -> tuple[str, ...]:
    """Return one problem per model pin whose url does not embed its own revision."""
    problems: list[str] = []
    for name, pin in pins.items():
        revision = document.as_text(document.member(pin, "revision"))
        url = document.as_text(document.member(pin, "url"))
        if not revision:
            problems.append(f"{section}.{name}: no revision recorded")
        elif revision not in url:
            problems.append(f"{section}.{name}: {url} does not embed {revision}")
    return tuple(problems)


def _schema_accepts(tmp_path: Path, section: str, pins: Mapping[str, JSON]) -> bool:
    """Return whether the real schema accepts ``pins`` as the body of ``section``.

    The candidate is the live lockfile with that one section replaced, because
    the schema also requires every other root section; a standalone document
    would be rejected for a reason that is not under test.
    """
    body = dict(_live())
    body[section] = dict(pins)
    candidate = tmp_path / "lockfile.json"
    candidate.write_text(json.dumps(body), encoding="utf-8")
    return (
        schema_validation._validator(
            make_context(tmp_path, number=7),
            ("--schemafile", str(_REPO_ROOT / _SCHEMA), str(candidate)),
        )
        == 0
    )


def test_the_live_lockfile_names_the_schema_beside_it() -> None:
    """Step 07 validates the file against the schema it declares, so it must name one."""
    assert _live().get("$schema") == "./lockfile.schema.json"


@pytest.mark.parametrize("section", tuple(_MODEL))
def test_a_model_section_pins_at_least_one_model(section: str) -> None:
    """An emptied section would unpin the model while the check stayed green."""
    pins = document.deep(_live(), section)
    assert pins is not None, f"{_LOCKFILE} has no {section} section"
    assert pins, f"{section} pins no model"


@pytest.mark.parametrize("section", tuple(_MODEL))
def test_every_model_pin_embeds_its_revision_in_its_url(section: str) -> None:
    """A url on a mutable ref would accept a file the pinned hash then rejects.

    The schema constrains the url scheme and the revision's form, but cannot say
    that one contains the other, so that rule is asserted on the live pins.
    """
    pins = document.deep(_live(), section)
    assert pins is not None, f"{_LOCKFILE} has no {section} section"
    assert _revises_itself(section, pins) == ()


def test_the_psgallery_section_pins_at_least_one_module() -> None:
    """An emptied section would unpin every PowerShell module the check steps need."""
    pins = document.deep(_live(), "psgallery")
    assert pins is not None, f"{_LOCKFILE} has no psgallery section"
    assert pins, "psgallery pins no module"


def test_the_psgallery_section_is_not_named_for_the_pwsh_tool() -> None:
    """The section is named for its source, so the tool name is not a section name."""
    assert "pwsh" not in _live()


@pytest.mark.parametrize("section", tuple(_MODEL))
def test_a_complete_model_pin_validates(tmp_path: Path, section: str) -> None:
    """A ``{url, revision, hash}`` object whose url embeds the revision validates."""
    assert _schema_accepts(tmp_path, section, {_MODEL[section]: _model_pin()})


@pytest.mark.parametrize(
    ("section", "field"),
    [(section, field) for section in _MODEL for field in ("url", "revision", "hash")],
)
def test_a_model_pin_without_a_field_is_rejected(
    tmp_path: Path, section: str, field: str
) -> None:
    """A pin that omits url, revision, or hash loses the part that makes it a pin."""
    pin = _model_pin()
    del pin[field]
    assert not _schema_accepts(tmp_path, section, {_MODEL[section]: pin})


@pytest.mark.parametrize("section", tuple(_MODEL))
def test_a_model_pin_with_a_non_sri_hash_is_rejected(
    tmp_path: Path, section: str
) -> None:
    """A bare hex digest is not the SRI form the model probes decode."""
    pin = _model_pin()
    pin["hash"] = "deadbeef"
    assert not _schema_accepts(tmp_path, section, {_MODEL[section]: pin})


@pytest.mark.parametrize("section", tuple(_MODEL))
def test_a_model_pin_that_is_a_bare_version_string_is_rejected(
    tmp_path: Path, section: str
) -> None:
    """A version string cannot carry a content hash, so the schema refuses it."""
    assert not _schema_accepts(tmp_path, section, {_MODEL[section]: "1.5.0"})


@pytest.mark.parametrize(
    "pins",
    ({"Pester": "6.2.0"}, {"Pester": {"hash": _SRI, "version": "6.2.0"}}),
    ids=("plain", "object"),
)
def test_the_two_psgallery_forms_validate(
    tmp_path: Path, pins: Mapping[str, JSON]
) -> None:
    """A version string and a ``{version, hash}`` object are both accepted forms."""
    assert _schema_accepts(tmp_path, "psgallery", pins)


@pytest.mark.parametrize("field", ("hash", "version"))
def test_a_psgallery_object_without_a_field_is_rejected(
    tmp_path: Path, field: str
) -> None:
    """The object form pins the nupkg hash and the version together."""
    pin: dict[str, JSON] = {"hash": _SRI, "version": "6.2.0"}
    del pin[field]
    assert not _schema_accepts(tmp_path, "psgallery", {"Pester": pin})


def test_a_psgallery_object_with_a_non_sri_hash_is_rejected(tmp_path: Path) -> None:
    """The hash pins the nupkg by SHA256, so a bare digest is not a pin."""
    assert not _schema_accepts(
        tmp_path, "psgallery", {"Pester": {"hash": "deadbeef", "version": "6.2.0"}}
    )
