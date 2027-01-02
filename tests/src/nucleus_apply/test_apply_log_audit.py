"""Audit coverage for the apply log warning and error records."""

from pathlib import Path

"""Public API of this test module (empty)."""
__all__ = ()

"""The repository root this test reads its fixtures under."""
_REPO_ROOT = Path(__file__).resolve().parents[3]

"""The directory holding the audited log line records and the audit rows."""
_AUDIT_DIR = _REPO_ROOT / "tests" / "fixtures" / "apply-log-audit"

"""The fixture naming each case-sensitive warning and error log line."""
_WARNING_ERROR_LINES = _AUDIT_DIR / "warning-error-lines.tsv"

"""The fixture naming each audit disposition row and the lines it covers."""
_AUDIT_ROWS = _AUDIT_DIR / "audit-rows.tsv"


def _read_records(path: Path) -> list[tuple[str, str]]:
    """Return the first column and remainder of each tab-separated record."""
    records: list[tuple[str, str]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        first, separator, rest = line.partition("\t")
        assert separator == "\t", f"{path}: missing tab separator in {line!r}"
        records.append((first, rest))
    return records


def _warning_error_records() -> list[tuple[int, str]]:
    """Return the audited log line number and text of each marker record."""
    return [(int(number), text) for number, text in _read_records(_WARNING_ERROR_LINES)]


def _audit_line_numbers() -> dict[int, str]:
    """Return every audited line number mapped to its disposition text."""
    dispositions: dict[int, str] = {}
    for numbers, disposition in _read_records(_AUDIT_ROWS):
        for field in numbers.split(","):
            dispositions[int(field)] = disposition
    return dispositions


def test_the_fixture_holds_only_case_sensitive_warning_and_error_lines() -> None:
    """Every fixture record carries one case-sensitive warning or error marker."""
    records = _warning_error_records()
    assert len(records) == 35
    assert len({number for number, _text in records}) == 35
    assert sum("warning:" in text for _number, text in records) == 30
    assert sum("error:" in text for _number, text in records) == 5
    assert all("warning:" in text or "error:" in text for _number, text in records)


def test_every_audited_warning_and_error_line_has_a_disposition_row() -> None:
    """No warning or error record in the audited log fixture lacks an audit row."""
    dispositions = _audit_line_numbers()
    missing = [
        number
        for number, _text in _warning_error_records()
        if number not in dispositions
    ]
    assert missing == []
    assert all(disposition for disposition in dispositions.values())
