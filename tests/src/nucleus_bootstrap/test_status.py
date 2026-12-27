"""Tests for bootstrap dependency probes, status lines, and preflight aggregation."""

import json
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

import pytest

from nucleus.core import process
from nucleus_bootstrap import status, versions
from nucleus_bootstrap.console import BootstrapError

"""Public API of this test module (empty)."""
__all__ = ()

"""The probed locations the status lines print, in this host's spelling."""
_SOPS = Path("/usr/bin/sops")

"""The 7-Zip location a ``latest`` pin reports."""
_SEVEN_ZIP = Path("/usr/bin/7zz")

"""The PowerShell module location both convergence paths report."""
_ANALYZER = Path("/opt/modules/PSScriptAnalyzer")


def _runner(
    calls: list[tuple[str, ...]],
    *,
    stdout: str = "",
    stderr: str = "",
    returncode: int = 0,
) -> Callable[..., process.Completed]:
    """Return a runner that records each argv and returns one fixed result."""

    def run(argv: Sequence[str], **options: object) -> process.Completed:
        """Record the argv and return the fixed completed result."""
        calls.append(tuple(argv))
        return process.Completed(
            argv=tuple(argv), returncode=returncode, stdout=stdout, stderr=stderr
        )

    return run


def _whicher(paths: Mapping[str, str]) -> Callable[[str], str | None]:
    """Return a lookup that resolves only the binary names in ``paths``."""

    def which(name: str) -> str | None:
        """Return the configured path for ``name``, or ``None``."""
        return paths.get(name)

    return which


def _found(
    dependency: status.Dependency,
    version: str,
    path: Path = _SOPS,
) -> status.Found:
    """Return a found probe result for ``dependency`` at ``path``."""
    return status.Found(dependency=dependency, path=path, version=version)


def test_parse_version_takes_first_dotted_version() -> None:
    """Plain tool output yields its first dotted version."""
    assert status.parse_version("sops 3.11.0") == "3.11.0"
    assert status.parse_version("PowerShell 7.6.9.0") == "7.6.9.0"


def test_parse_version_accepts_a_leading_v() -> None:
    """A leading ``v`` on the version is not part of the captured version."""
    assert status.parse_version("Packer v1.16.0") == "1.16.0"
    assert status.parse_version("yq version v4.53.3") == "4.53.3"


def test_parse_version_reads_gnu_banners() -> None:
    """GNU banners report the tool version before its libraries."""
    output = "gpg (GnuPG) 2.5.24\nlibgcrypt 1.11.2\n"
    assert status.parse_version(output) == "2.5.24"


def test_parse_version_rejects_output_without_a_version() -> None:
    """Output without a dotted version has no parsed version."""
    assert status.parse_version("nothing useful here") is None


def test_compare_versions_orders_numerically_not_lexically() -> None:
    """Version parts compare as integers and pad missing trailing segments."""
    assert status.compare_versions("2.5.9", "2.5.24") < 0
    assert status.compare_versions("2.5.24", "2.5.9") > 0
    assert status.compare_versions("1.3", "1.3.0") == 0
    assert status.compare_versions("7.6.10", "7.6.9.0") > 0


def test_probe_table_covers_every_tool_on_both_platforms() -> None:
    """Every declared bootstrap tool carries binaries and version argv per host."""
    expected = {
        "nix",
        "7zip",
        "gnupg",
        "sops",
        "ssh-to-age",
        "dsc",
        "bun",
        "packer",
        "treefmt",
        "pwsh",
        "actionlint",
        "check-jsonschema",
        "pinact",
        "shfmt",
        "taplo",
        "yamllint",
        "yq",
        "zizmor",
    }
    assert set(status.PROBE_TABLE) == expected
    for tool, platforms in status.PROBE_TABLE.items():
        for platform in ("posix", "windows"):
            spec = platforms[platform]
            assert spec.binaries, tool
            assert spec.version_argv, tool
    assert status.PROBE_TABLE["7zip"]["posix"].binaries == ("7zz",)
    assert status.PROBE_TABLE["7zip"]["windows"].binaries == ("7z",)
    assert status.PROBE_TABLE["gnupg"]["posix"].binaries == ("gpg",)
    assert status.PROBE_TABLE["gnupg"]["windows"].binaries == ("gpg",)


def test_probe_table_version_argv_reads_reported_versions() -> None:
    """Tools with non-default version commands carry their real argv."""
    assert status.PROBE_TABLE["7zip"]["posix"].version_argv == ("i",)
    assert status.PROBE_TABLE["packer"]["posix"].version_argv == ("version",)
    assert status.PROBE_TABLE["sops"]["windows"].version_argv == ("--version",)


@pytest.mark.parametrize("platform", ("posix", "windows"))
@pytest.mark.parametrize("tool", tuple(status.PROBE_TABLE))
def test_probe_uses_every_tool_binary_and_argument_table(
    tool: str, platform: str
) -> None:
    """Every tool resolves through its table binary and passes its version argv."""
    seen: list[str] = []
    calls: list[tuple[str, ...]] = []

    def which(name: str) -> str | None:
        """Record the requested binary name and resolve it."""
        seen.append(name)
        return f"/bin/{name}"

    spec = status.PROBE_TABLE[tool][platform]
    dependency = status.dependency(tool, "1.0.0", platform=platform)
    result = status.probe(
        dependency,
        which=which,
        run=_runner(calls, stdout=f"{tool} v1.2.3\n"),
    )
    binary = spec.binaries[0]
    assert isinstance(result, status.Found)
    assert result.path == Path(f"/bin/{binary}")
    assert result.version == "1.2.3"
    assert calls == [(str(Path(f"/bin/{binary}")), *spec.version_argv)]
    assert seen == [binary]


def test_probe_missing_executable_returns_missing_without_running() -> None:
    """An unresolvable binary is missing and invokes no child."""
    calls: list[tuple[str, ...]] = []
    dependency = status.dependency("sops", "3.11.0")
    result = status.probe(
        dependency,
        which=_whicher({}),
        run=_runner(calls, stdout="unused"),
    )
    assert result == status.Missing(dependency)
    assert calls == []


def test_probe_reads_stdout_version() -> None:
    """A found executable reports its parsed version and resolved path."""
    calls: list[tuple[str, ...]] = []
    dependency = status.dependency("sops", "3.11.0")
    result = status.probe(
        dependency,
        which=_whicher({"sops": "/usr/bin/sops"}),
        run=_runner(calls, stdout="sops 3.12.2\n"),
    )
    assert result == status.Found(dependency=dependency, path=_SOPS, version="3.12.2")
    assert calls == [(str(_SOPS), "--version")]


def test_probe_reads_stderr_only_banner() -> None:
    """A banner written only to stderr still yields its version."""
    calls: list[tuple[str, ...]] = []
    dependency = status.dependency("ssh-to-age", "1.3.0")
    result = status.probe(
        dependency,
        which=_whicher({"ssh-to-age": "/usr/bin/ssh-to-age"}),
        run=_runner(calls, stderr="ssh-to-age 1.3.0\n"),
    )
    assert result == status.Found(
        dependency=dependency,
        path=Path("/usr/bin/ssh-to-age"),
        version="1.3.0",
    )


def test_probe_uses_tool_specific_version_argv() -> None:
    """Packer runs ``version`` and 7-Zip runs ``i``."""
    calls: list[tuple[str, ...]] = []
    packer = status.dependency("packer", "1.16.0")
    result = status.probe(
        packer,
        which=_whicher({"packer": "/usr/bin/packer"}),
        run=_runner(calls, stdout="Packer v1.16.0\n"),
    )
    packer_path = Path("/usr/bin/packer")
    assert result == _found(packer, "1.16.0", packer_path)
    assert calls == [(str(packer_path), "version")]
    seven_zip = status.dependency("7zip", "latest", platform="posix")
    calls.clear()
    result = status.probe(
        seven_zip,
        which=_whicher({"7zz": "/usr/bin/7zz"}),
        run=_runner(calls, stdout="7-Zip [64] 26.02 (x64)\n"),
    )
    assert result == _found(seven_zip, "26.02", _SEVEN_ZIP)
    assert calls == [(str(_SEVEN_ZIP), "i")]


def test_probe_prefers_an_existing_explicit_location(tmp_path: Path) -> None:
    """A dependency carrying an existing location probes it without PATH."""
    exe = tmp_path / "gpg"
    exe.write_text("binary", encoding="utf-8")
    dependency = status.Dependency(
        name="gnupg",
        binaries=("gpg",),
        minimum="2.5.24",
        scope=None,
        version_argv=("--version",),
        location=exe,
    )
    calls: list[tuple[str, ...]] = []
    result = status.probe(
        dependency,
        which=_whicher({}),
        run=_runner(calls, stdout="gpg (GnuPG) 2.5.24\n"),
    )
    assert result == _found(dependency, "2.5.24", exe)
    assert calls == [(str(exe), "--version")]


def test_probe_non_zero_exit_is_a_hard_failure_naming_tool_and_output() -> None:
    """A non-zero version command records its status and output."""
    calls: list[tuple[str, ...]] = []
    dependency = status.dependency("sops", "3.11.0")
    result = status.probe(
        dependency,
        which=_whicher({"sops": "/usr/bin/sops"}),
        run=_runner(calls, returncode=2, stderr="sops: cannot read config\n"),
    )
    assert isinstance(result, status.Broken)
    assert result.exit_status == 2
    assert result.message == (
        "sops version command exited with status 2: sops: cannot read config"
    )


def test_probe_non_zero_exit_fails_even_when_output_has_a_version() -> None:
    """A failing version command is not accepted because it printed a version."""
    calls: list[tuple[str, ...]] = []
    dependency = status.dependency("sops", "3.11.0")
    result = status.probe(
        dependency,
        which=_whicher({"sops": "/usr/bin/sops"}),
        run=_runner(calls, stdout="sops 3.11.0\n", returncode=1, stderr="boom"),
    )
    assert isinstance(result, status.Broken)
    assert result.exit_status == 1
    assert "sops" in result.message
    assert "boom" in result.message


def test_probe_output_without_version_is_a_hard_failure_naming_tool_and_output() -> (
    None
):
    """A zero-exit version command with no dotted version is unresolved."""
    calls: list[tuple[str, ...]] = []
    dependency = status.dependency("sops", "3.11.0")
    result = status.probe(
        dependency,
        which=_whicher({"sops": "/usr/bin/sops"}),
        run=_runner(calls, stdout="no version here"),
    )
    assert isinstance(result, status.Broken)
    assert result.exit_status is None
    assert result.message == "sops version command reported no version: no version here"


def test_converge_default_verification_uses_the_explicit_runner(
    tmp_path: Path,
) -> None:
    """Converge verifies the installed path through the provided runner."""
    dependency = status.dependency("sops", "3.11.0")
    installed = tmp_path / "sops"
    installed.write_bytes(b"")
    calls: list[tuple[str, ...]] = []
    lines: list[str] = []

    def install() -> Path:
        """Return the installed path the default verifier probes."""
        return installed

    status.converge(
        dependency,
        status.Missing(dependency),
        install,
        run=_runner(calls, stdout="sops 3.11.0\n"),
        emit=lines.append,
    )
    assert calls == [(str(installed), "--version")]
    assert lines == [
        "sops 3.11.0 missing; installing",
        f"sops 3.11.0 installed at {installed}",
    ]


def test_message_texts_match_the_contract() -> None:
    """Each status line is the exact sentence-case form without the label."""
    sops = status.dependency("sops", "3.11.0")
    ready = _found(sops, "3.11.0")
    assert status.meets_minimum(ready)
    assert not status.is_newer(ready)
    assert status.ready_line(ready) == f"sops 3.11.0 ready at {_SOPS}"
    assert status.installed_line(ready) == f"sops 3.11.0 installed at {_SOPS}"
    newer = _found(sops, "3.12.2")
    assert status.meets_minimum(newer)
    assert status.is_newer(newer)
    assert status.ready_line(newer) == (
        f"sops 3.12.2 ready at {_SOPS}; newer than required 3.11.0"
    )
    assert status.installed_line(newer) == (
        f"sops 3.12.2 installed at {_SOPS}; newer than required 3.11.0"
    )
    older = _found(sops, "3.10.0")
    assert not status.meets_minimum(older)
    assert status.older_line(older) == (
        f"sops 3.10.0 at {_SOPS}; older than required 3.11.0, installing"
    )
    assert status.missing_line(status.Missing(sops)) == (
        "sops 3.11.0 missing; installing"
    )


def test_latest_pin_accepts_any_reported_version_without_annotation() -> None:
    """A ``latest`` pin reports the actual version and never a newer note."""
    seven_zip = status.dependency("7zip", "latest", platform="posix")
    found = _found(seven_zip, "26.02", _SEVEN_ZIP)
    assert status.meets_minimum(found)
    assert not status.is_newer(found)
    assert status.ready_line(found) == f"7zip 26.02 ready at {_SEVEN_ZIP}"
    assert status.installed_line(found) == f"7zip 26.02 installed at {_SEVEN_ZIP}"
    assert status.missing_line(status.Missing(seven_zip)) == (
        "7zip latest missing; installing"
    )
    none_minimum = status.Dependency(
        name="7zip",
        binaries=("7zz",),
        minimum=None,
        scope=None,
        version_argv=("i",),
    )
    assert status.meets_minimum(_found(none_minimum, "1.00", _SEVEN_ZIP))
    assert not status.is_newer(_found(none_minimum, "1.00", _SEVEN_ZIP))
    assert status.missing_line(status.Missing(none_minimum)) == (
        "7zip latest missing; installing"
    )


def test_nix_reboot_line_states_the_reboot_requirement() -> None:
    """The Nix reboot after line keeps the existing macOS manual wording."""
    assert status.NIX_REBOOT_MESSAGE == (
        "Reboot once to materialize /nix, then re-run bootstrap.sh. "
        "See src/nucleus_macos/host/MANUAL.md."
    )


def test_converge_present_equal_emits_one_ready_line_and_no_install() -> None:
    """A present tool at the pin emits one ready line and never installs."""
    dependency = status.dependency("sops", "3.11.0")
    result = _found(dependency, "3.11.0")
    lines: list[str] = []
    installs: list[str] = []

    def install() -> Path:
        """Record an install the test expects never to happen."""
        installs.append("install")
        return Path("/usr/bin/sops")

    status.converge(dependency, result, install, run=_runner([]), emit=lines.append)
    assert lines == [f"sops 3.11.0 ready at {_SOPS}"]
    assert installs == []


def test_converge_present_newer_emits_one_ready_line_and_no_install() -> None:
    """A newer present tool emits the annotated ready line and never installs."""
    dependency = status.dependency("sops", "3.11.0")
    result = _found(dependency, "3.12.2")
    lines: list[str] = []
    installs: list[str] = []

    def install() -> Path:
        """Record an install the test expects never to happen."""
        installs.append("install")
        return Path("/usr/bin/sops")

    status.converge(dependency, result, install, run=_runner([]), emit=lines.append)
    assert lines == [f"sops 3.12.2 ready at {_SOPS}; newer than required 3.11.0"]
    assert installs == []


def test_converge_missing_emits_before_then_installs_once_then_after() -> None:
    """Missing emits one before line, installs once, verifies, then emits after."""
    dependency = status.dependency("sops", "3.11.0")
    events: list[str] = []

    def install() -> Path:
        """Record the single install between the status lines."""
        events.append("install")
        return Path("/usr/bin/sops")

    def verify(dep: status.Dependency, path: Path) -> status.ProbeResult:
        """Record the post-install probe and report the installed version."""
        events.append("verify")
        assert dep == dependency
        assert path == Path("/usr/bin/sops")
        return _found(dep, "3.11.0", path)

    def emit(message: str) -> None:
        """Record each status line in emission order."""
        events.append(f"emit:{message}")

    status.converge(
        dependency,
        status.Missing(dependency),
        install,
        run=_runner([]),
        verify=verify,
        emit=emit,
    )
    assert events == [
        "emit:sops 3.11.0 missing; installing",
        "install",
        "verify",
        f"emit:sops 3.11.0 installed at {_SOPS}",
    ]


def test_converge_older_emits_before_then_reinstalls_once() -> None:
    """An older present tool emits one older line then reinstalls once."""
    dependency = status.dependency("sops", "3.11.0")
    events: list[str] = []

    def install() -> Path:
        """Record the single reinstall between the status lines."""
        events.append("install")
        return Path("/usr/bin/sops")

    def verify(dep: status.Dependency, path: Path) -> status.ProbeResult:
        """Record verification and report a newer installed version."""
        events.append("verify")
        return _found(dep, "3.12.2", path)

    def emit(message: str) -> None:
        """Record each status line in emission order."""
        events.append(f"emit:{message}")

    status.converge(
        dependency,
        _found(dependency, "3.10.0"),
        install,
        run=_runner([]),
        verify=verify,
        emit=emit,
    )
    assert events == [
        f"emit:sops 3.10.0 at {_SOPS}; older than required 3.11.0, installing",
        "install",
        "verify",
        f"emit:sops 3.12.2 installed at {_SOPS}; newer than required 3.11.0",
    ]


def test_converge_install_failure_keeps_child_status_and_no_after_line() -> None:
    """A failed installer retains its status and emits no false after line."""
    dependency = status.dependency("sops", "3.11.0")
    lines: list[str] = []

    def install() -> Path:
        """Fail with the child status the run must preserve."""
        raise BootstrapError("", 17, reported=True)

    with pytest.raises(BootstrapError) as raised:
        status.converge(
            dependency,
            status.Missing(dependency),
            install,
            run=_runner([]),
            emit=lines.append,
        )
    assert raised.value.code == 17
    assert raised.value.reported is True
    assert lines == ["sops 3.11.0 missing; installing"]


def test_converge_post_install_too_old_is_a_hard_error_without_after_line(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A post-install version still below the minimum fails with no after line."""
    dependency = status.dependency("sops", "3.11.0")
    lines: list[str] = []

    def install() -> Path:
        """Return the installed path."""
        return Path("/usr/bin/sops")

    def verify(dep: status.Dependency, path: Path) -> status.ProbeResult:
        """Report a version still older than the minimum."""
        return _found(dep, "3.10.0", path)

    with pytest.raises(BootstrapError) as raised:
        status.converge(
            dependency,
            status.Missing(dependency),
            install,
            run=_runner([]),
            verify=verify,
            emit=lines.append,
        )
    assert raised.value.code == 1
    assert lines == ["sops 3.11.0 missing; installing"]
    err = capsys.readouterr().err
    assert f"sops 3.10.0 installed at {_SOPS}" in err
    assert "older than required 3.11.0" in err


def test_converge_post_install_missing_is_a_hard_error_without_after_line(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A post-install missing result fails with no after line."""
    dependency = status.dependency("sops", "3.11.0")
    lines: list[str] = []

    def install() -> Path:
        """Return the installed path."""
        return Path("/usr/bin/sops")

    def verify(dep: status.Dependency, path: Path) -> status.ProbeResult:
        """Report the installed tool as missing after installation."""
        return status.Missing(dep)

    with pytest.raises(BootstrapError) as raised:
        status.converge(
            dependency,
            status.Missing(dependency),
            install,
            run=_runner([]),
            verify=verify,
            emit=lines.append,
        )
    assert raised.value.code == 1
    assert lines == ["sops 3.11.0 missing; installing"]
    err = capsys.readouterr().err
    assert f"sops missing at {_SOPS} after installation" in err


def test_problems_collects_every_probe_failure_and_reports_summary() -> None:
    """Every probe failure becomes one error line, then one summary error."""
    calls: list[tuple[str, ...]] = []
    outputs = {
        str(Path("/bin/sops")): process.Completed(
            argv=(), returncode=2, stdout="", stderr="splat"
        ),
        str(Path("/bin/gpg")): process.Completed(
            argv=(), returncode=0, stdout="nothing useful", stderr=""
        ),
        str(Path("/bin/ssh-to-age")): process.Completed(
            argv=(), returncode=0, stdout="1.3.0", stderr=""
        ),
    }

    def run(argv: Sequence[str], **options: object) -> process.Completed:
        """Return the scripted result for the probed executable."""
        calls.append(tuple(argv))
        return outputs[argv[0]]

    dependencies = (
        status.dependency("sops", "3.11.0"),
        status.dependency("gnupg", "2.5.24"),
        status.dependency("ssh-to-age", "1.3.0"),
    )
    which = _whicher(
        {"sops": "/bin/sops", "gpg": "/bin/gpg", "ssh-to-age": "/bin/ssh-to-age"}
    )
    results = status.probe_dependencies(dependencies, which=which, run=run)
    assert len(results) == 3
    assert len(calls) == 3
    assert isinstance(results[2], status.Found)
    problems = status.Problems().with_results(results)
    assert problems.count == 2
    assert problems.messages == (
        "sops version command exited with status 2: splat",
        "gnupg version command reported no version: nothing useful",
    )
    assert problems.summary == "bootstrap stopped after 2 problems"
    lines: list[str] = []
    problems.report(write_error=lines.append, error=lines.append)
    assert lines == [
        "sops version command exited with status 2: splat",
        "gnupg version command reported no version: nothing useful",
        "bootstrap stopped after 2 problems",
    ]


def test_problems_with_message_and_empty_report_emit_nothing() -> None:
    """The record appends arbitrary prerequisite messages and empty is silent."""
    problems = status.Problems().with_message("bash 3.2 is required")
    assert problems.count == 1
    assert problems.messages == ("bash 3.2 is required",)
    lines: list[str] = []
    status.Problems().report(write_error=lines.append, error=lines.append)
    assert lines == []


def test_problems_default_report_writes_errors_and_raises_summary(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The default report emits each line through console and raises the summary."""
    problems = status.Problems(("one", "two"))
    with pytest.raises(BootstrapError) as raised:
        problems.report()
    assert raised.value.code == 1
    assert raised.value.reported is True
    err = capsys.readouterr().err
    assert "one" in err
    assert "two" in err
    assert "bootstrap stopped after 2 problems" in err


def test_parse_module_listing_reads_name_version_and_location() -> None:
    """A PowerShell module listing parses into name, version, and location."""
    output = (
        "PSScriptAnalyzer|1.25.0|/opt/modules/PSScriptAnalyzer\n"
        "\n"
        "powershell-yaml|0.4.12|/Users/me/Modules/powershell-yaml\n"
    )
    assert status.parse_module_listing(output) == (
        status.ModuleInstall(
            name="PSScriptAnalyzer",
            version="1.25.0",
            location=Path("/opt/modules/PSScriptAnalyzer"),
        ),
        status.ModuleInstall(
            name="powershell-yaml",
            version="0.4.12",
            location=Path("/Users/me/Modules/powershell-yaml"),
        ),
    )


def test_probe_lockfile_modules_compares_against_psgallery_pins(tmp_path: Path) -> None:
    """Lockfile psgallery pins drive the module probe through psgallery_minimums."""
    lockfile = tmp_path / "lockfile.json"
    lockfile.write_text(
        json.dumps(
            {
                "psgallery": {
                    "powershell-yaml": "0.4.12",
                    "PSScriptAnalyzer": {"version": "1.25.0", "hash": "abc"},
                }
            }
        ),
        encoding="utf-8",
    )
    listing = (
        "PSScriptAnalyzer|1.25.0|/opt/modules/PSScriptAnalyzer\n"
        "powershell-yaml|0.4.12|/opt/modules/powershell-yaml\n"
    )
    assert versions.psgallery_minimums(lockfile) == (
        ("PSScriptAnalyzer", "1.25.0"),
        ("powershell-yaml", "0.4.12"),
    )
    results = status.probe_lockfile_modules(lockfile, listing)
    assert results == (
        status.Found(
            dependency=status.module_dependency("PSScriptAnalyzer", "1.25.0"),
            path=Path("/opt/modules/PSScriptAnalyzer"),
            version="1.25.0",
        ),
        status.Found(
            dependency=status.module_dependency("powershell-yaml", "0.4.12"),
            path=Path("/opt/modules/powershell-yaml"),
            version="0.4.12",
        ),
    )
    assert all(
        status.meets_minimum(result)
        for result in results
        if isinstance(result, status.Found)
    )


def test_probe_modules_annotates_newer_reinstalls_older_and_marks_missing() -> None:
    """Modules follow the same at-pin, newer, older, and missing policy."""
    pins = (
        ("PSScriptAnalyzer", "1.25.0"),
        ("powershell-yaml", "0.4.12"),
        ("Other", "1.0.0"),
    )
    listing = (
        "PSScriptAnalyzer|1.26.0|/opt/modules/PSScriptAnalyzer\n"
        "powershell-yaml|0.4.11|/opt/modules/powershell-yaml\n"
    )
    results = status.probe_modules(pins, listing)
    analysis, yaml_module, missing = results
    assert isinstance(analysis, status.Found)
    assert status.ready_line(analysis) == (
        f"PSScriptAnalyzer 1.26.0 ready at {_ANALYZER}; newer than required 1.25.0"
    )
    assert isinstance(yaml_module, status.Found)
    assert not status.meets_minimum(yaml_module)
    assert status.older_line(yaml_module) == (
        f"powershell-yaml 0.4.11 at {Path('/opt/modules/powershell-yaml')}; "
        "older than required 0.4.12, installing"
    )
    assert isinstance(missing, status.Missing)
    assert status.missing_line(missing) == "Other 1.0.0 missing; installing"


def test_probe_module_reads_one_module_from_a_listing() -> None:
    """The single-module probe shares the listing parser and pin policy."""
    listing = "PSScriptAnalyzer|1.26.0|/opt/modules/PSScriptAnalyzer\n"
    result = status.probe_module("PSScriptAnalyzer", "1.25.0", listing)
    assert result == status.Found(
        dependency=status.module_dependency("PSScriptAnalyzer", "1.25.0"),
        path=Path("/opt/modules/PSScriptAnalyzer"),
        version="1.26.0",
    )


def test_probe_module_picks_the_highest_listed_copy() -> None:
    """Several listed copies of one module resolve to the highest version."""
    listing = (
        "PSScriptAnalyzer|1.24.0|/opt/old/PSScriptAnalyzer\n"
        "PSScriptAnalyzer|1.25.0|/opt/new/PSScriptAnalyzer\n"
    )
    results = status.probe_modules((("PSScriptAnalyzer", "1.25.0"),), listing)
    assert results == (
        status.Found(
            dependency=status.module_dependency("PSScriptAnalyzer", "1.25.0"),
            path=Path("/opt/new/PSScriptAnalyzer"),
            version="1.25.0",
        ),
    )


@pytest.mark.parametrize(
    "listing",
    (
        "PSScriptAnalyzer|unknown|/opt/modules/PSScriptAnalyzer\n",
        "PSScriptAnalyzer|1.25.0|\n",
        "PSScriptAnalyzer|1.25.0\n",
    ),
)
def test_unresolved_module_probe_is_a_hard_error(listing: str) -> None:
    """A listing row that cannot resolve a version or location fails hard."""
    with pytest.raises(BootstrapError) as raised:
        status.probe_modules((("PSScriptAnalyzer", "1.25.0"),), listing)
    assert "PSScriptAnalyzer" in str(raised.value)
    assert raised.value.reported is False


def test_module_older_reinstalls_with_shared_convergence() -> None:
    """An older module emits the older line, installs once, and emits installed."""
    dependency = status.module_dependency("PSScriptAnalyzer", "1.25.0")
    lines: list[str] = []
    installs: list[str] = []

    def install() -> Path:
        """Record the single module reinstall."""
        installs.append("install")
        return _ANALYZER

    def verify(dep: status.Dependency, path: Path) -> status.ProbeResult:
        """Report the installed module version."""
        return _found(dep, "1.25.0", path)

    status.converge(
        dependency,
        _found(dependency, "1.24.0", _ANALYZER),
        install,
        run=_runner([]),
        verify=verify,
        emit=lines.append,
    )
    assert installs == ["install"]
    assert lines == [
        (
            f"PSScriptAnalyzer 1.24.0 at {_ANALYZER}; older than required 1.25.0, "
            "installing"
        ),
        f"PSScriptAnalyzer 1.25.0 installed at {_ANALYZER}",
    ]
