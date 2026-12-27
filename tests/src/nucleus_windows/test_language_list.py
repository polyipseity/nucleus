"""The Windows input language list and the comparison that gates its rewrite."""

import pytest

from nucleus.core import process
from nucleus_windows import language_list, service_entries

"""Public API of this module."""
__all__: tuple[str, ...] = ()


def _completed(ok: bool, stdout: str = "") -> process.Completed:
    """Return a captured result standing in for a PowerShell call."""
    return process.Completed(
        argv=("powershell",), returncode=0 if ok else 1, stdout=stdout, stderr=""
    )


def test_the_desired_list_is_english_then_cangjie(tmp_path):
    """The list this host should carry is fixed, in order."""
    assert [language.tag for language in language_list.DESIRED] == [
        "en-US",
        "zh-Hant-HK",
    ]
    assert language_list.DESIRED[1].tips == (language_list._CANGJIE_TIP,)


def test_matching_lists_need_no_rewrite():
    """An already correct list is left alone."""
    written = []

    def write():
        """Record a write that should not happen."""
        written.append(True)
        return _completed(True)

    language_list.converge(
        enabled=True,
        read=lambda: language_list.DESIRED,
        write=write,
    )
    assert written == []


def test_a_differing_list_is_rewritten():
    """A list carrying other languages is rewritten."""
    written = []

    def write():
        """Record the write."""
        written.append(True)
        return _completed(True)

    language_list.converge(
        enabled=True,
        read=lambda: (language_list.Language(tag="en-GB"),),
        write=write,
    )
    assert written == [True]


def test_the_order_of_tips_matters():
    """The comparison is order-sensitive, because Windows keeps the order."""
    first = language_list.Language(tag="zh-Hant-HK", tips=("a", "b"))
    second = language_list.Language(tag="zh-Hant-HK", tips=("b", "a"))
    assert not language_list.matches((first,), (second,))


def test_a_longer_current_list_does_not_match():
    """A list with an extra language needs rewriting."""
    current = (*language_list.DESIRED, language_list.Language(tag="fr-FR"))
    assert not language_list.matches(current, language_list.DESIRED)


def test_a_failed_write_raises():
    """A refusal to set the list stops the apply."""
    with pytest.raises(RuntimeError, match="Set-WinUserLanguageList failed"):
        language_list.converge(
            enabled=True,
            read=lambda: (),
            write=lambda: _completed(False),
        )


def test_disable_does_not_even_read():
    """The disabled path touches nothing."""
    language_list.converge(
        enabled=False,
        read=lambda: pytest.fail("must not read"),
        write=lambda: pytest.fail("must not write"),
    )


def test_parse_reads_a_single_object_and_a_list():
    """``ConvertTo-Json`` answers one object for a single entry."""
    one = {"LanguageTag": "en-US", "InputMethodTips": []}
    two = [one, {"LanguageTag": "zh-Hant-HK", "InputMethodTips": ["tip"]}]
    assert language_list.parse(one) == (language_list.Language(tag="en-US"),)
    assert [item.tag for item in language_list.parse(two)] == ["en-US", "zh-Hant-HK"]


def test_parse_refuses_an_entry_without_a_tag():
    """A malformed answer never reads as an empty list."""
    with pytest.raises(ValueError, match="carries no LanguageTag"):
        language_list.parse({"InputMethodTips": []})


def test_language_list_main_reports_a_malformed_entry(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A non-object language entry fails as exit 1, not a TypeError."""
    monkeypatch.setattr(
        language_list, "_powershell", lambda _script, **kwargs: _completed(True, "[1]")
    )
    assert service_entries.language_list_main(["--enabled", "true"]) == 1
    assert "language entry is not an object" in capsys.readouterr().err
