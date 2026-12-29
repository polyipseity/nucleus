"""Tests for the versioned event schema registry and its metadata."""

import json
from collections.abc import Mapping
from typing import cast

import pytest

from nucleus_logs import activity, console, schemas
from tests.scripts_support import REPO_ROOT

"""Public API of this test module (empty)."""
__all__ = ()

"""The expected schema file names under ``src/nucleus_logs/schemas``."""
SCHEMA_FILES = (
    "harness.v1.schema.json",
    "shell.completions.v1.schema.json",
    "shell.git-hook-installation.v1.schema.json",
    "shell.icloud.v1.schema.json",
)

"""The expected event log identities and their schema keys."""
EVENT_LOGS = {
    "harness.events": "harness.v1",
    "shell-completions.events": "shell.completions.v1",
    "shell-git-hook-installation.events": "shell.git-hook-installation.v1",
    "shell-iCloud.events": "shell.icloud.v1",
}

"""The expected plain log identities and their integrations."""
PLAIN_LOGS = {
    "shell-completions": "completions",
    "shell-git-hook-installation": "git-hook-installation",
    "shell-iCloud": "iCloud",
    "shell-shell": "shell",
}

"""The expected schema ids and file names."""
SCHEMA_IDS = {
    "harness.v1": ("harness", 1),
    "shell.completions.v1": ("shell.completions", 1),
    "shell.git-hook-installation.v1": ("shell.git-hook-installation", 1),
    "shell.icloud.v1": ("shell.icloud", 1),
}

"""The draft 2020-12 meta-schema URI the schema files declare."""
DRAFT = "https://json-schema.org/draft/2020-12/schema"


def _document(schema_id: str) -> Mapping[str, object]:
    """Parse the schema file for ``schema_id`` as a JSON object."""
    path = schemas.schema_path(*SCHEMA_IDS[schema_id])
    return cast("Mapping[str, object]", json.loads(path.read_text(encoding="utf-8")))


def test_schema_files_match_the_registry_names() -> None:
    """The schema directory carries exactly the four named versioned files."""
    names = tuple(sorted(path.name for path in schemas.SCHEMA_DIR.iterdir()))
    assert names == SCHEMA_FILES
    assert tuple(sorted(schemas.SCHEMA_VERSIONS)) == (
        "harness",
        "shell.completions",
        "shell.git-hook-installation",
        "shell.icloud",
    )


def test_schema_paths_and_urns_match_the_declared_ids() -> None:
    """Each schema's ``$id`` is its URN, and its meta-schema is draft 2020-12."""
    for schema_id, (namespace, version) in SCHEMA_IDS.items():
        path = schemas.schema_path(namespace, version)
        assert path.is_file()
        document = _document(schema_id)
        assert document["$schema"] == DRAFT
        assert document["$id"] == schemas.urn_for(namespace, version)
        assert schemas.urn_for(namespace, version) == (
            f"urn:nucleus:schemas:event:{namespace}:v{version}"
        )


def test_every_variant_constrains_its_schema_urn_to_the_file_id() -> None:
    """Each ``oneOf`` branch requires ``$schema`` equal to the schema's own URN."""
    for schema_id, (namespace, version) in SCHEMA_IDS.items():
        document = _document(schema_id)
        branches = cast("list[Mapping[str, object]]", document["oneOf"])
        assert branches
        for branch in branches:
            properties = cast(
                "Mapping[str, Mapping[str, object]]", branch["properties"]
            )
            assert properties["$schema"]["const"] == schemas.urn_for(namespace, version)
            assert branch["additionalProperties"] is False


def test_parse_urn_accepts_only_the_declared_prefix_shape() -> None:
    """A URN parses into namespace and version, refusing foreign forms."""
    assert schemas.parse_urn("urn:nucleus:schemas:event:harness:v1") == ("harness", 1)
    assert schemas.parse_urn(
        "urn:nucleus:schemas:event:shell.git-hook-installation:v1"
    ) == ("shell.git-hook-installation", 1)
    assert schemas.parse_urn("urn:other:harness:v1") is None
    assert schemas.parse_urn("urn:nucleus:schemas:event:harness:1") is None


def test_expected_schema_for_log_maps_only_declared_event_identities() -> None:
    """The event identity registry is exact, with no fuzzy suffix inference."""
    for log_name, schema_key in EVENT_LOGS.items():
        assert schemas.expected_schema_for_log(log_name) == schema_key
        assert schemas.EXPECTED_SCHEMAS[log_name] == schema_key
    assert schemas.expected_schema_for_log("harness") is None
    assert schemas.expected_schema_for_log("harness.events.log") is None
    assert schemas.expected_schema_for_log("mystery.events") is None


def test_plain_log_identities_round_trip_their_integrations() -> None:
    """Plain identities map to integrations and back, refusing unknown names."""
    for log_name, integration in PLAIN_LOGS.items():
        assert schemas.integration_for_log(log_name) == integration
        assert schemas.plain_log_for_integration(integration) == log_name
    assert schemas.integration_for_log("app") is None
    assert schemas.plain_log_for_integration("mystery") is None


def test_variant_discrimination_sets_come_from_kind_and_phase() -> None:
    """Each schema's branches discriminate the declared kinds and scan phases."""
    expected_kinds = {
        "harness.v1": {"filter", "approval", "notify", "label"},
        "shell.completions.v1": {"generation", "deployment"},
        "shell.git-hook-installation.v1": {"attempt", "skip"},
        "shell.icloud.v1": {"target", "scan"},
    }
    for schema_id, kinds in expected_kinds.items():
        document = _document(schema_id)
        branches = cast("list[Mapping[str, object]]", document["oneOf"])
        found = {
            cast("Mapping[str, Mapping[str, object]]", branch["properties"])["kind"][
                "const"
            ]
            for branch in branches
        }
        assert found == kinds
    icloud = _document("shell.icloud.v1")
    branches = cast("list[Mapping[str, object]]", icloud["oneOf"])
    phases = set()
    for branch in branches:
        properties = cast("Mapping[str, Mapping[str, object]]", branch["properties"])
        if "phase" in properties:
            phases.add(properties["phase"]["const"])
    assert phases == {"start", "end"}


def test_registry_and_record_schema_ids_agree() -> None:
    """Every fixture record names a registered schema id, and vice versa."""
    assert set(EVENT_LOGS.values()) == set(SCHEMA_IDS)
    record_ids = {record.SCHEMA_ID for _log_name, _schema_id, record in _records()}
    assert record_ids == set(SCHEMA_IDS)


def _records() -> tuple[tuple[str, str, activity.ActivityRecord], ...]:
    """Return one minimal record of each typed class with its schema id."""
    timestamp = "2026-12-29T00:00:00Z"
    items: tuple[tuple[str, str, activity.ActivityRecord], ...] = (
        (
            "shell-iCloud.events",
            "shell.icloud.v1",
            activity.ICloudTarget(timestamp=timestamp, path="/x", outcome="changed"),
        ),
        (
            "shell-iCloud.events",
            "shell.icloud.v1",
            activity.ICloudScan(timestamp=timestamp, phase="start", roots=1),
        ),
        (
            "shell-completions.events",
            "shell.completions.v1",
            activity.CompletionRecord(
                timestamp=timestamp,
                kind="generation",
                target="zsh",
                outcome="changed",
            ),
        ),
        (
            "shell-git-hook-installation.events",
            "shell.git-hook-installation.v1",
            activity.GitHookAttempt(
                timestamp=timestamp, repo="/repo", outcome="installed"
            ),
        ),
        (
            "shell-git-hook-installation.events",
            "shell.git-hook-installation.v1",
            activity.GitHookSkip(timestamp=timestamp, repo="/repo", reason="no-config"),
        ),
        (
            "harness.events",
            "harness.v1",
            activity.HarnessFilter(
                timestamp=timestamp,
                id="f1",
                harness="pi",
                decision="allow",
                source="filter",
            ),
        ),
        (
            "harness.events",
            "harness.v1",
            activity.HarnessApproval(
                timestamp=timestamp,
                id="a1",
                harness="pi",
                decision="allow",
                source="approval",
            ),
        ),
        (
            "harness.events",
            "harness.v1",
            activity.HarnessNotify(
                timestamp=timestamp, id="n1", harness="pi", decision="delivered"
            ),
        ),
        (
            "harness.events",
            "harness.v1",
            activity.HarnessLabel(
                timestamp=timestamp, id="l1", verdict="correct", source="none"
            ),
        ),
    )
    return items


def test_render_columns_match_each_variant() -> None:
    """The renderer carries the exact column list for every schema variant."""
    expected = {
        "harness.v1": {
            "filter": ("timestamp", "kind", "id", "decision", "summary"),
            "approval": ("timestamp", "kind", "id", "decision", "summary"),
            "notify": ("timestamp", "kind", "id", "decision", "summary"),
            "label": ("timestamp", "kind", "id", "decision", "summary"),
        },
        "shell.completions.v1": {
            "generation": ("timestamp", "kind", "target", "outcome", "message"),
            "deployment": ("timestamp", "kind", "target", "outcome", "message"),
        },
        "shell.git-hook-installation.v1": {
            "attempt": ("timestamp", "kind", "repo", "outcome", "message"),
            "skip": ("timestamp", "kind", "repo", "reason"),
        },
        "shell.icloud.v1": {
            "target": ("timestamp", "kind", "path", "outcome", "message"),
            "scan": (
                "timestamp",
                "kind",
                "phase",
                "roots",
                "scanned",
                "changed",
                "unchanged",
                "errors",
            ),
        },
    }
    for schema_id, variants in expected.items():
        render = schemas.render_columns(schema_id)
        assert dict(render) == variants
    with pytest.raises(console.LogsError, match="unknown schema id"):
        schemas.render_columns("mystery.v1")


def test_schema_files_live_under_the_logs_package() -> None:
    """The schema directory is the packaged ``nucleus_logs/schemas`` tree."""
    assert schemas.SCHEMA_DIR == (REPO_ROOT / "src" / "nucleus_logs" / "schemas")
