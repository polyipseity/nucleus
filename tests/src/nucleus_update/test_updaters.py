"""One updater at a time, with every child answered from the recorder."""

import json
import os
import sys
import threading
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any, cast

import pytest

from nucleus.core import process, stream
from nucleus.core.jsonio import JSON
from nucleus_update import document, updaters
from tests.src.nucleus_update.conftest import Runner

"""Public API of this test module (empty)."""
__all__ = ()


def _state(body: dict[str, Any]) -> updaters.State:
    """Wrap one lockfile body in the mutable state every updater takes."""
    return updaters.State(document=body)


def _object(value: JSON) -> dict[str, JSON]:
    """Return ``value`` as the object the test knows it wrote."""
    found = document.as_object(value)
    assert found is not None
    return found


def test_winget_adds_missing_and_updates_existing(
    repo: Path, runner: Runner, commands: set[str], capsys: pytest.CaptureFixture[str]
) -> None:
    """A known id bumps, an absent id is added, and a miss only warns."""
    enable = (
        repo / "src" / "nucleus_windows" / "host" / "system" / "winget-packages.json"
    )
    enable.parent.mkdir(parents=True)
    enable.write_text(json.dumps({"packages": ["7zip.7zip", "Acme.Tool", "Gone.Id"]}))
    runner.answer(
        "gh",
        "api",
        "repos/microsoft/winget-pkgs/contents/manifests/7/7zip",
        "--jq",
        ".[].name",
        stdout="7zip.yaml\n",
    )
    runner.answer(
        "gh",
        "api",
        "repos/microsoft/winget-pkgs/contents/manifests/7/7zip/7zip",
        "--jq",
        ".[].name",
        stdout="7zip.7zip.yaml\n",
    )
    runner.answer(
        "gh",
        "api",
        "-H",
        "Accept: application/vnd.github.raw+json",
        "repos/microsoft/winget-pkgs/contents/manifests/7/7zip/7zip/7zip.7zip.yaml",
        stdout="PackageVersion: 26.07\n",
    )
    runner.answer(
        "gh",
        "api",
        "repos/microsoft/winget-pkgs/contents/manifests/a/Acme/Tool",
        "--jq",
        ".[].name",
        stdout="24.0.1\n",
    )
    runner.answer(
        "gh",
        "api",
        "repos/microsoft/winget-pkgs/contents/manifests/a/Acme/Tool/24.0.1",
        "--jq",
        ".[].name",
        stdout="Acme.Tool.installer.yaml\n",
    )
    runner.answer(
        "gh",
        "api",
        "-H",
        "Accept: application/vnd.github.raw+json",
        "repos/microsoft/winget-pkgs/contents/manifests/a/Acme/Tool/24.0.1/"
        "Acme.Tool.installer.yaml",
        stdout='PackageVersion: "2.0.0"\n',
    )
    runner.answer(
        "gh",
        "api",
        "repos/microsoft/winget-pkgs/contents/manifests/g/Gone/Id",
        "--jq",
        ".[].name",
        returncode=1,
    )
    state = _state({"winget": {"7zip.7zip": "26.06", "Acme.Tool": "1.0.0"}})
    updaters.winget(repo, state)
    section = state.document["winget"]
    assert section == {"7zip.7zip": "26.07", "Acme.Tool": "2.0.0"}
    assert state.changed
    captured = capsys.readouterr()
    assert "updating winget.7zip.7zip from 26.06 to 26.07" in captured.out
    assert "winget: Gone.Id: no manifest" in captured.err


def test_winget_canary_failure_aborts(
    repo: Path, runner: Runner, commands: set[str]
) -> None:
    """A canary miss means gh or the network is broken, not that the id is absent."""
    enable = (
        repo / "src" / "nucleus_windows" / "host" / "system" / "winget-packages.json"
    )
    enable.parent.mkdir(parents=True)
    enable.write_text(json.dumps({"packages": []}))
    with pytest.raises(updaters.console.UpdateError):
        updaters.winget(repo, _state({}))


def test_scoop_updates_a_changed_version(runner: Runner, commands: set[str]) -> None:
    """``scoop info`` is asked per key and only a change is recorded."""
    runner.answer(
        "scoop", "info", "ripgrep", stdout="Name: ripgrep\nVersion  : 14.1.0\n"
    )
    state = _state({"scoop": {"ripgrep": "14.0.0"}})
    updaters.scoop(state)
    assert state.document["scoop"] == {"ripgrep": "14.1.0"}
    assert runner.called("scoop", "info", "ripgrep")


def test_scoop_absent_warns_and_skips(
    commands: set[str], capsys: pytest.CaptureFixture[str]
) -> None:
    """A host without scoop reports the skipped section instead of failing."""
    commands.discard("scoop")
    state = _state({"scoop": {"ripgrep": "14.0.0"}})
    updaters.scoop(state)
    assert not state.changed
    assert "scoop: command not found" in capsys.readouterr().err


def test_cargo_falls_back_to_search_when_crates_timestamps_are_fractional(
    repo: Path, runner: Runner, commands: set[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """crates.io returns fractional timestamps, so cargo falls back to search."""
    monkeypatch.setenv("MINIMUM_RELEASE_AGE", "0")
    runner.answer(
        "curl",
        "-fsSL",
        "-A",
        "nucleus update lockfile",
        "https://crates.io/api/v1/crates/ripgrep",
        stdout=json.dumps(
            {
                "versions": [
                    {
                        "num": "14.1.0",
                        "yanked": False,
                        "created_at": "2024-01-01T00:00:00.123456+00:00",
                    }
                ]
            }
        ),
    )
    runner.answer(
        "cargo",
        "search",
        "--limit",
        "1",
        "ripgrep",
        stdout='ripgrep = "14.1.0"    # line-oriented search\n',
    )
    state = _state({"cargo-binstall": {"ripgrep": "14.0.0"}})
    updaters.cargo_binstall(repo, state)
    assert state.document["cargo-binstall"] == {"ripgrep": "14.1.0"}
    assert runner.called("cargo", "search", "--limit", "1", "ripgrep")


def test_cargo_takes_the_newest_eligible_strict_timestamp(
    repo: Path, runner: Runner, commands: set[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A strict ``Z`` stamp older than the cutoff is eligible."""
    monkeypatch.setenv("MINIMUM_RELEASE_AGE", "0")
    runner.answer(
        "curl",
        "-fsSL",
        "-A",
        "nucleus update lockfile",
        "https://crates.io/api/v1/crates/ripgrep",
        stdout=json.dumps(
            {
                "versions": [
                    {
                        "num": "14.0.0",
                        "yanked": False,
                        "created_at": "2020-01-01T00:00:00Z",
                    },
                    {
                        "num": "14.1.0",
                        "yanked": False,
                        "created_at": "2021-01-01T00:00:00Z",
                    },
                    {
                        "num": "15.0.0",
                        "yanked": True,
                        "created_at": "2022-01-01T00:00:00Z",
                    },
                ]
            }
        ),
    )
    state = _state({"cargo-binstall": {"ripgrep": "13.0.0"}})
    updaters.cargo_binstall(repo, state)
    assert state.document["cargo-binstall"] == {"ripgrep": "14.1.0"}


def test_cargo_vcs_pin_is_skipped(
    repo: Path, runner: Runner, commands: set[str]
) -> None:
    """An object pin has no version to compare, so no query runs for it."""
    state = _state({"cargo-binstall": {"ripgrep": {"rev": "abc"}}})
    updaters.cargo_binstall(repo, state)
    assert not state.changed
    assert runner.calls == []


def test_npm_picks_the_newest_version_older_than_the_window(
    repo: Path, runner: Runner, commands: set[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Fractional seconds are stripped before parsing, newest eligible wins."""
    monkeypatch.setenv("MINIMUM_RELEASE_AGE", "0")
    runner.answer(
        "curl",
        "-fsSL",
        "https://registry.npmjs.org/pi",
        stdout=json.dumps(
            {
                "time": {
                    "created": "2020-01-01T00:00:00.000Z",
                    "1.0.0": "2020-01-01T00:00:00.000Z",
                    "1.1.0": "2021-01-01T00:00:00.500Z",
                    "latest": "2021-01-01T00:00:00.000Z",
                }
            }
        ),
    )
    state = _state({"bun": {"pi": "1.0.0"}})
    updaters.bun(repo, state)
    assert state.document["bun"] == {"pi": "1.1.0"}


def test_npm_warns_when_nothing_is_old_enough(
    repo: Path,
    runner: Runner,
    commands: set[str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A release newer than the window is never pinned."""
    monkeypatch.setenv("MINIMUM_RELEASE_AGE", "1000000000")
    runner.answer(
        "curl",
        "-fsSL",
        "https://registry.npmjs.org/pi",
        stdout=json.dumps({"time": {"1.1.0": "2026-01-01T00:00:00.000Z"}}),
    )
    state = _state({"bun": {"pi": "1.0.0"}})
    updaters.bun(repo, state)
    assert state.document["bun"] == {"pi": "1.0.0"}
    assert "no version older than the minimum release age" in capsys.readouterr().err


def test_uv_reads_the_tool_list(runner: Runner, commands: set[str]) -> None:
    """Both the ``v`` and the ``@`` spellings are unwrapped."""
    runner.answer(
        "uv",
        "tool",
        "list",
        stdout="black v24.0.0\nmytool v1.0.0\n- tool venv at /x\n",
    )
    state = _state({"uv": {"black": "23.0.0", "mytool": "1.0.0"}})
    updaters.uv_tools(state)
    assert state.document["uv"] == {"black": "24.0.0", "mytool": "1.0.0"}


def test_rustup_pins_both_channel_shapes(runner: Runner, commands: set[str]) -> None:
    """Stable reads a semver, a dated nightly reads its own stamp."""
    runner.answer(
        "rustup",
        "toolchain",
        "list",
        stdout="stable-aarch64-apple-darwin\nnightly-2024-01-01-aarch64-apple-darwin\n",
    )
    runner.answer(
        "rustc",
        "+stable",
        "--version",
        stdout="rustc 1.95.0 (012345678 2026-01-01)\n",
    )
    runner.answer(
        "rustc",
        "+nightly-2024-01-01",
        "--version",
        stdout="rustc 1.97.0-nightly (nightly-2024-01-01)\n",
    )
    state = _state({"rustup": {"stable": "1.94.0", "nightly-2024-01-01": "2023-12-01"}})
    updaters.rustup(state)
    assert _object(state.document["rustup"])["stable"] == "1.95.0"
    assert (
        _object(state.document["rustup"])["nightly-2024-01-01"] == "nightly-2024-01-01"
    )


def test_psgallery_recomputes_the_hash_for_an_object_pin(
    runner: Runner, commands: set[str]
) -> None:
    """A version bump on an object pin never leaves the old nupkg hash behind."""
    runner.answer(
        "pwsh",
        "-NoProfile",
        "-Command",
        "Find-Module -Name 'Pester' | Select-Object -ExpandProperty Version",
        stdout="6.3.0\n",
    )
    runner.answer(
        "nix",
        "store",
        "prefetch-file",
        "--json",
        "--hash-type",
        "sha256",
        "https://www.powershellgallery.com/api/v2/package/Pester/6.3.0",
        stdout=json.dumps({"hash": "sha256-new"}),
    )
    state = _state(
        {"psgallery": {"Pester": {"hash": "sha256-old", "version": "6.2.0"}}}
    )
    updaters.psgallery(state)
    assert _object(state.document["psgallery"])["Pester"] == {
        "hash": "sha256-new",
        "version": "6.3.0",
    }


def test_psgallery_refuses_escape_coded_noise(
    runner: Runner, commands: set[str], capsys: pytest.CaptureFixture[str]
) -> None:
    """Find-Module warnings land on stdout, so a non-version is never pinned."""
    runner.answer(
        "pwsh",
        "-NoProfile",
        "-Command",
        "Find-Module -Name 'Pester' | Select-Object -ExpandProperty Version",
        stdout="\x1b[33mWARNING: unable\x1b[0m\n",
    )
    state = _state({"psgallery": {"Pester": "6.2.0"}})
    updaters.psgallery(state)
    assert state.document["psgallery"] == {"Pester": "6.2.0"}
    assert "could not resolve a version" in capsys.readouterr().err


def test_editor_extensions_update_from_the_cli(
    runner: Runner, commands: set[str]
) -> None:
    """Cursor and VS Code read the same ``id@version`` listing."""
    runner.answer(
        "cursor",
        "--list-extensions",
        "--show-versions",
        stdout="ms-python.python@2024.1.0\n",
    )
    runner.answer(
        "code",
        "--list-extensions",
        "--show-versions",
        stdout="ms-python.python@2024.2.0\n",
    )
    state = _state(
        {
            "suggestions": {
                "cursor": {"ms-python.python": "2024.0.0"},
                "vscode": {"ms-python.python": "2024.0.0"},
            }
        }
    )
    updaters.cursor_extensions(state)
    updaters.vscode_extensions(state)
    assert (
        _object(_object(state.document["suggestions"])["cursor"])["ms-python.python"]
        == "2024.1.0"
    )
    assert (
        _object(_object(state.document["suggestions"])["vscode"])["ms-python.python"]
        == "2024.2.0"
    )


def test_ollama_updates_every_matching_digest(
    repo: Path, runner: Runner, commands: set[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The digest is mapped onto every entry naming the same model and tag."""
    monkeypatch.setenv("NUCLEUS_OLLAMA_HOST", "127.0.0.1:11434")
    runner.answer(
        "ollama",
        "show",
        "llama3:8b",
        "--format",
        "json",
        stdout=json.dumps({"digest": "sha256:new"}),
    )
    state = _state(
        {
            "suggestions": {
                "ollama": {
                    "local": [
                        {"name": "llama3", "tag": "8b", "digest": "sha256:old"},
                        {"name": "llama3", "tag": "8b", "digest": "sha256:old"},
                    ]
                }
            }
        }
    )
    updaters.ollama_models(repo, state)
    ollama = _object(_object(state.document["suggestions"])["ollama"])
    entries = ollama["local"]
    assert isinstance(entries, list)
    values = cast("Sequence[JSON]", entries)
    assert [_object(entry)["digest"] for entry in values] == [
        "sha256:new",
        "sha256:new",
    ]
    assert runner.environments[0] is not None


def test_nixos_iso_follows_the_channel_redirect(
    runner: Runner, commands: set[str]
) -> None:
    """The resolved URL and its checksum are pinned together."""
    latest = "https://channels.nixos.org/nixos-unstable/latest-nixos-minimal-aarch64-linux.iso"
    resolved = "https://releases.nixos.org/nixos/unstable/abc/nixos-minimal-abc-aarch64-linux.iso"
    runner.answer(
        "curl",
        "-sIL",
        latest,
        stdout=f"HTTP/2 302\r\nLocation: {resolved}\r\n",
    )
    runner.answer(
        "curl",
        "-sL",
        f"{resolved}.sha256",
        stdout=f"{'a' * 64}  nixos.iso\n",
    )
    state = _state(
        {
            "vm-setup": {
                "nixos-iso": {
                    "aarch64-linux": {
                        "url": "https://old.example/x.iso",
                        "digest": "sha256:" + "b" * 64,
                    }
                }
            }
        }
    )
    updaters.nixos_iso(state)
    entry = _object(
        _object(_object(state.document["vm-setup"])["nixos-iso"])["aarch64-linux"]
    )
    assert entry["url"] == resolved
    assert entry["digest"] == "sha256:" + "a" * 64


def test_tart_images_pin_the_manifest_digest(
    runner: Runner, commands: set[str]
) -> None:
    """The token request and the manifest probe produce one digest."""
    runner.answer(
        "curl",
        "-s",
        "https://ghcr.io/token?service=ghcr.io&scope=repository:cirruslabs/macos-sequoia-base:pull",
        stdout='{"token":"secret"}',
    )
    runner.answer(
        "curl",
        "-sL",
        "-D",
        "-",
        "-o",
        # WHY the resolved name: the probe sends ``os.devnull``, which is ``nul``
        # on Windows and ``/dev/null`` on POSIX, so the answer must match it.
        os.devnull,
        "-H",
        "Authorization: Bearer secret",
        "-H",
        "Accept: application/vnd.oci.image.index.v1+json",
        "-H",
        "Accept: application/vnd.oci.image.manifest.v1+json",
        "-H",
        "Accept: application/vnd.docker.distribution.manifest.v2+json",
        "https://ghcr.io/v2/cirruslabs/macos-sequoia-base/manifests/latest",
        stdout=f"HTTP/2 200\r\ndocker-content-digest: sha256:{'c' * 64}\r\n",
    )
    state = _state(
        {
            "vm-setup": {
                "tart-images": {
                    "sequoia": {
                        "image": "ghcr.io/cirruslabs/macos-sequoia-base",
                        "digest": "sha256:" + "d" * 64,
                    }
                }
            }
        }
    )
    updaters.tart_images(state)
    entry = _object(
        _object(_object(state.document["vm-setup"])["tart-images"])["sequoia"]
    )
    assert entry["digest"] == "sha256:" + "c" * 64


def test_updater_install_commands_are_live_and_redact_secrets(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The manifest command streams live, hides its token, and updates the pin."""
    ready = tmp_path / "ready"
    gate = tmp_path / "gate"
    secret = "super-secret-token"
    script = (
        "import pathlib, time\n"
        'print("manifest-marker", flush=True)\n'
        f"pathlib.Path({str(ready)!r}).touch()\n"
        f"while not pathlib.Path({str(gate)!r}).exists():\n"
        "    time.sleep(0.02)\n"
        'print("HTTP/2 200\\r", flush=True)\n'
        f'print("docker-content-digest: sha256:{"c" * 64}\\r", flush=True)\n'
        "raise SystemExit(0)\n"
    )
    observed: list[tuple[tuple[str, ...], dict[str, object]]] = []
    real_run = stream.run

    def fake_run(argv, **options):
        """Answer the token probe and run the manifest probe through a child."""
        observed.append((tuple(argv), dict(options)))
        if options["reason"] is stream.HiddenReason.SECRET:
            return process.Completed(
                argv=tuple(argv),
                returncode=0,
                stdout=json.dumps({"token": secret}, separators=(",", ":")),
                stderr="",
            )
        return real_run(
            (sys.executable, "-c", script),
            display=options["display"],
            label=options["label"],
            shown_argv=options.get("shown_argv"),
            check=False,
            out=options.get("out"),
            err=options.get("err"),
        )

    monkeypatch.setattr(updaters.stream, "run", fake_run)
    state = _state(
        {
            "vm-setup": {
                "tart-images": {
                    "sequoia": {
                        "image": "ghcr.io/cirruslabs/macos-sequoia-base",
                        "digest": "sha256:" + "d" * 64,
                    }
                }
            }
        }
    )
    errors: list[BaseException] = []

    def update() -> None:
        """Run the real updater and record any exception."""
        try:
            updaters.tart_images(state)
        except BaseException as error:  # noqa: BLE001 -- asserted below
            errors.append(error)

    thread = threading.Thread(target=update)
    thread.start()
    output = ""
    error = ""
    deadline = time.monotonic() + 5
    try:
        while time.monotonic() < deadline:
            captured = capsys.readouterr()
            output += captured.out
            error += captured.err
            if ready.exists() and "manifest-marker" in error:
                break
            time.sleep(0.02)
        assert thread.is_alive(), (error, errors, ready.exists())
        assert ready.exists()
        assert "manifest-marker" in error
        assert "update: running curl" in error
        gate.write_text("release", encoding="utf-8")
    finally:
        if thread.is_alive():
            gate.write_text("release", encoding="utf-8")
        thread.join(timeout=5)
    captured = capsys.readouterr()
    output += captured.out
    error += captured.err
    assert not thread.is_alive()
    assert errors == []
    assert "update: manifest-marker" in error
    assert "Authorization: Bearer <redacted>" in error
    assert secret not in output
    assert secret not in error
    token_options = observed[0][1]
    assert token_options["display"] is stream.Display.HIDDEN
    assert token_options["reason"] is stream.HiddenReason.SECRET
    assert observed[1][1]["display"] is stream.Display.LIVE
    shown = observed[1][1]["shown_argv"]
    assert isinstance(shown, tuple)
    assert secret not in " ".join(shown)
    entry = _object(
        _object(_object(state.document["vm-setup"])["tart-images"])["sequoia"]
    )
    assert entry["digest"] == "sha256:" + "c" * 64
