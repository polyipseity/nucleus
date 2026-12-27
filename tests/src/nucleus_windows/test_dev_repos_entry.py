"""The ``dev-repos`` entry point converges the assembled user declarations."""

import json
from collections.abc import Iterable, Mapping
from pathlib import Path

import pytest

from nucleus.core import dev_repos as core_dev_repos
from nucleus.core.jsonio import JSON
from nucleus_windows import service_entries

"""Public API of this module."""
__all__: tuple[str, ...] = ()


def _registry(tmp_path: Path, *, home: Path, dev_repos: Mapping[str, object]) -> str:
    """Write a one-user registry tree with ``dev-repos`` declarations."""
    default = tmp_path / "src" / "users" / "default"
    default.mkdir(parents=True, exist_ok=True)
    (default / "profile.json").write_text(
        json.dumps(
            {
                "homeDirectory": {
                    "MacBook": "/Users/shared",
                    "NixOS": "/home/shared",
                    "Windows": "C:\\Users\\shared",
                }
            }
        ),
        encoding="utf-8",
    )
    (default / "dev-repos.json").write_text(
        json.dumps(
            {
                "enable": False,
                "gitHubUsername": "",
                "repositories": [],
                "submoduleDirectories": [],
            }
        ),
        encoding="utf-8",
    )
    user = tmp_path / "src" / "users" / "tester"
    user.mkdir(parents=True, exist_ok=True)
    (user / "profile.json").write_text(
        json.dumps(
            {
                "isPrimary": True,
                "homeDirectory": {
                    "MacBook": str(home),
                    "NixOS": str(home),
                    "Windows": str(home),
                },
            }
        ),
        encoding="utf-8",
    )
    (user / "dev-repos.json").write_text(json.dumps(dev_repos), encoding="utf-8")
    return str(tmp_path)


def _capture(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, object]]:
    """Replace ``dev_repos.converge`` with a recorder and return its calls."""
    calls: list[dict[str, object]] = []

    def converge(
        home: Path,
        repositories: Iterable[Mapping[str, JSON]],
        *,
        enabled: bool,
        submodule_directories: Iterable[Mapping[str, JSON]] = (),
        confine_to_home: bool = False,
        protection: core_dev_repos.Protection | None = None,
        effects: core_dev_repos.Effects | None = None,
        **_kwargs: object,
    ) -> int:
        """Record one convergence call and report no failures."""
        calls.append(
            {
                "home": home,
                "repositories": tuple(repositories),
                "enabled": enabled,
                "submodule_directories": tuple(submodule_directories),
                "confine_to_home": confine_to_home,
                "protection": protection,
                "effects": effects,
            }
        )
        return 0

    monkeypatch.setattr(service_entries.dev_repos, "converge", converge)
    return calls


def test_dev_repos_converges_the_assembled_declarations(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Configured repositories and submodules reach converge with the resolved home."""
    home = tmp_path / "home"
    repo_root = _registry(
        tmp_path,
        home=home,
        dev_repos={
            "enable": True,
            "repositories": [
                {
                    "name": "nucleus",
                    "target": {
                        "MacBook": "/Users/tester/dev/nucleus",
                        "NixOS": "/home/tester/dev/nucleus",
                        "Windows": str(home / "dev" / "nucleus"),
                    },
                    "url": "https://example.com/nucleus.git",
                }
            ],
            "submoduleDirectories": [{"path": "dev/nucleus", "recursive": True}],
        },
    )
    calls = _capture(monkeypatch)

    outcome = service_entries.dev_repos_main(
        [
            "--repo-root",
            repo_root,
            "--user",
            "tester",
            "--enabled",
            "true",
        ]
    )

    assert outcome == 0
    assert len(calls) == 1
    call = calls[0]
    assert call["home"] == home
    assert call["repositories"] == (
        {
            "name": "nucleus",
            "target": str(home / "dev" / "nucleus"),
            "url": "https://example.com/nucleus.git",
        },
    )
    assert call["submodule_directories"] == (
        {"path": "dev/nucleus", "recursive": True},
    )
    assert call["enabled"] is True
    assert call["confine_to_home"] is True
    protection = call["protection"]
    assert isinstance(protection, core_dev_repos.Protection)


def test_dev_repos_rejects_a_malformed_repository_row(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A non-object repository row fails as exit 1 rather than provisioning nothing."""
    home = tmp_path / "home"
    repo_root = _registry(
        tmp_path,
        home=home,
        dev_repos={"repositories": ["dev/nucleus"]},
    )
    calls = _capture(monkeypatch)

    outcome = service_entries.dev_repos_main(
        [
            "--repo-root",
            repo_root,
            "--user",
            "tester",
            "--enabled",
            "true",
        ]
    )

    assert outcome == 1
    assert calls == []
    error = capsys.readouterr().err
    assert "'repositories'" in error
    assert "JSON object" in error
