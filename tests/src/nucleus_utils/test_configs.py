"""The ``nucleus utils configs`` verbs: their surface and their writes."""

import json
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

import pytest

from nucleus.core import output, process
from nucleus_utils import configs
from tests.src.nucleus_utils.support import invoke_utils, point_home

"""Public API of this test module (empty)."""
__all__ = ()


def _document(value: object) -> str:
    """Return ``value`` as the JSON argument a verb takes."""
    return json.dumps(value)


def _platform(monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    """Make the module believe it runs on ``name``."""
    monkeypatch.setattr(sys, "platform", name)


def _home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Point ``Path.home`` at the test directory."""
    point_home(monkeypatch, tmp_path)


def _recorder(
    calls: list[tuple[str, ...]], *, ok: bool = True, stderr: str = ""
) -> Callable[..., process.Completed]:
    """Return a ``stream.run`` stand-in that records the argv and answers."""

    def run(argv: Sequence[str], **_options: object) -> process.Completed:
        """Record one command and answer it."""
        calls.append(tuple(argv))
        return process.Completed(
            argv=tuple(argv), returncode=0 if ok else 1, stdout="", stderr=stderr
        )

    return run


@pytest.fixture
def flags(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    """Replace the Darwin immutable-flag calls, which a temp directory cannot carry.

    The flag itself is covered by ``tests/src/nucleus/core/test_symlinks.py``; this
    records the order the toolchain converge applies them in.
    """
    calls: list[tuple[str, str]] = []

    def marked(context: str, target: Path) -> None:
        """Record one flag application."""
        calls.append((context, str(target)))

    monkeypatch.setattr(configs, "protect_symlink", marked)
    monkeypatch.setattr(configs, "unprotect_symlink", marked)
    return calls


def test_help_prints_the_verb_surface(capsys: pytest.CaptureFixture[str]) -> None:
    """A bare invocation and ``--help`` are discoverable and harmless."""
    assert invoke_utils(configs, ()) == 0
    assert invoke_utils(configs, ("--help",)) == 0
    assert "usage: nucleus utils configs" in capsys.readouterr().out


def test_an_unknown_verb_is_refused(capsys: pytest.CaptureFixture[str]) -> None:
    """An unknown verb names itself and exits non-zero."""
    assert invoke_utils(configs, ("nope",)) == 2
    assert "unknown command 'nope'" in capsys.readouterr().err


def test_a_missing_argument_is_refused_rather_than_read_as_empty(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A verb that needs two arguments says so instead of writing a blank path."""
    assert invoke_utils(configs, ("provision-data-directory", "/home/admin")) == 2
    assert "missing required argument 'manifest-json'" in capsys.readouterr().err


def test_obsidian_is_created_with_the_managed_keys(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A first apply writes the managed advanced settings and nothing else."""
    _platform(monkeypatch, "darwin")
    _home(monkeypatch, tmp_path)

    assert (
        invoke_utils(configs, ("merge-obsidian", _document({"promptDelete": False})))
        == 0
    )

    target = tmp_path / "Library/Application Support/obsidian/obsidian.json"
    assert json.loads(target.read_text(encoding="utf-8")) == {"promptDelete": False}


def test_obsidian_keeps_the_vault_metadata_it_already_held(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The app-owned vault map survives, which is why the file is merged."""
    _platform(monkeypatch, "linux")
    _home(monkeypatch, tmp_path)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    target = tmp_path / "config/obsidian/obsidian.json"
    target.parent.mkdir(parents=True)
    target.write_text(
        json.dumps({"vaults": {"v": {"path": "/v"}}, "promptDelete": True}),
        encoding="utf-8",
    )

    invoke_utils(configs, ("merge-obsidian", _document({"promptDelete": False})))

    assert json.loads(target.read_text(encoding="utf-8")) == {
        "vaults": {"v": {"path": "/v"}},
        "promptDelete": False,
    }


def test_obsidian_is_a_no_op_where_the_app_keeps_no_json_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The Windows host keeps its settings in the registry, so nothing is written."""
    _platform(monkeypatch, "win32")
    _home(monkeypatch, tmp_path)

    assert (
        invoke_utils(configs, ("merge-obsidian", _document({"promptDelete": False})))
        == 0
    )
    assert sorted(tmp_path.iterdir()) == []


def test_picard_lands_each_key_in_the_section_it_was_declared_under(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The managed document carries its own sections, so both must be honoured."""
    _home(monkeypatch, tmp_path)
    managed = "[application]\nversion=2.13\n\n[setting]\nalbum_tags=true\n"

    assert invoke_utils(configs, ("merge-picard", managed)) == 0

    target = tmp_path / ".config/MusicBrainz/Picard.ini"
    assert target.read_text(encoding="utf-8") == (
        "[application]\nversion=2.13\n[setting]\nalbum_tags=true\n"
    )


def test_picard_keeps_the_users_own_settings_and_stays_stable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Window state the user changed survives, and a second apply changes nothing."""
    _home(monkeypatch, tmp_path)
    target = tmp_path / ".config/MusicBrainz/Picard.ini"
    target.parent.mkdir(parents=True)
    target.write_text("[setting]\nalbum_tags=false\ngeometry=1\n", encoding="utf-8")
    managed = "[setting]\nalbum_tags=true\n"

    invoke_utils(configs, ("merge-picard", managed))
    first = target.read_text(encoding="utf-8")
    invoke_utils(configs, ("merge-picard", managed))

    assert first == "[setting]\nalbum_tags=true\ngeometry=1\n"
    assert target.read_text(encoding="utf-8") == first


def test_qtpass_writes_the_typed_defaults_on_macos(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A boolean, an integer, and a string each reach ``defaults write`` typed."""
    _platform(monkeypatch, "darwin")
    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(configs.stream, "run", _recorder(calls))

    assert (
        invoke_utils(
            configs, ("merge-qtpass", _document({"hideOnClose": False, "n": 15}))
        )
        == 0
    )

    assert calls == [
        (
            "/usr/bin/defaults",
            "write",
            "com.ijhack.QtPass",
            "hideOnClose",
            "-bool",
            "false",
        ),
        ("/usr/bin/defaults", "write", "com.ijhack.QtPass", "n", "-int", "15"),
    ]


def test_a_refused_defaults_write_fails_the_step(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A failed ``defaults`` write fails the QtPass step."""
    _platform(monkeypatch, "darwin")
    monkeypatch.setattr(
        configs.stream, "run", _recorder([], ok=False, stderr="no such domain")
    )

    assert (
        invoke_utils(configs, ("merge-qtpass", _document({"hideOnClose": True}))) == 1
    )
    assert "no such domain" in capsys.readouterr().err


def test_qtpass_writes_both_qsettings_files_on_linux(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The organization-domain file is written only where QtPass already made it."""
    _platform(monkeypatch, "linux")
    _home(monkeypatch, tmp_path)
    secondary = tmp_path / ".config/com.ijhack/QtPass.conf"
    secondary.parent.mkdir(parents=True)
    secondary.write_text("[General]\nlastUpdate=2024\n", encoding="utf-8")
    managed = {"passStore": "/store/", "hideOnClose": True, "passTemplate": "a\nb\n"}

    assert invoke_utils(configs, ("merge-qtpass", _document(managed))) == 0

    primary = tmp_path / ".config/IJHack/QtPass.conf"
    assert primary.read_text(encoding="utf-8") == (
        "[General]\npassStore=/store/\nhideOnClose=true\npassTemplate=a\\nb\\n\n"
    )
    assert secondary.read_text(encoding="utf-8") == (
        "[General]\nlastUpdate=2024\npassStore=/store/\nhideOnClose=true\n"
        "passTemplate=a\\nb\\n\n"
    )


def test_qtpass_leaves_the_secondary_file_alone_when_qtpass_never_made_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A QtPass build that never used the domain path must not gain that file."""
    _platform(monkeypatch, "linux")
    _home(monkeypatch, tmp_path)

    invoke_utils(configs, ("merge-qtpass", _document({"passStore": "/store/"})))

    assert not (tmp_path / ".config/com.ijhack/QtPass.conf").exists()


def test_rimsort_gains_its_workshop_folder_and_the_acf_steam_writes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Steam creates neither until a mod downloads, and RimSort needs both."""
    _home(monkeypatch, tmp_path)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "share"))
    workshop = tmp_path / "steam/steamapps/workshop/content/294100"
    managed = {
        "instances": {
            "Default": {
                "steamcmd_install_path": "~/RimSort",
                "workshop_folder": str(workshop),
            }
        }
    }

    assert invoke_utils(configs, ("merge-rimsort", _document(managed))) == 0

    assert workshop.is_dir()
    acf = tmp_path / "steam/steamapps/workshop/appworkshop_294100.acf"
    assert acf.read_text(encoding="utf-8").startswith('"AppWorkshop"\n{\n')
    assert '"appid"\t\t\t"294100"' in acf.read_text(encoding="utf-8")


def test_rimsort_never_overwrites_an_acf_steam_already_wrote(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Steam's file carries the downloaded item list, which a rerun must keep."""
    _home(monkeypatch, tmp_path)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "share"))
    acf = tmp_path / "steam/steamapps/workshop/appworkshop_294100.acf"
    acf.parent.mkdir(parents=True)
    acf.write_text(
        '"AppWorkshop"\n{\n\t"appid"\t\t\t"294100"\n\t"downloaded"\t"1"\n}\n'
    )
    managed = {
        "instances": {
            "Default": {"workshop_folder": str(acf.parent / "content/294100")}
        }
    }

    invoke_utils(configs, ("merge-rimsort", _document(managed)))

    assert acf.read_text(encoding="utf-8").endswith('"downloaded"\t"1"\n}\n')


def test_rimsort_creates_no_acf_without_a_declared_workshop_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With no workshop folder there is nothing to validate, so nothing appears."""
    _home(monkeypatch, tmp_path)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "share"))

    assert (
        invoke_utils(
            configs, ("merge-rimsort", _document({"current_instance": "Default"}))
        )
        == 0
    )
    assert list(tmp_path.rglob("appworkshop_294100.acf")) == []


def test_the_data_directory_creates_every_declared_operation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A dir, a file, and a symlink each land, and each was announced."""
    _home(monkeypatch, tmp_path)
    manifest = _document(
        [
            {"op": "dir", "path": "hermes-agent"},
            {"op": "file", "path": "notes/one.txt", "content": "hello"},
            {
                "op": "symlink",
                "path": str(tmp_path / ".hermes"),
                "target": "hermes-agent",
            },
        ]
    )

    assert (
        invoke_utils(configs, ("provision-data-directory", str(tmp_path), manifest))
        == 0
    )

    assert (tmp_path / "data/hermes-agent").is_dir()
    assert (tmp_path / "data/notes/one.txt").read_text(encoding="utf-8") == "hello"
    assert (tmp_path / ".hermes").is_symlink()
    printed = capsys.readouterr().out
    assert "created directory: hermes-agent" in printed
    assert "created file: notes/one.txt" in printed
    assert f"created symlink: {tmp_path / '.hermes'} -> hermes-agent" in printed
    assert "data-directory provisioning complete" in printed


def test_the_data_directory_never_replaces_what_is_already_there(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The invariant is create-only, so existing content and links survive."""
    _home(monkeypatch, tmp_path)
    (tmp_path / "data/notes").mkdir(parents=True)
    (tmp_path / "data/notes/one.txt").write_text("theirs", encoding="utf-8")
    (tmp_path / ".hermes").symlink_to("/somewhere/else")
    manifest = _document(
        [
            {"op": "dir", "path": "notes"},
            {"op": "file", "path": "notes/one.txt", "content": "ours"},
            {
                "op": "symlink",
                "path": str(tmp_path / ".hermes"),
                "target": "hermes-agent",
            },
        ]
    )

    assert (
        invoke_utils(configs, ("provision-data-directory", str(tmp_path), manifest))
        == 0
    )

    assert (tmp_path / "data/notes/one.txt").read_text(encoding="utf-8") == "theirs"
    assert (tmp_path / ".hermes").readlink().as_posix() == "/somewhere/else"
    assert "created" not in capsys.readouterr().out


def test_an_unknown_operation_warns_and_the_rest_still_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A typo in the manifest names itself rather than silently doing nothing."""
    _home(monkeypatch, tmp_path)
    manifest = _document([{"op": "hardlink"}, {"op": "dir", "path": "kept"}])

    assert (
        invoke_utils(configs, ("provision-data-directory", str(tmp_path), manifest))
        == 0
    )

    assert "unknown op: hardlink, skipped" in capsys.readouterr().err
    assert (tmp_path / "data/kept").is_dir()


def test_a_manifest_entry_without_a_path_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A manifest entry without a path is refused rather than naming a null directory."""
    _home(monkeypatch, tmp_path)

    outcome = invoke_utils(
        configs, ("provision-data-directory", str(tmp_path), _document([{"op": "dir"}]))
    )

    assert outcome == 1
    assert "manifest entry has no path" in capsys.readouterr().err
    assert not (tmp_path / "data" / "null").exists()


def test_steamcmd_is_a_no_op_when_the_settings_name_no_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The Windows host owns the empty case, so nothing is linked here."""
    _home(monkeypatch, tmp_path)

    assert (
        invoke_utils(configs, ("provision-steamcmd", "/nix/store/steam", _document({})))
        == 0
    )
    assert not (tmp_path / "steamcmd").exists()


def test_steamcmd_links_the_store_wrapper_on_linux(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RimSort looks for the executable at ``steamcmd.sh`` and never on PATH."""
    _platform(monkeypatch, "linux")
    _home(monkeypatch, tmp_path)
    managed = {"instances": {"Default": {"steamcmd_install_path": "~/RimSort"}}}

    assert (
        invoke_utils(
            configs, ("provision-steamcmd", "/nix/store/steam", _document(managed))
        )
        == 0
    )

    wrapper = tmp_path / "RimSort/steamcmd/steamcmd.sh"
    assert wrapper.is_symlink()
    assert Path(wrapper.readlink()).as_posix() == "/nix/store/steam/bin/steamcmd"


def test_steamcmd_replaces_a_stale_symlink_on_macos(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The directory itself is the link, so a previous generation must be removed."""
    _platform(monkeypatch, "darwin")
    _home(monkeypatch, tmp_path)
    stale = tmp_path / "RimSort/steamcmd"
    stale.parent.mkdir(parents=True)
    stale.symlink_to("/nix/store/old/share/steamcmd")
    managed = {"instances": {"Default": {"steamcmd_install_path": "~/RimSort"}}}

    invoke_utils(configs, ("provision-steamcmd", "/nix/store/new", _document(managed)))

    assert Path(stale.readlink()).as_posix() == "/nix/store/new/share/steamcmd"


def test_the_toolchain_farm_links_each_target_and_protects_it(
    tmp_path: Path, flags: list[tuple[str, str]]
) -> None:
    """Every declared name becomes a link, and the flag pair wraps the write."""
    target = tmp_path / "store/clang/bin"
    target.mkdir(parents=True)
    links = tmp_path / "toolchains"

    outcome = invoke_utils(
        configs,
        ("converge-toolchain-links", str(links), _document({"clang": str(target)})),
    )

    assert outcome == 0
    link = links / "clang"
    assert link.is_symlink()
    assert link.resolve() == target.resolve()
    assert [call[1] for call in flags] == [str(link), str(link)]


def test_a_link_that_already_matches_is_left_alone(
    tmp_path: Path, flags: list[tuple[str, str]], capsys: pytest.CaptureFixture[str]
) -> None:
    """A converged apply writes nothing, so no flag is touched and nothing prints."""
    target = tmp_path / "store/bin"
    target.mkdir(parents=True)
    links = tmp_path / "toolchains"
    links.mkdir()
    (links / "clang").symlink_to(target)

    assert (
        invoke_utils(
            configs,
            ("converge-toolchain-links", str(links), _document({"clang": str(target)})),
        )
        == 0
    )
    assert flags == []
    assert capsys.readouterr().out == ""


def test_a_link_the_generation_stopped_declaring_is_removed(
    tmp_path: Path, flags: list[tuple[str, str]], capsys: pytest.CaptureFixture[str]
) -> None:
    """The directory belongs to the catalog, so a lingering name is stale."""
    target = tmp_path / "store/bin"
    target.mkdir(parents=True)
    links = tmp_path / "toolchains"
    links.mkdir()
    (links / "stale").symlink_to("/nix/store/gone")

    assert (
        invoke_utils(
            configs,
            ("converge-toolchain-links", str(links), _document({"clang": str(target)})),
        )
        == 0
    )

    assert not (links / "stale").is_symlink()
    assert "removed stale symlink stale" in capsys.readouterr().out


def test_toolchain_lines_use_the_formatted_toolchains_label(
    tmp_path: Path,
    flags: list[tuple[str, str]],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The link and removal lines carry the toolchains label from format_message."""
    target = tmp_path / "store/bin"
    target.mkdir(parents=True)
    links = tmp_path / "toolchains"
    links.mkdir()
    (links / "stale").symlink_to("/nix/store/gone")
    monkeypatch.setenv("FORCE_COLOR", "1")

    outcome = invoke_utils(
        configs,
        ("converge-toolchain-links", str(links), _document({"clang": str(target)})),
    )

    assert outcome == 0
    expected = [
        output.format_message(
            "toolchains",
            f"linked {links / 'clang'} -> {target}",
            paint=output.palette(),
        ),
        output.format_message(
            "toolchains",
            "removed stale symlink stale, no longer declared",
            paint=output.palette(),
        ),
    ]
    assert all(line.startswith("\x1b[1mtoolchains\x1b[0m: ") for line in expected)
    assert capsys.readouterr().out.splitlines() == expected


def test_a_real_file_in_the_farm_is_not_swept(
    tmp_path: Path, flags: list[tuple[str, str]]
) -> None:
    """Only symlinks are stale candidates, so a regular file stays untouched."""
    target = tmp_path / "store/bin"
    target.mkdir(parents=True)
    links = tmp_path / "toolchains"
    links.mkdir()
    (links / "notes.txt").write_text("mine", encoding="utf-8")

    invoke_utils(
        configs,
        ("converge-toolchain-links", str(links), _document({"clang": str(target)})),
    )

    assert (links / "notes.txt").read_text(encoding="utf-8") == "mine"


def test_a_declared_target_that_does_not_exist_fails_the_apply(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A dangling export would reach every shell, so the step refuses it."""
    links = tmp_path / "toolchains"

    outcome = invoke_utils(
        configs,
        ("converge-toolchain-links", str(links), _document({"clang": "/gone/clang"})),
    )

    assert outcome == 1
    assert "target for clang does not exist: /gone/clang" in capsys.readouterr().err


def test_a_real_file_where_a_link_belongs_is_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An apply cannot recover a file the operator put there, so it says so."""
    target = tmp_path / "store/bin"
    target.mkdir(parents=True)
    links = tmp_path / "toolchains"
    links.mkdir()
    (links / "clang").write_text("not a link", encoding="utf-8")

    outcome = invoke_utils(
        configs,
        ("converge-toolchain-links", str(links), _document({"clang": str(target)})),
    )

    assert outcome == 1
    assert "refusing to clobber it" in capsys.readouterr().err
    assert (links / "clang").read_text(encoding="utf-8") == "not a link"
