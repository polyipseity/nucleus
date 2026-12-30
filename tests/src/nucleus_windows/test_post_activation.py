"""The Windows post-activation job list that replaced the manifest reader."""

import ast
import pathlib

import pytest

from nucleus.core.post_activation import Job
from nucleus_windows import apply as apply_module
from nucleus_windows import post_activation, user_registry

"""Public API of this test module (empty)."""
__all__ = ()

"""The checkout root, three levels above this test module."""
_REPO_ROOT = pathlib.Path(__file__).resolve().parents[3]

"""The manifest file name the deleted reader consumed."""
_MANIFEST = "terminal-activations.list"

"""The text suffixes a manifest reader or writer can be reintroduced in."""
_SUFFIXES = (".py", ".nix", ".json", ".yml", ".ps1", ".sh", ".txt")


def _paths_at(root: pathlib.Path) -> apply_module._Paths:
    """Return the paths record rooted at ``root``, with no executables."""
    return apply_module._Paths(
        repo_root=root,
        config_dir=root / "config",
        secrets_dir=root / "secrets",
        machine_ssh_key=root / "ssh_host_ed25519_key",
        primary_ssh_key=pathlib.Path(),
        sops="sops",
        gpg="gpg",
        ssh_keygen="ssh-keygen",
        prek="",
    )


def test_the_windows_host_declares_no_job() -> None:
    """The Windows apply already runs as the logged-in user, so it defers nothing."""
    assert isinstance(post_activation.JOBS, tuple)
    assert post_activation.JOBS == ()


def test_the_empty_job_list_is_documented() -> None:
    """The module and its empty ``JOBS`` carry the reason it is empty."""
    source = pathlib.Path(post_activation.__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)
    docstring = ast.get_docstring(tree)
    assert docstring is not None and docstring.strip(), "the module needs a docstring"
    position = next(
        index
        for index, node in enumerate(tree.body)
        if isinstance(node, ast.AnnAssign)
        and isinstance(node.target, ast.Name)
        and node.target.id == "JOBS"
    )
    above = tree.body[position - 1]
    assert isinstance(above, ast.Expr) and isinstance(above.value, ast.Constant), (
        "JOBS needs a docstring line above it"
    )
    line = above.value.value
    assert isinstance(line, str) and line.strip(), "the JOBS docstring is empty"


def test_the_rebuild_phase_runs_the_shared_runner_for_windows(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The phase calls the runner in process, where the terminal-activation step was."""
    monkeypatch.setenv("PROGRAMDATA", str(tmp_path / "ProgramData"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "profile"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setattr(apply_module.getpass, "getuser", lambda: "admin")
    steps: list[str] = []
    runs: list[tuple[tuple[Job, ...], str]] = []

    def service(name: str, *_arguments: str, **_options: object) -> None:
        """Record one service step by its entry name."""
        steps.append(name)

    def run(jobs: tuple[Job, ...], *, package: str, **_options: object) -> None:
        """Record the job list and the package the runner was asked to run."""
        steps.append("post-activation-jobs")
        runs.append((jobs, package))

    monkeypatch.setattr(apply_module, "_service", service)
    monkeypatch.setattr(apply_module.post_activation, "run", run)
    options = apply_module._options(("--no-optional-parity",))
    assert options is not None
    record = user_registry.UserRecord(name="admin", home=tmp_path)
    apply_module._services(
        _paths_at(_REPO_ROOT), options, (record,), (), report=None, stage="rebuild"
    )
    assert runs == [(post_activation.JOBS, "nucleus_windows")]
    assert steps[-3:] == ["wifi-mac", "post-activation-jobs", "agent-host-shell"]


def test_a_job_would_need_the_module_dispatcher() -> None:
    """A job needs the ``python -m nucleus_windows <module>`` dispatcher macOS has."""
    package = pathlib.Path(post_activation.__file__).resolve().parent
    assert not post_activation.JOBS or (package / "__main__.py").is_file()


def test_no_source_reads_a_terminal_activation_manifest() -> None:
    """Nothing under ``src`` names the manifest the deleted reader consumed."""
    offenders = [
        str(path.relative_to(_REPO_ROOT))
        for suffix in _SUFFIXES
        for path in sorted((_REPO_ROOT / "src").rglob(f"*{suffix}"))
        if _MANIFEST in path.read_text(encoding="utf-8")
    ]
    assert offenders == []
