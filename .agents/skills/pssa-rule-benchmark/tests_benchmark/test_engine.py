"""The engine's catalogue: which rules the bundled settings select."""

from pssa_rule_benchmark.engine import Catalog, RuleInfo

"""Public API of this test module (empty)."""
__all__ = ()


def _catalog(
    rules: tuple[RuleInfo, ...],
    *,
    severities: tuple[str, ...] = ("Error", "Warning", "Information"),
    excluded: tuple[str, ...] = (),
) -> Catalog:
    """Return a catalogue over ``rules`` with the given settings."""
    return Catalog(
        powershell_version="7.6.6",
        analyzer_version="1.25.0",
        severities=severities,
        excluded_rules=excluded,
        rules=rules,
    )


def test_excluded_rule_is_not_enabled() -> None:
    """A rule the bundled settings exclude is not part of the task matrix."""
    catalog = _catalog(
        (RuleInfo(name="PSUseBOMForUnicodeEncodedFile", severity="Warning"),),
        excluded=("PSUseBOMForUnicodeEncodedFile",),
    )
    assert catalog.enabled() == ()


def test_rule_outside_the_enabled_severities_is_not_enabled() -> None:
    """Severity is a second filter, and it selects on the rule's own severity."""
    catalog = _catalog(
        (RuleInfo(name="InformationOnly", severity="Information"),),
        severities=("Error", "Warning"),
    )
    assert catalog.enabled() == ()


def test_enabled_rules_are_sorted_by_name() -> None:
    """The task matrix is built from a name-ordered list, whatever the module says."""
    catalog = _catalog(
        (
            RuleInfo(name="PSUseCmdletCorrectly", severity="Warning"),
            RuleInfo(name="PSAvoidUsingCmdletAliases", severity="Warning"),
        )
    )
    assert [rule.name for rule in catalog.enabled()] == [
        "PSAvoidUsingCmdletAliases",
        "PSUseCmdletCorrectly",
    ]
