"""Pin the Windows service entry points and their error statuses."""

from pathlib import Path

import pytest

from nucleus_windows import post_apply, service_entries

"""Public API of this test module (empty)."""
__all__ = ()


"""Every bare switch and the option field it sets."""
_SWITCHES = (
    ("--no-ai-sync", "no_ai_sync"),
    ("--replica-sync", "replica_sync"),
    ("--vm-setup", "vm_setup"),
    ("--no-vm-sync", "no_vm_sync"),
)


def _options(monkeypatch: pytest.MonkeyPatch) -> list[post_apply.Options]:
    """Replace the post-apply sequence with a recorder of its options."""
    recorded: list[post_apply.Options] = []

    def record(
        _repo_root: Path,
        *,
        options: post_apply.Options,
        run: object,
        available: object,
        gc: object,
    ) -> tuple[str, ...]:
        """Record ``options`` and answer no incomplete step."""
        del run, available, gc
        recorded.append(options)
        return ()

    monkeypatch.setattr(post_apply, "post_apply", record)
    return recorded


@pytest.mark.parametrize("flag,attribute", _SWITCHES)
def test_post_apply_accepts_each_bare_switch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    flag: str,
    attribute: str,
) -> None:
    """Every bare post-apply switch parses at the end without needing a value."""
    recorded = _options(monkeypatch)
    assert service_entries.post_apply_main(("--repo-root", str(tmp_path), flag)) == 0
    assert len(recorded) == 1
    assert getattr(recorded[0], attribute) is True


@pytest.mark.parametrize("flag,attribute", _SWITCHES)
def test_post_apply_switch_does_not_consume_a_following_flag(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    flag: str,
    attribute: str,
) -> None:
    """A bare switch never consumes the flag that follows it as its value."""
    recorded = _options(monkeypatch)
    arguments = (flag, "--repo-root", str(tmp_path))
    assert service_entries.post_apply_main(arguments) == 0
    assert len(recorded) == 1
    assert getattr(recorded[0], attribute) is True


def test_post_apply_accepts_all_bare_switches_together(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every bare switch can appear together on one command line."""
    recorded = _options(monkeypatch)
    arguments = (
        "--repo-root",
        str(tmp_path),
        "--no-ai-sync",
        "--replica-sync",
        "--vm-setup",
        "--no-vm-sync",
    )
    assert service_entries.post_apply_main(arguments) == 0
    assert len(recorded) == 1
    options = recorded[0]
    assert options.no_ai_sync
    assert options.replica_sync
    assert options.vm_setup
    assert options.no_vm_sync


@pytest.mark.parametrize(
    "flag",
    tuple(flag for flag, _attribute in _SWITCHES),
)
def test_post_apply_rejects_a_value_for_a_bare_switch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    flag: str,
) -> None:
    """A bare switch takes no value, so a supplied value is a usage error."""
    recorded = _options(monkeypatch)
    assert (
        service_entries.post_apply_main(("--repo-root", str(tmp_path), flag, "true"))
        == 2
    )
    assert recorded == []
    assert "unknown argument: true" in capsys.readouterr().err


@pytest.mark.parametrize(
    "flag",
    tuple(flag for flag, _attribute in _SWITCHES),
)
def test_post_apply_rejects_switch_as_a_valued_flag_value(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    flag: str,
) -> None:
    """A bare switch cannot stand in for the value of a valued flag."""
    recorded = _options(monkeypatch)
    assert service_entries.post_apply_main(("--repo-root", flag)) == 2
    assert recorded == []
    assert "--repo-root requires a value" in capsys.readouterr().err
