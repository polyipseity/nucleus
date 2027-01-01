"""Behaviour of the log tree an activation creates before any service starts.

The two hosts declare the same shape and differ in one place: macOS takes the
console session's user, because activation can run as root before anyone logs in,
while NixOS is handed the home and owner because it has no console session to
infer from.
"""

from pathlib import Path

import pytest

from nucleus.core import process, stream
from nucleus_logs import console, tree

"""Public API of this test module (empty)."""
__all__: tuple[str, ...] = ()


def _console(answer: str | None) -> process.Completed:
    """Return the ``stat`` result that announces ``answer`` as the console user."""
    if answer is None:
        return process.Completed(
            argv=(), returncode=1, stdout="", stderr="stat: no such file"
        )
    return process.Completed(argv=(), returncode=0, stdout=f"{answer}\n", stderr="")


def _chowned(monkeypatch: pytest.MonkeyPatch) -> list[tuple[Path, str, str, bool]]:
    """Record every chown instead of changing ownership."""
    calls: list[tuple[Path, str, str, bool]] = []

    def chown(
        path: str | Path,
        user: str | None = None,
        group: str | None = None,
        *,
        follow_symlinks: bool = True,
    ) -> None:
        """Record one chown request."""
        calls.append((Path(path), str(user), str(group), follow_symlinks))

    monkeypatch.setattr(tree.shutil, "chown", chown)
    return calls


def test_the_system_tree_is_created_and_nothing_else(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A run with no user subdirectories creates only the system tree."""
    monkeypatch.setattr(tree.sys, "platform", "linux")
    tree.provision(
        tree.Tree(
            system_root=tmp_path / "sys",
            system_subdirs=("caddy", "svc"),
            user_subdirs=(),
            chown_subdirs=(),
            user_root="",
            user_home=str(tmp_path / "home"),
            owner="admin:staff",
        )
    )
    assert (tmp_path / "sys/caddy").is_dir()
    assert (tmp_path / "sys/svc").is_dir()
    assert not (tmp_path / "home").exists()


def test_a_missing_system_root_skips_the_system_tree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A host with no system log root creates nothing under one."""
    monkeypatch.setattr(tree.sys, "platform", "linux")
    tree.provision(
        tree.Tree(
            system_root=None,
            system_subdirs=("caddy",),
            user_subdirs=(),
            chown_subdirs=(),
            user_root="",
            user_home=str(tmp_path / "home"),
            owner="admin:staff",
        )
    )
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("declared", ("", "~/nucleus/logs", "nucleus/logs"))
def test_the_user_root_hangs_below_the_home(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, declared: str
) -> None:
    """An empty, ``~``-relative, and relative root all become ``<home>/nucleus/logs``."""
    monkeypatch.setattr(tree.sys, "platform", "linux")
    calls = _chowned(monkeypatch)
    tree.provision(
        tree.Tree(
            system_root=None,
            system_subdirs=(),
            user_subdirs=("svc",),
            chown_subdirs=(),
            user_root=declared,
            user_home=str(tmp_path / "home"),
            owner="admin:staff",
        )
    )
    root = tmp_path / "home" / "nucleus" / "logs"
    assert (root / "svc").is_dir()
    assert calls[0] == (root, "admin", "staff", True)


def test_an_absolute_user_root_is_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An absolute root is used as declared, not re-anchored below the home."""
    monkeypatch.setattr(tree.sys, "platform", "linux")
    calls = _chowned(monkeypatch)
    absolute = tmp_path / "elsewhere" / "logs"
    tree.provision(
        tree.Tree(
            system_root=None,
            system_subdirs=(),
            user_subdirs=("svc",),
            chown_subdirs=(),
            user_root=str(absolute),
            user_home=str(tmp_path / "home"),
            owner="admin:staff",
        )
    )
    assert (absolute / "svc").is_dir()
    assert calls[0] == (absolute, "admin", "staff", True)


def test_the_user_tree_is_chowned_below_the_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every entry in the user tree is chowned, links included, without following them."""
    monkeypatch.setattr(tree.sys, "platform", "linux")
    calls = _chowned(monkeypatch)
    root = tmp_path / "home" / "nucleus" / "logs"
    tree.provision(
        tree.Tree(
            system_root=None,
            system_subdirs=(),
            user_subdirs=("svc",),
            chown_subdirs=(),
            user_root="",
            user_home=str(tmp_path / "home"),
            owner="admin:staff",
        )
    )
    assert calls[0] == (root, "admin", "staff", True)
    assert (root / "svc", "admin", "staff", False) in calls


def test_the_named_system_subdirectories_are_chowned_where_they_exist(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A system subdirectory that exists is chowned; one that does not is left alone."""
    monkeypatch.setattr(tree.sys, "platform", "linux")
    calls = _chowned(monkeypatch)
    (tmp_path / "sys/present").mkdir(parents=True)
    tree.provision(
        tree.Tree(
            system_root=tmp_path / "sys",
            system_subdirs=(),
            user_subdirs=("svc",),
            chown_subdirs=("present", "absent"),
            user_root="",
            user_home=str(tmp_path / "home"),
            owner="admin:staff",
        )
    )
    assert (tmp_path / "sys/present", "admin", "staff", False) in calls
    assert (tmp_path / "sys/absent", "admin", "staff", False) not in calls


def test_linux_without_a_home_or_owner_is_an_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Off macOS the home and owner cannot be derived, so their absence fails the step."""
    monkeypatch.setattr(tree.sys, "platform", "linux")
    with pytest.raises(console.LogsError) as raised:
        tree.provision(
            tree.Tree(
                system_root=tmp_path / "sys",
                system_subdirs=(),
                user_subdirs=("svc",),
                chown_subdirs=(),
                user_root="",
                user_home="",
                owner="",
            )
        )
    assert "no user home/owner given" in str(raised.value)
    assert not (tmp_path / "sys").exists()


def test_macos_uses_the_console_user_and_staff_group(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The console session's own user owns the tree, whatever ``$HOME`` is."""
    monkeypatch.setattr(tree.sys, "platform", "darwin")
    monkeypatch.setattr(
        tree.stream, "run", lambda *_args, **_options: _console("admin")
    )
    calls = _chowned(monkeypatch)
    root = tmp_path / "logs"
    tree.provision(
        tree.Tree(
            system_root=None,
            system_subdirs=(),
            user_subdirs=("svc",),
            chown_subdirs=(),
            user_root=str(root),
            user_home="",
            owner="",
        )
    )
    assert (root / "svc").is_dir()
    assert calls[0] == (root, "admin", "staff", True)


def test_the_console_user_probe_is_hidden(monkeypatch: pytest.MonkeyPatch) -> None:
    """The ``stat`` answer names the owner, so its output stays out of the console."""
    calls: list[dict[str, object]] = []

    def run(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Record the probe options and answer with a console user."""
        calls.append(dict(options))
        return process.Completed(
            argv=tuple(argv), returncode=0, stdout="admin\n", stderr=""
        )

    monkeypatch.setattr(tree.stream, "run", run)
    assert tree._console_user() == "admin"
    assert calls[0]["display"] is stream.Display.HIDDEN
    assert calls[0]["reason"] is stream.HiddenReason.PROTOCOL
    assert "out" not in calls[0]
    assert "err" not in calls[0]


@pytest.mark.parametrize("reported", (None, "root", ""))
def test_macos_without_a_console_session_provisions_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, reported: str | None
) -> None:
    """A headless or root-owned console defers the tree to the next apply."""
    monkeypatch.setattr(tree.sys, "platform", "darwin")
    monkeypatch.setattr(
        tree.stream, "run", lambda *_args, **_options: _console(reported)
    )
    calls = _chowned(monkeypatch)
    tree.provision(
        tree.Tree(
            system_root=None,
            system_subdirs=(),
            user_subdirs=("svc",),
            chown_subdirs=(),
            user_root="",
            user_home=str(tmp_path / "home"),
            owner="admin:staff",
        )
    )
    assert calls == []
    assert not (tmp_path / "home").exists()


def test_macos_without_even_a_stat_binary_provisions_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A probe that cannot run at all is the same deferred case, not a crash."""
    monkeypatch.setattr(tree.sys, "platform", "darwin")

    def run(*_args: object, **_options: object) -> process.Completed:
        """Refuse the probe as a missing binary would."""
        raise FileNotFoundError(2, "No such file or directory", "/usr/bin/stat")

    monkeypatch.setattr(tree.stream, "run", run)
    calls = _chowned(monkeypatch)
    tree.provision(
        tree.Tree(
            system_root=tmp_path / "sys",
            system_subdirs=("caddy",),
            user_subdirs=("svc",),
            chown_subdirs=(),
            user_root="",
            user_home="",
            owner="",
        )
    )
    assert calls == []
    assert (tmp_path / "sys/caddy").is_dir()


def test_an_owner_that_is_not_user_colon_group_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A malformed owner is reported rather than guessed."""
    monkeypatch.setattr(tree.sys, "platform", "linux")
    with pytest.raises(console.LogsError) as raised:
        tree.provision(
            tree.Tree(
                system_root=None,
                system_subdirs=(),
                user_subdirs=("svc",),
                chown_subdirs=(),
                user_root="",
                user_home="/tmp/home",
                owner="admin",
            )
        )
    assert "user:group" in str(raised.value)


def test_an_unknown_owner_name_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A name this host does not carry is reported, not silently skipped."""
    monkeypatch.setattr(tree.sys, "platform", "linux")
    with pytest.raises(console.LogsError) as raised:
        tree.provision(
            tree.Tree(
                system_root=None,
                system_subdirs=(),
                user_subdirs=("svc",),
                chown_subdirs=(),
                user_root="",
                user_home=str(tmp_path),
                owner="nucleus-absent-user:staff",
            )
        )
    assert "unknown log owner" in str(raised.value)
