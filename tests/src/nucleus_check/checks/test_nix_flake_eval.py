"""Tests for step 03: flake evaluation, generated artifacts, and managed config keys.

Every step test runs against a fixture repository with a stub ``nix`` first on
``PATH``; the final space-policy test runs one local ``nix-instantiate --eval``
of the pure policy expressions. The stub answers each call from its environment,
so a phase can be made to pass, fail, or report config warnings without a store
or a network.
"""

import json
import os
import stat
import sys
from pathlib import Path

import pytest

from nucleus_check.checks import nix_flake_eval
from nucleus_check.registration import StepContext
from tests.scripts_support import REPO_ROOT, capture, require_tool
from tests.src.nucleus_check.checks._steps import make_context

"""Public API of this test module (empty)."""
__all__ = ()

"""Nix is unavailable on Windows, and the stub tools are POSIX shebang scripts.

WHY the same verdict as the step: ``nucleus_check.checks`` declares step 03 with
``requires="nix"``, so the runner skips it there rather than failing on a
missing binary. The stubs cannot run either, because CreateProcess resolves a
program by its extension and these carry none.
"""
pytestmark = pytest.mark.skipif(
    sys.platform == "win32",
    reason="Windows has no Nix, and the stub nix is a POSIX shebang script",
)

"""The stub ``nix``: it logs, then answers from ``STUB_*`` variables.

The step invokes it through ``PATH``, so this is the same child boundary the
real step uses. Each answer is one environment variable, which keeps a test's
arrangement next to the assertion it supports.
"""
_STUB = """#!/usr/bin/env python
import json
import os
import sys

argv = sys.argv[1:]
line = " ".join(argv)
log = os.environ.get("STUB_LOG")
if log:
    with open(log, "a", encoding="utf-8") as handle:
        handle.write(line + "\\n")


def value(name):
    return os.environ.get(name, "")

if os.environ.get("STUB_ENV_LOG"):
    with open(os.environ["STUB_ENV_LOG"], "a", encoding="utf-8") as handle:
        handle.write(json.dumps([line, value("NIX_CONFIG")]) + "\\n")


for prefix in value("STUB_FAIL").splitlines():
    if prefix and line.startswith(prefix):
        sys.stderr.write(value("STUB_FAIL_STDERR"))
        sys.exit(1)

if line == "config show system":
    print(value("STUB_SYSTEM"))
    sys.exit(0)
if line == "config show lazy-trees":
    sys.stderr.write(value("STUB_PROBE_STDERR"))
    sys.exit(int(value("STUB_PROBE_RC") or "0"))
if line == "config show max-jobs":
    sys.stderr.write(value("STUB_PARSE_STDERR"))
    sys.exit(int(value("STUB_PARSE_RC") or "0"))
if line.startswith("build --no-link --print-out-paths "):
    attribute = line.removeprefix("build --no-link --print-out-paths ")
    if attribute.endswith("flakeInputs"):
        print(value("STUB_FLAKE_INPUTS"))
    elif attribute.endswith("nucleus-apps"):
        print(value("STUB_APPS"))
    elif attribute.endswith("winget-packages"):
        print(value("STUB_WINGET"))
    else:
        sys.exit(2)
    sys.exit(0)
if line.startswith("eval "):
    sys.exit(0)
sys.exit(2)
"""

"""The stub ``nixf-tidy``: it reads the file on stdin and prints a JSON array."""
_NIXF_STUB = """#!/usr/bin/env python
import os
import sys

sys.stdin.read()
sys.stderr.write(os.environ.get("STUB_NIXF_STDERR", ""))
sys.stdout.write(os.environ.get("STUB_NIXF_OUT", "[]"))
sys.exit(int(os.environ.get("STUB_NIXF_RC", "0")))
"""

"""The managed config path the fixture host deploys."""
_CONF = "src/nucleus/config/nix/nix.custom.MacBook.conf"


@pytest.fixture(autouse=True)
def _plain_output(monkeypatch: pytest.MonkeyPatch) -> None:
    """Turn colour off so each assertion reads the line itself."""
    monkeypatch.setenv("NO_COLOR", "1")


def _write(path: Path, text: str) -> Path:
    """Write ``text`` to ``path``, creating missing parents."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _executable(path: Path, text: str) -> None:
    """Write ``text`` to ``path`` and mark it executable."""
    _write(path, text)
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


def _fixture(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Write the repository and stub ``nix`` both steps of the fixture share."""
    root = tmp_path / "repo"
    _write(
        root / "src/nucleus_check/completions/nucleus-apps.json",
        "nucleus app manifest\n",
    )
    _write(
        root / "src/nucleus_windows/host/system/winget-packages.json",
        "winget allow-list\n",
    )
    _write(root / _CONF, "max-jobs = 2\n")
    _write(
        root / "src/nucleus/config/host-platform-registry.json",
        json.dumps(
            {
                "hosts": {"MacBook": {"platform": "macOS"}},
                "platforms": {"macOS": {"flags": {"darwin": True}}},
            }
        ),
    )
    flake_inputs = tmp_path / "flake-inputs"
    (flake_inputs / "nixpkgs").mkdir(parents=True)
    _write(tmp_path / "apps.json", "nucleus app manifest\n")
    _write(tmp_path / "winget.json", "winget allow-list\n")
    binary = tmp_path / "bin"
    binary.mkdir()
    _executable(binary / "nix", _STUB)
    _executable(binary / "nixf-tidy", _NIXF_STUB)
    monkeypatch.setenv("PATH", f"{binary}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("NUCLEUS_HOST", "MacBook")
    monkeypatch.delenv("NUCLEUS_PINNED_NIXPKGS", raising=False)
    monkeypatch.setenv("STUB_LOG", str(tmp_path / "nix.log"))
    monkeypatch.setenv("STUB_ENV_LOG", str(tmp_path / "nix-env.log"))
    monkeypatch.setenv("STUB_SYSTEM", "aarch64-darwin")
    monkeypatch.setenv("STUB_FLAKE_INPUTS", str(flake_inputs))
    monkeypatch.setenv("STUB_APPS", str(tmp_path / "apps.json"))
    monkeypatch.setenv("STUB_WINGET", str(tmp_path / "winget.json"))
    monkeypatch.setenv("STUB_FAIL", "")
    monkeypatch.setenv("STUB_FAIL_STDERR", "")
    monkeypatch.setenv("STUB_PROBE_RC", "0")
    monkeypatch.setenv("STUB_PROBE_STDERR", "")
    monkeypatch.setenv("STUB_PARSE_RC", "0")
    monkeypatch.setenv("STUB_PARSE_STDERR", "")
    return root


def _context(root: Path) -> StepContext:
    """Return the step 03 context over ``root``."""
    return make_context(root, number=3)


def _recorded(tmp_path: Path) -> tuple[str, ...]:
    """Return every ``nix`` and ``nixf-tidy`` call the stub recorded."""
    try:
        text = (tmp_path / "nix.log").read_text(encoding="utf-8")
    except OSError:
        return ()
    return tuple(line for line in text.splitlines() if line)


def _recorded_configs(tmp_path: Path) -> tuple[tuple[str, str], ...]:
    """Return each recorded call with the ``NIX_CONFIG`` its child inherited."""
    try:
        text = (tmp_path / "nix-env.log").read_text(encoding="utf-8")
    except OSError:
        return ()
    recorded: list[tuple[str, str]] = []
    for line in text.splitlines():
        entry = json.loads(line)
        recorded.append((entry[0], entry[1]))
    return tuple(recorded)


def test_step_03_passes_every_phase_and_reports_its_timings(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A clean fixture evaluates, builds both artifacts, lints, and judges keys."""
    root = _fixture(tmp_path, monkeypatch)

    code = nix_flake_eval.run(_context(root), ())

    captured = capsys.readouterr()
    assert code == 0
    assert captured.err == ""
    assert "nix-flake-eval: pin:" in captured.out
    assert ", computed" in captured.out
    assert "nix flake evaluation passed." in captured.out
    assert "nix devShell evaluation passed." in captured.out
    assert "generated nucleus app manifest matches its derivation." in captured.out
    assert "generated winget allow-list matches its derivation." in captured.out
    assert "hermetic eval: darwin toplevel passed" in captured.out
    assert "hermetic eval: nixos toplevel passed" in captured.out
    assert "nixf-tidy lint passed." not in captured.out
    assert "0 Nix files in scope — nothing to lint." in captured.out
    assert "managed nix config keys passed, key count 1." in captured.out


def _bodies(output: str) -> tuple[str, ...]:
    """Return the message of every step-labelled line, without the label."""
    bodies = []
    for line in output.splitlines():
        marker_end = line.find("]: ")
        if line.startswith("check[03 ") and marker_end != -1:
            bodies.append(line[marker_end + 3 :])
    return tuple(bodies)


@pytest.mark.parametrize(
    ("pass_line", "timing_prefix"),
    (
        (
            "generated nucleus app manifest matches its derivation.",
            "nix-flake-eval: nucleus-apps build+cmp: ",
        ),
        (
            "generated winget allow-list matches its derivation.",
            "nix-flake-eval: winget-packages build+cmp for aarch64-darwin: ",
        ),
    ),
)
def test_step_03_names_the_artifact_it_matched_before_its_timing_line(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    pass_line: str,
    timing_prefix: str,
) -> None:
    """Each comparison reports what matched, once, then the phase's duration."""
    root = _fixture(tmp_path, monkeypatch)

    code = nix_flake_eval.run(_context(root), ())

    captured = capsys.readouterr()
    assert code == 0
    bodies = _bodies(captured.out)
    assert bodies.count(pass_line) == 1
    assert bodies[bodies.index(pass_line) + 1].startswith(timing_prefix)


def test_step_03_reports_a_failed_package_eval_and_keeps_going(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A failed flake eval fails the step, but the later phases still run."""
    root = _fixture(tmp_path, monkeypatch)
    monkeypatch.setenv("STUB_FAIL", "eval path:./src#packages.")
    monkeypatch.setenv(
        "STUB_FAIL_STDERR", "error: attribute 'packages.aarch64-darwin' missing\n"
    )

    code = nix_flake_eval.run(_context(root), ())

    captured = capsys.readouterr()
    assert code == 1
    assert "nix flake evaluation passed." not in captured.out
    assert "nix devShell evaluation passed." in captured.out
    assert "managed nix config keys passed, key count 1." in captured.out


def test_step_03_fails_a_config_key_mismatch_and_names_the_key(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A managed key this nix does not know is an error naming the file and key."""
    root = _fixture(tmp_path, monkeypatch)
    _write(root / _CONF, "bogus-setting = 1\n")
    monkeypatch.setenv(
        "STUB_PARSE_STDERR", "warning: unknown setting 'bogus-setting'\n"
    )

    code = nix_flake_eval.run(_context(root), ())

    captured = capsys.readouterr()
    assert code == 1
    assert f"{_CONF}: warning: unknown setting 'bogus-setting'" in captured.err
    assert "managed nix config keys passed" not in captured.out


def test_step_03_reuses_the_shared_manifest_result_and_says_so(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A result step 10 already recorded answers without building the artifact."""
    root = _fixture(tmp_path, monkeypatch)
    context = _context(root)
    _write(context.wave / "nucleus-apps-manifest.result", "status=ok\nout=\n")

    code = nix_flake_eval.run(context, ())

    captured = capsys.readouterr()
    assert code == 0
    assert "generated nucleus app manifest matches its derivation." in captured.out
    assert "nucleus-apps build+cmp:" in captured.out
    assert ", reused" in captured.out
    assert not any("nucleus-apps" in call for call in _recorded(tmp_path))


def test_step_03_reuses_a_pre_pinned_nixpkgs_and_skips_the_pin_build(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``NUCLEUS_PINNED_NIXPKGS`` makes the pin phase a reuse, not a build."""
    root = _fixture(tmp_path, monkeypatch)
    pinned = tmp_path / "flake-inputs/nixpkgs"
    monkeypatch.setenv("NUCLEUS_PINNED_NIXPKGS", str(pinned))

    code = nix_flake_eval.run(_context(root), ())

    captured = capsys.readouterr()
    assert code == 0
    assert "nix-flake-eval: pin:" in captured.out
    assert ", reused" in captured.out
    assert not any("flakeInputs" in call for call in _recorded(tmp_path))


def test_step_03_scoped_run_without_nix_files_skips_evaluation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A scoped run with no ``.nix`` path evaluates nothing but still judges keys."""
    root = _fixture(tmp_path, monkeypatch)
    context = make_context(root, number=3, has_args=True)

    code = nix_flake_eval.run(context, ("AGENTS.md",))

    captured = capsys.readouterr()
    assert code == 0
    assert "0 Nix files in scope — nothing to evaluate." in captured.out
    assert "nix flake evaluation passed." not in captured.out
    assert "managed nix config keys passed, key count 1." in captured.out


def test_step_03_skips_the_config_check_under_a_nix_that_lacks_the_setting(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Upstream Nix does not know ``lazy-trees``, so the file is not judged."""
    root = _fixture(tmp_path, monkeypatch)
    monkeypatch.setenv("STUB_PROBE_RC", "1")
    monkeypatch.setenv(
        "STUB_PROBE_STDERR", "error: could not find setting 'lazy-trees'\n"
    )

    code = nix_flake_eval.run(_context(root), ())

    captured = capsys.readouterr()
    assert code == 0
    assert captured.err == ""
    assert "no managed nix config judged on MacBook" in captured.out


def test_step_03_fails_when_the_flavor_probe_cannot_answer(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A probe failure that is not the upstream answer is broken, never a skip."""
    root = _fixture(tmp_path, monkeypatch)
    monkeypatch.setenv("STUB_PROBE_RC", "1")
    monkeypatch.setenv(
        "STUB_PROBE_STDERR",
        "error: opening lock file '/nix/var/nix/db/big-lock': Permission denied\n",
    )

    code = nix_flake_eval.run(_context(root), ())

    captured = capsys.readouterr()
    assert code == 1
    assert f"{_CONF}: nix could not report whether it knows the managed settings" in (
        captured.err
    )
    assert "Permission denied" in captured.err
    assert "no managed nix config judged" not in captured.out


def test_step_03_does_not_classify_an_unrelated_warning_as_upstream(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Only the quoted probe name inline is the upstream not-a-setting answer."""
    root = _fixture(tmp_path, monkeypatch)
    monkeypatch.setenv("STUB_PROBE_RC", "1")
    monkeypatch.setenv(
        "STUB_PROBE_STDERR",
        "warning: unknown setting 'build-provenance-tags'\n"
        "error: lazy-trees unavailable: Permission denied\n",
    )

    code = nix_flake_eval.run(_context(root), ())

    captured = capsys.readouterr()
    assert code == 1
    assert "could not report whether it knows the managed settings" in captured.err
    assert "build-provenance-tags" in captured.err
    assert "no managed nix config judged" not in captured.out


def test_step_03_fails_a_missing_managed_config(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A consuming nix with no managed file is a defect, not a vacuous pass."""
    root = _fixture(tmp_path, monkeypatch)
    (root / _CONF).unlink()
    context = _context(root)

    code = nix_flake_eval._config_keys(context, nix_flake_eval._Session(context))

    captured = capsys.readouterr()
    assert code is False
    assert f"{_CONF}: managed nix config not found" in captured.err


def test_step_03_reports_an_unattributed_unknown_setting_as_not_a_file_defect(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A warning about a name the file never declares is reported, not failed."""
    root = _fixture(tmp_path, monkeypatch)
    monkeypatch.setenv(
        "STUB_PARSE_STDERR", "warning: unknown setting 'outside-scope-setting'\n"
    )

    code = nix_flake_eval.run(_context(root), ())

    captured = capsys.readouterr()
    assert code == 0
    assert captured.err == ""
    assert "unattributed warning from outside the managed config" in captured.out
    assert "outside-scope-setting" in captured.out


@pytest.mark.parametrize(
    ("text", "expected"),
    (
        ("# prose\n\n   \n# max-jobs = 2\nkeep-outputs = true\n", ("keep-outputs",)),
        ("max-jobs = 2\ncores = 2\ncores = 2\n", ("max-jobs", "cores", "cores")),
        ("# bogus-setting is not a setting\n", ()),
    ),
)
def test_step_03_reads_only_setting_names_from_the_managed_config(
    tmp_path: Path, text: str, expected: tuple[str, ...]
) -> None:
    """Comments, blanks, and prose never become keys; duplicates stay counted."""
    config = _write(tmp_path / _CONF, text)

    assert nix_flake_eval._declared_keys(config) == expected


def test_step_03_names_a_hermetic_eval_that_reads_the_environment(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An env-var dependency is named separately from an unexpected failure."""
    root = _fixture(tmp_path, monkeypatch)
    monkeypatch.setenv("STUB_FAIL", "eval --raw ./src#darwinConfigurations")
    monkeypatch.setenv(
        "STUB_FAIL_STDERR", "error: required argument 'repoRoot' was not supplied\n"
    )

    code = nix_flake_eval.run(_context(root), ())

    captured = capsys.readouterr()
    assert code == 1
    assert "hermetic eval regressed to env-var dependency, darwin toplevel" in (
        captured.err
    )


def test_step_03_names_a_poisoned_eval_cache_record(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A poisoned cache record gets its cause and remedy instead of a generic failure."""
    root = _fixture(tmp_path, monkeypatch)
    monkeypatch.setenv("STUB_FAIL", "eval --raw ./src#darwinConfigurations")
    monkeypatch.setenv(
        "STUB_FAIL_STDERR",
        "error: evaluation of cached failed attribute "
        "'darwinConfigurations.MacBook.config.system.build.toplevel' unexpectedly "
        "succeeded\n",
    )

    code = nix_flake_eval.run(_context(root), ())

    captured = capsys.readouterr()
    assert code == 1
    assert "hermetic eval hit a poisoned eval-cache record for darwin toplevel" in (
        captured.err
    )


def test_step_03_reports_a_passing_nixf_tidy_run(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A lint run with no findings says it passed and prints its timing."""
    root = _fixture(tmp_path, monkeypatch)
    _write(root / "src/one.nix", "{ }\n")
    context = make_context(root, number=3, cached_nix_paths=("src/one.nix",))

    code = nix_flake_eval.run(context, ())

    captured = capsys.readouterr()
    assert code == 0
    assert "nixf-tidy lint passed." in captured.out
    assert "nix-flake-eval: nixf-tidy:" in captured.out


def test_step_03_reports_nixf_tidy_issues_with_their_file(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A lint finding keeps the file, the rule name, and the message."""
    root = _fixture(tmp_path, monkeypatch)
    _write(root / "src/one.nix", "{ }\n")
    monkeypatch.setenv(
        "STUB_NIXF_OUT", json.dumps([{"sname": "W01", "message": "bad binding"}])
    )
    context = make_context(root, number=3, cached_nix_paths=("src/one.nix",))

    code = nix_flake_eval.run(context, ())

    captured = capsys.readouterr()
    assert code == 1
    assert "src/one.nix: W01: bad binding" in captured.err


def test_step_03_reports_a_failed_system_probe_and_evaluates_no_attribute(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A probe that names no system is reported, never turned into an attribute path."""
    root = _fixture(tmp_path, monkeypatch)
    monkeypatch.setenv("STUB_FAIL", "config show system")
    monkeypatch.setenv(
        "STUB_FAIL_STDERR",
        "error: opening lock file '/nix/var/nix/db/big-lock': Permission denied\n",
    )

    code = nix_flake_eval.run(_context(root), ())

    captured = capsys.readouterr()
    assert code == 1
    assert "nix config show system failed, exit 1" in captured.err
    assert "Permission denied" in captured.err
    assert "path:./src#packages." not in captured.err
    assert ".drvPath" not in captured.err
    assert "nix devShell evaluation passed." not in captured.out
    assert "nix eval devShells." not in captured.out
    recorded = _recorded(tmp_path)
    assert not any(call.startswith("eval path:./src#packages.") for call in recorded)
    assert not any(
        call.startswith("eval --raw path:./src#devShells") for call in recorded
    )
    assert (
        "winget allow-list freshness not checked: nix config show system"
        in captured.out
    )


def test_step_03_reports_a_probe_that_names_no_system(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A probe that exits zero with empty output is broken too, not evaluated."""
    root = _fixture(tmp_path, monkeypatch)
    monkeypatch.setenv("STUB_SYSTEM", "")

    code = nix_flake_eval.run(_context(root), ())

    captured = capsys.readouterr()
    assert code == 1
    assert "nix config show system printed no system" in captured.err
    assert "path:./src#packages." not in captured.err


def test_step_03_prints_a_failed_nixf_tidy_run_own_output(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A failing lint run names the file and exit, then prints what it said."""
    root = _fixture(tmp_path, monkeypatch)
    _write(root / "src/one.nix", "{ }\n")
    monkeypatch.setenv("STUB_NIXF_RC", "1")
    monkeypatch.setenv("STUB_NIXF_OUT", "partial output\n")
    monkeypatch.setenv("STUB_NIXF_STDERR", "error: parse error at 1:1\n")
    context = make_context(root, number=3, cached_nix_paths=("src/one.nix",))

    code = nix_flake_eval.run(context, ())

    captured = capsys.readouterr()
    assert code == 1
    assert "src/one.nix: nixf-tidy failed, exit 1:" in captured.err
    assert "partial output" in captured.err
    assert "error: parse error at 1:1" in captured.err
    assert "nixf-tidy lint passed." not in captured.out


def test_step_03_hermetic_phase_inherits_the_runner_nix_config(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The hermetic child reads the session's config, including what the step added."""
    root = _fixture(tmp_path, monkeypatch)
    session = nix_flake_eval._Session(_context(root))
    session.environment["NIX_CONFIG"] = "connect-timeout = 5\neval-cache = false"

    assert nix_flake_eval._hermetic(session) is True

    captured = capsys.readouterr()
    assert "hermetic eval: darwin toplevel passed" in captured.out
    inherited = {
        line: config
        for line, config in _recorded_configs(tmp_path)
        if line.startswith("eval --raw ./src#")
    }
    assert set(inherited) == {
        "eval --raw ./src#darwinConfigurations.MacBook.config.system.build.toplevel.drvPath",
        "eval --raw ./src#nixosConfigurations.NixOS.config.system.build.toplevel.drvPath",
    }
    assert set(inherited.values()) == {"connect-timeout = 5\neval-cache = false"}


def test_space_policy_nix_evals_from_the_one_json_and_has_no_literal_copies(
    tmp_path: Path,
) -> None:
    """All three Nix values come from the JSON, and no consumer repeats literals."""
    policy = json.loads(
        (REPO_ROOT / "src" / "nucleus" / "space-policy.json").read_text(
            encoding="utf-8"
        )
    )
    minimum = policy["minFreeBytes"]
    maximum = policy["maxFreeBytes"]
    root = str(REPO_ROOT)
    expression = f"""let
  root = builtins.toPath {json.dumps(root)};
  space = import (root + "/src/nucleus/config/nix/space-policy.nix");
  nixPolicy = space.mkNixSpacePolicy space.policy;
  stubLib = {{
    mkMerge = xs: xs;
    optionalAttrs = cond: attrs: if cond then attrs else {{}};
    mkAfter = x: x;
  }};
  posix = import (root + "/src/nucleus/posix/base.nix") {{
    config = {{}};
    hostName = "NixOS";
    lib = stubLib;
    options = {{}};
    pkgs = {{}};
    nucleusApps = {{}};
    repoRoot = toString root;
    username = "tester";
  }};
  posixSettings = (builtins.head (builtins.filter (item: item ? nix) posix.config)).nix.settings;
  macbook = import (root + "/src/nucleus_macos/host/base.nix") {{ username = "tester"; }};
in {{
  shared = {{ inherit (nixPolicy) min-free max-free; }};
  nixos = {{ inherit (posixSettings) min-free max-free; }};
  macbook = macbook.environment.etc."nix/nix.custom.conf".text;
}}
"""
    expression_path = tmp_path / "space-policy.nix"
    expression_path.write_text(expression, encoding="utf-8")
    completed = capture(
        (
            require_tool("nix-instantiate"),
            "--eval",
            "--strict",
            "--json",
            str(expression_path),
        ),
        cwd=tmp_path,
    )
    assert completed.returncode == 0, completed.stderr
    evaluated = json.loads(completed.stdout)
    assert evaluated["shared"] == {"min-free": minimum, "max-free": maximum}
    assert evaluated["nixos"] == {"min-free": minimum, "max-free": maximum}
    macbook = evaluated["macbook"]
    assert f"min-free = {minimum}\n" in macbook
    assert f"max-free = {maximum}\n" in macbook
    for relative in (
        "src/nucleus/posix/base.nix",
        "src/nucleus_macos/host/base.nix",
        "src/nucleus/config/nix/nix.custom.MacBook.conf",
        "src/nucleus/config/nix/space-policy.nix",
        "src/nucleus_apply/env.py",
        "src/nucleus_apply/cli.py",
        "src/nucleus_apply/usage.txt",
    ):
        text = (REPO_ROOT / relative).read_text(encoding="utf-8")
        assert str(minimum) not in text, relative
        assert str(maximum) not in text, relative
