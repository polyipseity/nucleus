"""Bootstrap entry scripts: uv ownership, prerequisite checks, and handoff.

The POSIX and Windows entry scripts own uv discovery, minimum-version checks,
installation, and the locked handoff to Python. Python bootstrap owns dependency
installation after that handoff.
"""

import os
import shlex
import stat
import sys
from pathlib import Path

import pytest

from tests.scripts_support import REPO_ROOT, capture, require_tool

"""Public API of this test module (empty)."""
__all__ = ()

"""The POSIX bootstrap installer."""
_POSIX_INSTALLER = REPO_ROOT / "scripts/bootstrap.sh"

"""The Windows bootstrap installer."""
_PS_INSTALLER = REPO_ROOT / "scripts/bootstrap.ps1"

"""The POSIX bootstrap pin file."""
_POSIX_ENV = REPO_ROOT / "scripts/bootstrap.posix.env"

"""The Windows bootstrap pin file."""
_WINDOWS_ENV = REPO_ROOT / "scripts/bootstrap.windows.env"


def _uv_version(path: Path) -> str:
    """Return the pinned uv version from one flat env file."""
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("NUCLEUS_UV_VERSION="):
            return line.partition("=")[2]
    raise AssertionError(f"NUCLEUS_UV_VERSION missing in {path}")


"""The minimum uv version both entry scripts must enforce."""
_PINNED_UV = _uv_version(_POSIX_ENV)

"""The launcher-only flag line every bootstrap help prints after the usage."""
_LAUNCHER_LINE = (
    "  --non-interactive  Forbid privilege prompts "
    "(equivalent to NUCLEUS_NONINTERACTIVE=1).\n"
)


def _write_executable(path: Path, content: str) -> Path:
    """Write an executable file and return it."""
    path.write_text(content, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


def _fake_bash_dir(tmp_path: Path, name: str = "bin") -> Path:
    """Return a bin dir containing bash and dirname symlinks for the POSIX script."""
    bash = require_tool("bash")
    dirname = require_tool("dirname")
    bin_dir = tmp_path / name
    bin_dir.mkdir(exist_ok=True)
    os.symlink(bash, bin_dir / "bash")
    os.symlink(dirname, bin_dir / "dirname")
    return bin_dir


def _fake_curl(
    path: Path, *, version_ok: bool = True, installer_body: str = ""
) -> Path:
    """Write a fake curl shim.

    With ``version_ok`` false, ``curl --version`` fails. Otherwise it records
    installer URL invocations and prints ``installer_body`` for download calls.
    """
    body = f"""#!/usr/bin/env bash
set -euo pipefail
for arg in "$@"; do
  if [ "$arg" = "--version" ]; then
    if [ "{1 if version_ok else 0}" = "1" ]; then
      printf '%s\\n' "curl 8.0.0 (fake)"
      exit 0
    fi
    printf '%s\\n' "curl: broken" >&2
    exit 2
  fi
done
if [ -n "${{NUCLEUS_TEST_CURL_TRACE:-}}" ]; then
  printf '%s\\n' "$*" >>"$NUCLEUS_TEST_CURL_TRACE"
fi
{installer_body}
printf '%s\\n' "fake curl: unsupported invocation: $*" >&2
exit 1
"""
    return _write_executable(path, body)


def _fake_uv(
    path: Path,
    *,
    version: str,
    trace: Path | None = None,
    env_trace: Path | None = None,
    version_exit: int = 0,
    version_output: str | None = None,
) -> Path:
    """Write a fake uv shim that reports a version and records run invocations."""
    trace_line = (
        f'''for _arg in "$@"; do printf '%s\\n' "$_arg"; done >"{trace}"\n'''
        if trace is not None
        else ""
    )
    env_line = (
        f'''printf '%s\\n' "${{NUCLEUS_NONINTERACTIVE:-}}" >"{env_trace}"\n'''
        if env_trace is not None
        else ""
    )
    version_line = (
        version_output if version_output is not None else f"uv {version} (fake)"
    )
    body = f"""#!/usr/bin/env bash
set -euo pipefail
if [ "${{1:-}}" = "--version" ]; then
  if [ "{version_exit}" != "0" ]; then
    printf '%s\\n' "{version_line}" >&2
    exit {version_exit}
  fi
  printf '%s\\n' "{version_line}"
  exit 0
fi
{trace_line}{env_line}exit 0
"""
    return _write_executable(path, body)


def _cmd_echo(text: str) -> str:
    """Return ``text`` escaped for a literal cmd.exe ``echo`` inside a paren block.

    ``!`` stays literal because the cmd.exe stub never enables delayed expansion.
    """
    escaped = text.replace("^", "^^").replace("%", "%%")
    for char in "&|<>()":
        escaped = escaped.replace(char, f"^{char}")
    return escaped


def _write_ps1_stub(
    bin_dir: Path,
    name: str,
    *,
    version_line: str,
    trace: Path | None = None,
    env_trace: Path | None = None,
) -> Path:
    """Write a ``uv`` or ``winget`` stub the PowerShell entry can resolve.

    WHY the platform split: ``Get-Command -CommandType Application`` resolves only
    files the host can execute, so an extensionless shebang script is invisible on
    Windows and the runner's own tool answers instead.
    """
    if sys.platform == "win32":
        path = bin_dir / f"{name}.cmd"
        lines = [
            "@echo off",
            'if "%~1"=="--version" (',
            f"  echo {_cmd_echo(version_line)}",
            "  exit /b 0",
            ")",
        ]
        if trace is not None:
            lines.extend([f'>>"{trace}" (', "  for %%a in (%*) do echo %%~a", ")"])
        if env_trace is not None:
            lines.append(f'>"{env_trace}" echo %NUCLEUS_NONINTERACTIVE%')
        lines.append("exit /b 0")
        path.write_text("\r\n".join(lines) + "\r\n", encoding="ascii")
        return path
    path = bin_dir / name
    body = [
        "#!/usr/bin/env bash",
        "set -eu",
        'if [ "${1-}" = "--version" ]; then',
        f"  printf '%s\\n' '{version_line}'",
        "  exit 0",
        "fi",
    ]
    if trace is not None:
        body.append(f'printf \'%s\\n\' "$@" > "{trace}"')
    if env_trace is not None:
        body.append(f'printf \'%s\\n\' "${{NUCLEUS_NONINTERACTIVE:-}}" > "{env_trace}"')
    body.append("exit 0")
    path.write_text("\n".join(body) + "\n", encoding="utf-8")
    path.chmod(0o755)
    return path


def _fake_uv_installer_script(version: str, *, too_old: bool = False) -> str:
    """Return a fake uv installer body that installs a uv shim into $HOME/.local/bin."""
    installed_version = "0.0.1" if too_old else version
    return f"""mkdir -p "${{HOME}}/.local/bin"
cat > "${{HOME}}/.local/bin/uv" <<'UV'
#!/usr/bin/env bash
set -euo pipefail
if [ "${{1:-}}" = "--version" ]; then
  printf '%s\\n' "uv {installed_version} (installed-fake)"
  exit 0
fi
if [ -n "${{NUCLEUS_TEST_BOOTSTRAP_TRACE:-}}" ]; then
  for _arg in "$@"; do printf '%s\\n' "$_arg"; done >"$NUCLEUS_TEST_BOOTSTRAP_TRACE"
fi
exit 0
UV
chmod +x "${{HOME}}/.local/bin/uv"
exit 0
"""


def _posix_env(
    *,
    home: Path,
    path_value: str,
    trace: Path | None = None,
    curl_trace: Path | None = None,
    force_color: bool = False,
) -> dict[str, str]:
    """Return the environment for a POSIX bootstrap entry test."""
    env = dict(os.environ)
    env.pop("NUCLEUS_BOOTSTRAP_CHECK_DEPS", None)
    env.pop("NUCLEUS_NONINTERACTIVE", None)
    env.pop("NUCLEUS_PRIVILEGE_COMMAND", None)
    env.pop("NO_COLOR", None)
    env.pop("CLICOLOR_FORCE", None)
    env.pop("FORCE_COLOR", None)
    env.update(
        {
            "HOME": str(home),
            "PATH": path_value,
            "NUCLEUS_REPO_ROOT": str(REPO_ROOT),
        }
    )
    if force_color:
        env["FORCE_COLOR"] = "1"
    if trace is not None:
        env["NUCLEUS_TEST_BOOTSTRAP_TRACE"] = str(trace)
    if curl_trace is not None:
        env["NUCLEUS_TEST_CURL_TRACE"] = str(curl_trace)
    return env


def _path_with_system(bin_dir: Path) -> str:
    """Return a PATH that prefers fake shims but keeps standard POSIX tools."""
    return str(bin_dir) + os.pathsep + "/usr/bin:/bin"


def test_posix_env_scrubs_inherited_color_controls(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Inherited color variables are scrubbed and force_color sets only FORCE_COLOR."""
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.setenv("CLICOLOR_FORCE", "1")
    monkeypatch.setenv("FORCE_COLOR", "1")
    scrubbed = _posix_env(home=tmp_path, path_value="/bin")
    assert "NO_COLOR" not in scrubbed
    assert "CLICOLOR_FORCE" not in scrubbed
    assert "FORCE_COLOR" not in scrubbed
    forced = _posix_env(home=tmp_path, path_value="/bin", force_color=True)
    assert "NO_COLOR" not in forced
    assert "CLICOLOR_FORCE" not in forced
    assert forced["FORCE_COLOR"] == "1"


@pytest.mark.skipif(
    sys.platform == "win32", reason="bootstrap.sh is the POSIX installer"
)
def test_bootstrap_sh_reports_missing_curl_and_missing_env_file(tmp_path: Path) -> None:
    """Missing curl is reported with other discoverable prereq problems."""
    bash = require_tool("bash")
    bin_dir = _fake_bash_dir(tmp_path)
    home = tmp_path / "home"
    home.mkdir()
    # The real script reads $SCRIPT_DIR/bootstrap.posix.env. To force a missing
    # env file, run from a temp copy location that has no sibling env file.
    broken = tmp_path / "scripts"
    broken.mkdir()
    broken_bootstrap = broken / "bootstrap.sh"
    broken_bootstrap.write_text(
        _POSIX_INSTALLER.read_text(encoding="utf-8"), encoding="utf-8"
    )
    broken_bootstrap.chmod(0o755)
    # Also copy the bash guard reference target layout? The script sources
    # "$SCRIPT_DIR/../src/nucleus_utils/shell/bash-guard.sh". We need that path.
    guard_src = REPO_ROOT / "src/nucleus_utils/shell/bash-guard.sh"
    guard_dir = tmp_path / "src/nucleus_utils/shell"
    guard_dir.mkdir(parents=True)
    (guard_dir / "bash-guard.sh").write_text(
        guard_src.read_text(encoding="utf-8"), encoding="utf-8"
    )
    (guard_dir / "bootstrap-output.sh").write_text(
        (REPO_ROOT / "src/nucleus_utils/shell/bootstrap-output.sh").read_text(
            encoding="utf-8"
        ),
        encoding="utf-8",
    )

    completed = capture(
        (bash, str(broken_bootstrap)),
        cwd=REPO_ROOT,
        env=_posix_env(home=home, path_value=str(bin_dir)),
    )
    output = completed.stdout + completed.stderr
    assert completed.returncode != 0, output
    assert (
        "bootstrap: error: curl is required but was not found on PATH"
        in completed.stderr
    )
    assert "bootstrap: error: missing bootstrap pin file:" in completed.stderr
    assert "bootstrap: error: bootstrap stopped after 2 problems" in completed.stderr


@pytest.mark.skipif(
    sys.platform == "win32", reason="bootstrap.sh is the POSIX installer"
)
def test_bootstrap_sh_reports_broken_curl(tmp_path: Path) -> None:
    """A curl version/behavior failure is reported as a prerequisite problem."""
    bash = require_tool("bash")
    bin_dir = _fake_bash_dir(tmp_path)
    _fake_curl(bin_dir / "curl", version_ok=False)
    home = tmp_path / "home"
    home.mkdir()

    completed = capture(
        (bash, str(_POSIX_INSTALLER)),
        cwd=REPO_ROOT,
        env=_posix_env(home=home, path_value=_path_with_system(bin_dir)),
    )
    output = completed.stdout + completed.stderr
    assert completed.returncode != 0, output
    assert "bootstrap: error: curl was found at" in completed.stderr
    assert "'curl --version' failed" in completed.stderr
    assert "bootstrap: error: bootstrap stopped after 1 problems" in completed.stderr


@pytest.mark.skipif(
    sys.platform == "win32", reason="bootstrap.sh is the POSIX installer"
)
def test_bootstrap_sh_installs_uv_when_missing_then_runs_handoff(
    tmp_path: Path,
) -> None:
    """No uv on PATH still launches through pinned uv when curl exists."""
    bash = require_tool("bash")
    bin_dir = _fake_bash_dir(tmp_path)
    trace = tmp_path / "trace"
    curl_trace = tmp_path / "curl-trace"
    installer = _fake_uv_installer_script(_PINNED_UV)
    _fake_curl(
        bin_dir / "curl",
        version_ok=True,
        installer_body=f"""
if printf '%s' "$*" | grep -q 'astral.sh/uv/{_PINNED_UV}/install.sh'; then
{installer}
fi
""",
    )
    home = tmp_path / "home"
    home.mkdir()

    completed = capture(
        (bash, str(_POSIX_INSTALLER), "--with-check-deps"),
        cwd=REPO_ROOT,
        env=_posix_env(
            home=home,
            path_value=_path_with_system(bin_dir),
            trace=trace,
            curl_trace=curl_trace,
        ),
    )
    output = completed.stdout + completed.stderr
    assert completed.returncode == 0, f"rc={completed.returncode} output=[{output}]"
    assert f"bootstrap: uv {_PINNED_UV} missing; installing" in completed.stdout
    assert (
        f"bootstrap: uv {_PINNED_UV} installed at {home}/.local/bin/uv"
        in completed.stdout
    )
    trace_lines = trace.read_text(encoding="utf-8").splitlines()
    assert trace_lines[:3] == ["run", "--locked", "--project"]
    assert Path(trace_lines[3]).resolve() == REPO_ROOT.resolve()
    assert trace_lines[4:] == ["nucleus", "bootstrap", "--with-check-deps"]
    curl_lines = curl_trace.read_text(encoding="utf-8").splitlines()
    assert any(
        f"astral.sh/uv/{_PINNED_UV}/install.sh" in line for line in curl_lines
    ), curl_lines


@pytest.mark.skipif(
    sys.platform == "win32", reason="bootstrap.sh is the POSIX installer"
)
def test_bootstrap_sh_reuses_uv_at_pin(tmp_path: Path) -> None:
    """An existing uv at the minimum pin is reused with one ready line."""
    bash = require_tool("bash")
    bin_dir = _fake_bash_dir(tmp_path)
    _fake_curl(bin_dir / "curl")
    trace = tmp_path / "trace"
    _fake_uv(bin_dir / "uv", version=_PINNED_UV, trace=trace)
    home = tmp_path / "home"
    home.mkdir()

    completed = capture(
        (bash, str(_POSIX_INSTALLER), "--with-check-deps"),
        cwd=REPO_ROOT,
        env=_posix_env(
            home=home,
            path_value=_path_with_system(bin_dir),
            trace=trace,
            force_color=True,
        ),
    )
    output = completed.stdout + completed.stderr
    assert completed.returncode == 0, f"rc={completed.returncode} output=[{output}]"
    assert (
        f"\x1b[1mbootstrap\x1b[0m: uv {_PINNED_UV} ready at {bin_dir}/uv"
        in completed.stdout
    )
    assert "newer than required" not in completed.stdout
    assert "missing; installing" not in completed.stdout
    trace_lines = trace.read_text(encoding="utf-8").splitlines()
    assert trace_lines[-3:] == ["nucleus", "bootstrap", "--with-check-deps"]


@pytest.mark.skipif(
    sys.platform == "win32", reason="bootstrap.sh is the POSIX installer"
)
def test_bootstrap_sh_reuses_newer_uv_with_annotation(tmp_path: Path) -> None:
    """A strictly newer uv is reused and annotated on the same ready line."""
    bash = require_tool("bash")
    bin_dir = _fake_bash_dir(tmp_path)
    _fake_curl(bin_dir / "curl")
    trace = tmp_path / "trace"
    _fake_uv(bin_dir / "uv", version="99.0.0", trace=trace)
    home = tmp_path / "home"
    home.mkdir()

    completed = capture(
        (bash, str(_POSIX_INSTALLER), "--with-check-deps"),
        cwd=REPO_ROOT,
        env=_posix_env(home=home, path_value=_path_with_system(bin_dir), trace=trace),
    )
    output = completed.stdout + completed.stderr
    assert completed.returncode == 0, f"rc={completed.returncode} output=[{output}]"
    expected = (
        f"bootstrap: uv 99.0.0 ready at {bin_dir}/uv; newer than required {_PINNED_UV}"
    )
    assert expected in completed.stdout
    assert completed.stdout.count("bootstrap: uv") == 1


@pytest.mark.skipif(
    sys.platform == "win32", reason="bootstrap.sh is the POSIX installer"
)
def test_bootstrap_sh_reinstalls_older_uv(tmp_path: Path) -> None:
    """An older uv is reported, reinstalled at the pin, and reported again."""
    bash = require_tool("bash")
    bin_dir = _fake_bash_dir(tmp_path)
    curl_trace = tmp_path / "curl-trace"
    installer = _fake_uv_installer_script(_PINNED_UV)
    _fake_curl(
        bin_dir / "curl",
        version_ok=True,
        installer_body=f"""
if printf '%s' "$*" | grep -q 'astral.sh/uv/{_PINNED_UV}/install.sh'; then
{installer}
fi
""",
    )
    trace = tmp_path / "trace"
    _fake_uv(bin_dir / "uv", version="0.0.1", trace=trace)
    home = tmp_path / "home"
    home.mkdir()

    completed = capture(
        (bash, str(_POSIX_INSTALLER)),
        cwd=REPO_ROOT,
        env=_posix_env(
            home=home,
            path_value=_path_with_system(bin_dir),
            trace=trace,
            curl_trace=curl_trace,
        ),
    )
    output = completed.stdout + completed.stderr
    assert completed.returncode == 0, f"rc={completed.returncode} output=[{output}]"
    before = f"bootstrap: uv 0.0.1 at {bin_dir}/uv; older than required {_PINNED_UV}, installing"
    after = f"bootstrap: uv {_PINNED_UV} installed at {home}/.local/bin/uv"
    assert before in completed.stdout
    assert after in completed.stdout
    assert completed.stdout.index(before) < completed.stdout.index(after)
    trace_lines = trace.read_text(encoding="utf-8").splitlines()
    assert trace_lines[:2] == ["run", "--locked"]
    assert Path(trace_lines[3]).resolve() == REPO_ROOT.resolve()
    assert "bootstrap" in trace_lines


@pytest.mark.skipif(
    sys.platform == "win32", reason="bootstrap.sh is the POSIX installer"
)
def test_bootstrap_sh_fails_when_installer_fails(tmp_path: Path) -> None:
    """An installer failure exits non-zero with a clear error."""
    bash = require_tool("bash")
    bin_dir = _fake_bash_dir(tmp_path)
    _fake_curl(
        bin_dir / "curl",
        version_ok=True,
        installer_body="printf '%s\\n' 'installer boom' >&2\nexit 42\n",
    )
    home = tmp_path / "home"
    home.mkdir()

    completed = capture(
        (bash, str(_POSIX_INSTALLER)),
        cwd=REPO_ROOT,
        env=_posix_env(home=home, path_value=_path_with_system(bin_dir)),
    )
    output = completed.stdout + completed.stderr
    assert completed.returncode != 0, output
    assert "bootstrap: uv" in completed.stdout
    assert "bootstrap: error:" in completed.stderr
    assert "installer" in completed.stderr.lower()


@pytest.mark.skipif(
    sys.platform == "win32", reason="bootstrap.sh is the POSIX installer"
)
def test_bootstrap_sh_fails_when_post_install_version_too_old(tmp_path: Path) -> None:
    """A post-install uv that is still below the pin is a hard error."""
    bash = require_tool("bash")
    bin_dir = _fake_bash_dir(tmp_path)
    installer = _fake_uv_installer_script(_PINNED_UV, too_old=True)
    _fake_curl(
        bin_dir / "curl",
        version_ok=True,
        installer_body=f"""
if printf '%s' "$*" | grep -q 'astral.sh/uv/{_PINNED_UV}/install.sh'; then
{installer}
fi
""",
    )
    home = tmp_path / "home"
    home.mkdir()

    completed = capture(
        (bash, str(_POSIX_INSTALLER)),
        cwd=REPO_ROOT,
        env=_posix_env(home=home, path_value=_path_with_system(bin_dir)),
    )
    output = completed.stdout + completed.stderr
    assert completed.returncode != 0, output
    assert "bootstrap: error:" in completed.stderr
    assert (
        "0.0.1" in completed.stderr
        or "too old" in completed.stderr.lower()
        or "older" in completed.stderr.lower()
    )


@pytest.mark.skipif(
    sys.platform == "win32", reason="bootstrap.sh is the POSIX installer"
)
def test_bootstrap_sh_forwards_help_and_space_args(tmp_path: Path) -> None:
    """Help and apply arguments with spaces are forwarded unchanged."""
    bash = require_tool("bash")
    bin_dir = _fake_bash_dir(tmp_path)
    _fake_curl(bin_dir / "curl")
    trace = tmp_path / "trace"
    _fake_uv(bin_dir / "uv", version=_PINNED_UV, trace=trace)
    home = tmp_path / "home"
    home.mkdir()

    completed = capture(
        (bash, str(_POSIX_INSTALLER), "apply", "--target-user", "my user", "--flag"),
        cwd=REPO_ROOT,
        env=_posix_env(home=home, path_value=_path_with_system(bin_dir), trace=trace),
    )
    output = completed.stdout + completed.stderr
    assert completed.returncode == 0, f"rc={completed.returncode} output=[{output}]"
    trace_lines = trace.read_text(encoding="utf-8").splitlines()
    assert trace_lines[:3] == ["run", "--locked", "--project"]
    assert Path(trace_lines[3]).resolve() == REPO_ROOT.resolve()
    assert trace_lines[4:] == [
        "nucleus",
        "bootstrap",
        "apply",
        "--target-user",
        "my user",
        "--flag",
    ]


def test_bootstrap_sh_leading_noninteractive_strips_and_marks_the_handoff(
    tmp_path: Path,
) -> None:
    """The leading flag leaves argv and exports the strict marker for the handoff."""
    bash = require_tool("bash")
    bin_dir = _fake_bash_dir(tmp_path)
    _fake_curl(bin_dir / "curl")
    trace = tmp_path / "trace"
    env_trace = tmp_path / "env-trace"
    _fake_uv(
        bin_dir / "uv",
        version=_PINNED_UV,
        trace=trace,
        env_trace=env_trace,
    )
    home = tmp_path / "home"
    home.mkdir()

    completed = capture(
        (
            bash,
            str(_POSIX_INSTALLER),
            "--non-interactive",
            "apply",
            "--target-user",
            "my user",
        ),
        cwd=REPO_ROOT,
        env=_posix_env(home=home, path_value=_path_with_system(bin_dir), trace=trace),
    )
    output = completed.stdout + completed.stderr
    assert completed.returncode == 0, f"rc={completed.returncode} output=[{output}]"
    trace_lines = trace.read_text(encoding="utf-8").splitlines()
    assert trace_lines[4:] == [
        "nucleus",
        "bootstrap",
        "apply",
        "--target-user",
        "my user",
    ]
    assert env_trace.read_text(encoding="utf-8").strip() == "1"


def test_bootstrap_sh_ignores_privilege_command_environment(tmp_path: Path) -> None:
    """No privilege-command variable is resolved or exported by the launcher."""
    text = _POSIX_INSTALLER.read_text(encoding="utf-8")
    assert "NUCLEUS_PRIVILEGE_COMMAND" not in text
    assert "command -v sudo" not in text


@pytest.mark.parametrize(
    "args", (("apply", "--non-interactive"), ("--help", "--non-interactive"))
)
def test_bootstrap_sh_rejects_noninteractive_after_the_leading_position(
    args: tuple[str, ...], tmp_path: Path
) -> None:
    """The launcher flag is accepted only before every bootstrap argument."""
    bash = require_tool("bash")
    bin_dir = _fake_bash_dir(tmp_path)
    _fake_curl(bin_dir / "curl")
    trace = tmp_path / "trace"
    _fake_uv(bin_dir / "uv", version=_PINNED_UV, trace=trace)
    home = tmp_path / "home"
    home.mkdir()
    completed = capture(
        (bash, str(_POSIX_INSTALLER), *args),
        cwd=REPO_ROOT,
        env=_posix_env(home=home, path_value=_path_with_system(bin_dir), trace=trace),
    )
    assert completed.returncode == 2, completed.stderr
    assert "unknown option '--non-interactive'" in completed.stderr
    assert completed.stdout == ""
    assert not trace.exists()


@pytest.mark.skipif(
    sys.platform == "win32", reason="bootstrap.sh is the POSIX installer"
)
@pytest.mark.parametrize(
    ("args", "usage_name"),
    (
        (("--help",), "nucleus_bootstrap/usage.txt"),
        (("-h",), "nucleus_bootstrap/usage.txt"),
        (("--with-check-deps", "--help"), "nucleus_bootstrap/usage.txt"),
        (("deps", "--help"), "nucleus_bootstrap/deps-usage.txt"),
        (("deps", "-h"), "nucleus_bootstrap/deps-usage.txt"),
        (("apply", "--help"), "nucleus_apply/usage.txt"),
        (("--with-check-deps", "apply", "-h"), "nucleus_apply/usage.txt"),
        (("--non-interactive", "--help"), "nucleus_bootstrap/usage.txt"),
        (("--non-interactive", "apply", "--help"), "nucleus_apply/usage.txt"),
    ),
)
def test_bootstrap_sh_help_runs_before_prerequisites(
    args: tuple[str, ...], usage_name: str, tmp_path: Path
) -> None:
    """Help prints the shared usage plus the launcher line without touching curl."""
    bash = require_tool("bash")
    bin_dir = _fake_bash_dir(tmp_path)
    curl_trace = tmp_path / "curl-trace"
    _fake_curl(bin_dir / "curl", version_ok=False)
    _fake_uv(bin_dir / "uv", version="0.0.1")
    home = tmp_path / "home"
    home.mkdir()
    completed = capture(
        (bash, str(_POSIX_INSTALLER), *args),
        cwd=REPO_ROOT,
        env=_posix_env(
            home=home,
            path_value=_path_with_system(bin_dir),
            curl_trace=curl_trace,
        ),
    )
    usage = (REPO_ROOT / "src" / usage_name).read_text(encoding="utf-8")
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout == usage + _LAUNCHER_LINE
    assert completed.stderr == ""
    assert not curl_trace.exists()


@pytest.mark.skipif(
    sys.platform == "win32", reason="bootstrap.sh is the POSIX installer"
)
def test_bootstrap_sh_guards_bash_before_path_changes() -> None:
    """The bash 3.2 guard runs before the script changes PATH."""
    text = _POSIX_INSTALLER.read_text(encoding="utf-8")
    guard = text.index("bash_guard_require 3 2 bootstrap")
    path_change = text.find("export PATH=")
    if path_change < 0:
        path_change = text.index('PATH="$HOME/.local/bin')
    assert guard < path_change


def test_bootstrap_ps1_has_no_ps7_guard_or_handover() -> None:
    """The Windows entry uses no PS7 guard and no Python handover."""
    text = _PS_INSTALLER.read_text(encoding="utf-8")
    assert "#Requires -Version 7.0" not in text
    assert "Assert-NucleusPowerShell" not in text
    assert "python-handover.ps1" not in text
    assert "Find-NucleusPythonInterpreter" not in text
    assert "python3.13" not in text
    assert "python3.12" not in text


def test_bootstrap_ps1_uses_ps5_compatible_syntax() -> None:
    """The Windows entry and its output helper avoid PS7-only operators and classes."""
    installer = _PS_INSTALLER.read_text(encoding="utf-8")
    for path in (
        _PS_INSTALLER,
        REPO_ROOT / "src/nucleus_utils/shell/bootstrap-output.ps1",
    ):
        text = path.read_text(encoding="utf-8")
        for token in ("??", "?."):
            assert token not in text, f"{path}: {token}"
        # No PowerShell class declarations (PS7-only in this codebase's policy).
        assert not any(
            line.lstrip().lower().startswith("class ")
            for line in text.splitlines()
            if not line.lstrip().startswith("#")
        ), path
    # Must enable TLS 1.2 for PS5 downloads.
    assert "Tls12" in installer
    # Uses Get-Command / command discovery compatible with Windows PowerShell.
    assert "Get-Command" in installer


def test_bootstrap_ps1_reads_windows_uv_pin_and_uses_locked_uv_run() -> None:
    """The Windows entry reads the Windows pin and runs through locked uv."""
    text = _PS_INSTALLER.read_text(encoding="utf-8")
    assert "bootstrap.windows.env" in text
    assert "NUCLEUS_UV_VERSION" in text
    assert "uv run --locked --project" in text
    assert "nucleus bootstrap" in text
    assert "@forwardedArgs" in text


def test_bootstrap_ps1_mentions_user_bin_install_location() -> None:
    """The Windows entry installs uv into the user bin location."""
    text = _PS_INSTALLER.read_text(encoding="utf-8")
    assert ".local" in text and "bin" in text
    assert "USERPROFILE" in text


def test_bootstrap_ps1_checks_powershell_and_winget_prereqs() -> None:
    """The Windows entry validates PowerShell 5.1 and WinGet prerequisites."""
    text = _PS_INSTALLER.read_text(encoding="utf-8")
    assert "5.1" in text
    assert "winget" in text.lower()
    # Collect-then-report pattern: problem counter / collection and final summary.
    assert "problems" in text.lower()


def test_bootstrap_ps1_reports_missing_prereqs_before_summary(tmp_path: Path) -> None:
    """Missing Windows prerequisites are collected and reported with a summary."""
    pwsh = require_tool("pwsh")
    broken = tmp_path / "scripts"
    broken.mkdir()
    broken_bootstrap = broken / "bootstrap.ps1"
    broken_bootstrap.write_text(
        _PS_INSTALLER.read_text(encoding="utf-8"), encoding="utf-8"
    )
    helper_dir = tmp_path / "src" / "nucleus_utils" / "shell"
    helper_dir.mkdir(parents=True)
    (helper_dir / "bootstrap-output.ps1").write_text(
        (REPO_ROOT / "src/nucleus_utils/shell/bootstrap-output.ps1").read_text(
            encoding="utf-8"
        ),
        encoding="utf-8",
    )

    env = dict(os.environ)
    env.pop("NO_COLOR", None)
    env.pop("CLICOLOR_FORCE", None)
    env.pop("FORCE_COLOR", None)
    # No winget on PATH and no env file next to the copied script.
    env["PATH"] = str(tmp_path / "empty-bin")
    (tmp_path / "empty-bin").mkdir()
    env["USERPROFILE"] = str(tmp_path / "home")
    (tmp_path / "home").mkdir()

    completed = capture(
        (pwsh, "-NoProfile", "-File", str(broken_bootstrap)),
        cwd=REPO_ROOT,
        env=env,
    )
    output = completed.stdout + completed.stderr
    assert completed.returncode != 0, output
    assert (
        "bootstrap: error: winget is required but was not found on PATH"
        in completed.stderr
    )
    assert "bootstrap: error: missing bootstrap pin file:" in completed.stderr
    assert "bootstrap: error: bootstrap stopped after 2 problems" in completed.stderr


def test_bootstrap_ps1_ready_uv_forwards_args(tmp_path: Path) -> None:
    """A ready uv is reported and the locked handoff forwards args unchanged."""
    pwsh = require_tool("pwsh")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    args_file = tmp_path / "args.txt"
    _write_ps1_stub(bin_dir, "uv", version_line="uv 99.0.0", trace=args_file)
    _write_ps1_stub(bin_dir, "winget", version_line="v1.12.350")

    env = dict(os.environ)
    env.pop("NO_COLOR", None)
    env.pop("CLICOLOR_FORCE", None)
    env.pop("FORCE_COLOR", None)
    env["FORCE_COLOR"] = "1"
    env["PATH"] = str(bin_dir) + os.pathsep + env.get("PATH", "")
    env["PSModulePath"] = ""
    completed = capture(
        (
            pwsh,
            "-NoProfile",
            "-File",
            str(_PS_INSTALLER),
            "--with-check-deps",
            "apply",
            "--no-ai-sync",
            "--message",
            "two words",
        ),
        cwd=REPO_ROOT,
        env=env,
    )
    output = completed.stdout + completed.stderr
    assert completed.returncode == 0, output
    assert "\x1b[1mbootstrap\x1b[0m: uv 99.0.0 ready at " in completed.stdout
    assert "; newer than required " in completed.stdout
    assert args_file.exists(), output
    recorded = args_file.read_text(encoding="utf-8").splitlines()
    assert recorded[:4] == ["run", "--locked", "--project", str(REPO_ROOT)]
    assert recorded[4:] == [
        "nucleus",
        "bootstrap",
        "--with-check-deps",
        "apply",
        "--no-ai-sync",
        "--message",
        "two words",
    ]


@pytest.mark.parametrize(
    ("args", "usage_name"),
    (
        (("--help",), "nucleus_bootstrap/usage.txt"),
        (("-h",), "nucleus_bootstrap/usage.txt"),
        (("--with-check-deps", "--help"), "nucleus_bootstrap/usage.txt"),
        (("deps", "--help"), "nucleus_bootstrap/deps-usage.txt"),
        (("deps", "-h"), "nucleus_bootstrap/deps-usage.txt"),
        (("apply", "--help"), "nucleus_windows/apply-usage.txt"),
        (("apply", "-h"), "nucleus_windows/apply-usage.txt"),
        (("--with-check-deps", "apply", "-h"), "nucleus_windows/apply-usage.txt"),
        (("--non-interactive", "--help"), "nucleus_bootstrap/usage.txt"),
        (("--non-interactive", "apply", "--help"), "nucleus_windows/apply-usage.txt"),
    ),
)
def test_bootstrap_ps1_help_runs_before_prerequisites(
    args: tuple[str, ...], usage_name: str, tmp_path: Path
) -> None:
    """PowerShell help prints usage plus the launcher line before the probes."""
    pwsh = require_tool("pwsh")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    args_file = tmp_path / "args.txt"
    _write_ps1_stub(bin_dir, "winget", version_line="broken")
    _write_ps1_stub(bin_dir, "uv", version_line="broken", trace=args_file)
    env = dict(os.environ)
    env.pop("NO_COLOR", None)
    env.pop("CLICOLOR_FORCE", None)
    env.pop("FORCE_COLOR", None)
    env.pop("NUCLEUS_NONINTERACTIVE", None)
    env["PATH"] = str(bin_dir) + os.pathsep + env.get("PATH", "")
    env["PSModulePath"] = ""
    completed = capture(
        (pwsh, "-NoProfile", "-File", str(_PS_INSTALLER), *args),
        cwd=REPO_ROOT,
        env=env,
    )
    usage = (REPO_ROOT / "src" / usage_name).read_text(encoding="utf-8")
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout == usage + _LAUNCHER_LINE
    assert completed.stderr == ""
    assert not args_file.exists()


def test_bootstrap_ps1_leading_noninteractive_strips_and_marks_the_handoff(
    tmp_path: Path,
) -> None:
    """The leading flag leaves argv and exports the strict marker for the handoff."""
    pwsh = require_tool("pwsh")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    args_file = tmp_path / "args.txt"
    env_file = tmp_path / "env.txt"
    _write_ps1_stub(
        bin_dir,
        "uv",
        version_line="uv 99.0.0",
        trace=args_file,
        env_trace=env_file,
    )
    _write_ps1_stub(bin_dir, "winget", version_line="v1.12.350")
    env = dict(os.environ)
    env.pop("NO_COLOR", None)
    env.pop("CLICOLOR_FORCE", None)
    env.pop("FORCE_COLOR", None)
    env.pop("NUCLEUS_NONINTERACTIVE", None)
    env["PATH"] = str(bin_dir) + os.pathsep + env.get("PATH", "")
    env["PSModulePath"] = ""
    completed = capture(
        (
            pwsh,
            "-NoProfile",
            "-File",
            str(_PS_INSTALLER),
            "--non-interactive",
            "apply",
            "--no-ai-sync",
        ),
        cwd=REPO_ROOT,
        env=env,
    )
    output = completed.stdout + completed.stderr
    assert completed.returncode == 0, output
    recorded = args_file.read_text(encoding="utf-8").splitlines()
    assert recorded[:4] == ["run", "--locked", "--project", str(REPO_ROOT)]
    assert recorded[4:] == ["nucleus", "bootstrap", "apply", "--no-ai-sync"]
    assert env_file.read_text(encoding="utf-8").strip() == "1"


def test_bootstrap_ps1_ignores_privilege_command_environment() -> None:
    """No privilege-command variable is resolved or exported by the launcher."""
    text = _PS_INSTALLER.read_text(encoding="utf-8")
    assert "NUCLEUS_PRIVILEGE_COMMAND" not in text


@pytest.mark.parametrize(
    "args", (("apply", "--non-interactive"), ("--help", "--non-interactive"))
)
def test_bootstrap_ps1_rejects_noninteractive_after_the_leading_position(
    args: tuple[str, ...], tmp_path: Path
) -> None:
    """The launcher flag is accepted only before every bootstrap argument."""
    pwsh = require_tool("pwsh")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    args_file = tmp_path / "args.txt"
    _write_ps1_stub(bin_dir, "uv", version_line="uv 99.0.0", trace=args_file)
    _write_ps1_stub(bin_dir, "winget", version_line="v1.12.350")
    env = dict(os.environ)
    env.pop("NO_COLOR", None)
    env.pop("CLICOLOR_FORCE", None)
    env.pop("FORCE_COLOR", None)
    env.pop("NUCLEUS_NONINTERACTIVE", None)
    env["PATH"] = str(bin_dir) + os.pathsep + env.get("PATH", "")
    env["PSModulePath"] = ""
    completed = capture(
        (pwsh, "-NoProfile", "-File", str(_PS_INSTALLER), *args),
        cwd=REPO_ROOT,
        env=env,
    )
    assert completed.returncode == 2, completed.stderr
    assert "unknown option '--non-interactive'" in completed.stderr
    assert completed.stdout == ""
    assert not args_file.exists()


@pytest.mark.parametrize(
    "args",
    (
        ("apply", "status", "--help"),
        ("apply", "health-check", "-h"),
        ("-Help",),
        ("-WithCheckDeps",),
        ("-ForceAdmin",),
        ("-HELP",),
        ("--HELP",),
        ("APPLY", "--help"),
        ("apply", "--HELP"),
        ("apply", "--help", "extra"),
    ),
)
def test_bootstrap_ps1_does_not_treat_posix_subcommand_help_as_help(
    args: tuple[str, ...], tmp_path: Path
) -> None:
    """PowerShell handles only canonical case-sensitive apply help forms."""
    pwsh = require_tool("pwsh")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    env = dict(os.environ)
    env.pop("NO_COLOR", None)
    env.pop("CLICOLOR_FORCE", None)
    env.pop("FORCE_COLOR", None)
    env["PATH"] = str(bin_dir)
    env["PSModulePath"] = ""
    completed = capture(
        (pwsh, "-NoProfile", "-File", str(_PS_INSTALLER), *args),
        cwd=REPO_ROOT,
        env=env,
    )
    output = completed.stdout + completed.stderr
    assert completed.returncode != 0, output
    assert completed.stdout == ""
    assert (
        "bootstrap: error: winget is required but was not found on PATH"
        in completed.stderr
    )


def test_bootstrap_ps1_rejects_unreadable_uv_version(tmp_path: Path) -> None:
    """A uv binary with an unreadable version is a hard error."""
    pwsh = require_tool("pwsh")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _write_ps1_stub(bin_dir, "uv", version_line="broken")
    _write_ps1_stub(bin_dir, "winget", version_line="v1.12.350")

    env = dict(os.environ)
    env.pop("NO_COLOR", None)
    env.pop("CLICOLOR_FORCE", None)
    env.pop("FORCE_COLOR", None)
    env["PATH"] = str(bin_dir) + os.pathsep + env.get("PATH", "")
    env["PSModulePath"] = ""
    completed = capture(
        (pwsh, "-NoProfile", "-File", str(_PS_INSTALLER)),
        cwd=REPO_ROOT,
        env=env,
    )
    output = completed.stdout + completed.stderr
    assert completed.returncode != 0, output
    assert "bootstrap: error: uv was found at " in output
    assert "but its version could not be read:" in output


def _sh_streaming_installer_body(script: str) -> str:
    """Return fake curl body code that prints ``script`` for ``sh`` to execute."""
    return f"""cat <<'INSTALLER_SH'
{script}
INSTALLER_SH
exit 0
"""


def _ps1_install_chatter_script() -> str:
    """Return a PowerShell installer body with chatter and no side effects."""
    return (
        'Write-Output "installer-chatter-out"\n'
        '[Console]::Error.WriteLine("installer-chatter-err")\n'
        "exit 0\n"
    )


def _write_ps1_installed_uv(home: Path, version: str, trace: Path) -> Path:
    """Write the uv the fake PS1 installer lands where the wrapper looks for it."""
    bin_dir = home / ".local" / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        path = bin_dir / "uv.cmd"
        lines = [
            "@echo off",
            'if "%~1"=="--version" (',
            f"  echo {_cmd_echo(f'uv {version} (installed-fake)')}",
            "  exit /b 0",
            ")",
            f'>>"{trace}" (',
            "  for %%a in (%*) do echo %%~a",
            ")",
            "exit /b 0",
        ]
        path.write_text("\r\n".join(lines) + "\r\n", encoding="ascii")
        return path
    body = f"""#!/bin/sh
if [ "${{1-}}" = "--version" ]; then
  printf '%s\\n' "uv {version} (installed-fake)"
  exit 0
fi
for _arg in "$@"; do printf '%s\\n' "$_arg"; done > "{trace}"
exit 0
"""
    path = _write_executable(bin_dir / "uv.exe", body)
    _write_executable(bin_dir / "uv", body)
    return path


def _ps1_installer_environment(
    *,
    home: Path,
    bin_dir: Path,
    installer_source: Path,
    args_file: Path,
    trace: Path,
) -> dict[str, str]:
    """Return the environment for a PS1 installer capture test."""
    env = dict(os.environ)
    env.pop("NO_COLOR", None)
    env.pop("CLICOLOR_FORCE", None)
    env.pop("FORCE_COLOR", None)
    temp = home.parent / "tmp"
    temp.mkdir(parents=True, exist_ok=True)
    env.update(
        {
            "HOME": str(home),
            "USERPROFILE": str(home),
            "TEMP": str(temp),
            "TMP": str(temp),
            "TMPDIR": str(temp),
            "PSModulePath": "",
            "NUCLEUS_TEST_SCRIPT": str(_PS_INSTALLER),
            "NUCLEUS_TEST_INSTALLER_SOURCE": str(installer_source),
            "NUCLEUS_TEST_ARGS_FILE": str(args_file),
            "NUCLEUS_TEST_BOOTSTRAP_TRACE": str(trace),
        }
    )
    if sys.platform == "win32":
        env["PATH"] = str(bin_dir) + os.pathsep + env.get("PATH", "")
    else:
        env["PATH"] = str(bin_dir) + os.pathsep + "/usr/bin:/bin"
    return env


def _write_ps1_driver(tmp_path: Path, *, powershell_body: str | None = None) -> Path:
    """Write a driver that stubs Invoke-WebRequest and invokes the PS1 wrapper.

    When ``powershell_body`` is set, the driver also defines a ``powershell.exe``
    function that shadows the external command so a test can drive the wrapper's
    installer invocation without a real child process.
    """
    override = ""
    if powershell_body is not None:
        override = f"""function powershell.exe {{
{powershell_body}
}}
"""
    driver = tmp_path / "driver.ps1"
    driver.write_text(
        f"""{override}$source = $env:NUCLEUS_TEST_INSTALLER_SOURCE
function Invoke-WebRequest {{
  param([string]$Uri, [string]$OutFile, [switch]$UseBasicParsing)
  Copy-Item -LiteralPath $source -Destination $OutFile -Force
}}
$bootstrapArgs = @()
if (-not [string]::IsNullOrEmpty($env:NUCLEUS_TEST_ARGS_FILE)) {{
  $bootstrapArgs = @(Get-Content -LiteralPath $env:NUCLEUS_TEST_ARGS_FILE)
}}
& $env:NUCLEUS_TEST_SCRIPT @bootstrapArgs
exit $LASTEXITCODE
""",
        encoding="utf-8",
    )
    return driver


def _prepare_ps1_installer_test(
    tmp_path: Path,
    *,
    installer_body: str,
    args: tuple[str, ...],
    powershell_body: str | None = None,
) -> tuple[dict[str, str], Path, Path, Path]:
    """Set up stubs, args, and environment for one PS1 installer test."""
    pwsh = require_tool("pwsh")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _write_ps1_stub(bin_dir, "winget", version_line="v1.12.350")
    _write_ps1_stub(bin_dir, "uv", version_line="uv 0.0.1 (fake)")
    if sys.platform != "win32":
        _write_executable(
            bin_dir / "powershell.exe",
            f'#!/bin/sh\nexec {shlex.quote(pwsh)} "$@"\n',
        )
    home = tmp_path / "home"
    home.mkdir()
    trace = tmp_path / "trace"
    _write_ps1_installed_uv(home, _PINNED_UV, trace)
    installer_source = tmp_path / "installer-source.ps1"
    installer_source.write_text(installer_body, encoding="utf-8")
    args_file = tmp_path / "args.txt"
    args_file.write_text("\n".join(args) + "\n", encoding="utf-8")
    driver = _write_ps1_driver(tmp_path, powershell_body=powershell_body)
    env = _ps1_installer_environment(
        home=home,
        bin_dir=bin_dir,
        installer_source=installer_source,
        args_file=args_file,
        trace=trace,
    )
    return env, driver, trace, home


@pytest.mark.skipif(
    sys.platform == "win32", reason="bootstrap.sh is the POSIX installer"
)
def test_bootstrap_sh_installer_capture_default_and_verbose(tmp_path: Path) -> None:
    """The POSIX wrapper hides installer chatter by default and streams it with --verbose."""
    bash = require_tool("bash")
    for label, verbose in (("default", False), ("verbose", True)):
        case = tmp_path / label
        case.mkdir()
        bin_dir = _fake_bash_dir(case)
        installer_script = (
            "printf '%s\\n' 'installer-chatter-out'\n"
            "printf '%s\\n' 'installer-chatter-err' >&2\n"
            + _fake_uv_installer_script(_PINNED_UV)
        )
        _fake_curl(
            bin_dir / "curl",
            version_ok=True,
            installer_body=_sh_streaming_installer_body(installer_script),
        )
        home = case / "home"
        home.mkdir()
        trace = case / "trace"
        args = (
            ("--with-check-deps",)
            if not verbose
            else ("--verbose", "--with-check-deps", "apply", "--flag")
        )
        completed = capture(
            (bash, str(_POSIX_INSTALLER), *args),
            cwd=REPO_ROOT,
            env=_posix_env(
                home=home, path_value=_path_with_system(bin_dir), trace=trace
            ),
        )
        output = completed.stdout + completed.stderr
        assert completed.returncode == 0, f"{label}: {output}"
        assert f"bootstrap: uv {_PINNED_UV} installed at" in completed.stdout
        if verbose:
            assert "installer-chatter-out" in output
            assert "installer-chatter-err" in output
            assert "bootstrap: running" not in completed.stderr
        else:
            assert "installer-chatter-out" not in output
            assert "installer-chatter-err" not in output
        lines = trace.read_text(encoding="utf-8").splitlines()
        assert lines[4:] == ["nucleus", "bootstrap", *args]
        assert not list(case.glob("*.log"))


@pytest.mark.skipif(
    sys.platform == "win32", reason="bootstrap.sh is the POSIX installer"
)
def test_bootstrap_sh_verbose_detection_covers_deps_and_stops_at_apply(
    tmp_path: Path,
) -> None:
    """POSIX deps --verbose streams pre-uv installer output while apply tokens do not."""
    bash = require_tool("bash")
    cases = (
        (
            "deps-verbose",
            ("deps", "--with-check-deps", "--verbose"),
            True,
        ),
        ("apply-verbose", ("apply", "--verbose"), False),
    )
    for label, args, verbose in cases:
        case = tmp_path / label
        case.mkdir()
        bin_dir = _fake_bash_dir(case)
        installer_script = (
            "printf '%s\n' 'installer-chatter-out'\n"
            "printf '%s\n' 'installer-chatter-err' >&2\n"
            + _fake_uv_installer_script(_PINNED_UV)
        )
        _fake_curl(
            bin_dir / "curl",
            version_ok=True,
            installer_body=_sh_streaming_installer_body(installer_script),
        )
        home = case / "home"
        home.mkdir()
        trace = case / "trace"
        completed = capture(
            (bash, str(_POSIX_INSTALLER), *args),
            cwd=REPO_ROOT,
            env=_posix_env(
                home=home, path_value=_path_with_system(bin_dir), trace=trace
            ),
        )
        output = completed.stdout + completed.stderr
        assert completed.returncode == 0, f"{label}: {output}"
        assert f"bootstrap: uv {_PINNED_UV} installed at" in completed.stdout
        if verbose:
            assert "installer-chatter-out" in output
            assert "installer-chatter-err" in output
        else:
            assert "installer-chatter-out" not in output
            assert "installer-chatter-err" not in output
        lines = trace.read_text(encoding="utf-8").splitlines()
        assert lines[4:] == ["nucleus", "bootstrap", *args]
        assert not list(case.glob("*.log"))


@pytest.mark.skipif(
    sys.platform == "win32", reason="bootstrap.sh is the POSIX installer"
)
def test_bootstrap_sh_installer_failure_prints_bounded_tail_and_hint(
    tmp_path: Path,
) -> None:
    """An installer failure shows the existing error, a bounded tail, and the hint."""
    bash = require_tool("bash")
    cases = {
        "lines": (
            "i=0\n"
            "while [ $i -lt 30 ]; do\n"
            "  printf 'installer-line-%s\\n' \"$i\"\n"
            "  i=$((i + 1))\n"
            "done\n"
            "exit 7\n"
        ),
        "bytes": (
            'awk \'BEGIN { printf "\\n"; for (i = 0; i < 5000; i++) printf "z" }\'\n'
            "exit 7\n"
        ),
        "multibyte": ("printf '%s' '" + ("€" * 3000) + "'\nexit 7\n"),
    }
    for label, installer_script in cases.items():
        case = tmp_path / label
        case.mkdir()
        bin_dir = _fake_bash_dir(case)
        _fake_curl(
            bin_dir / "curl",
            version_ok=True,
            installer_body=_sh_streaming_installer_body(installer_script),
        )
        home = case / "home"
        home.mkdir()
        completed = capture(
            (bash, str(_POSIX_INSTALLER)),
            cwd=REPO_ROOT,
            env=_posix_env(home=home, path_value=_path_with_system(bin_dir)),
        )
        assert completed.returncode != 0
        err = completed.stderr
        assert (
            f"bootstrap: error: uv installer failed for https://astral.sh/uv/{_PINNED_UV}/install.sh"
            in err
        )
        assert "installer-line-0" not in completed.stdout + err
        err_lines = err.splitlines()
        if label == "lines":
            for index in range(10, 30):
                assert f"bootstrap: installer-line-{index}" in err_lines
            for index in range(10):
                assert f"bootstrap: installer-line-{index}" not in err_lines
        elif label == "multibyte":
            assert "\ufffd" not in err
            tail_lines = [
                line
                for line in err_lines
                if line.startswith("bootstrap: ")
                and not line.startswith("bootstrap: error:")
                and not line.startswith("bootstrap: run again")
            ]
            assert len(tail_lines) == 1, err_lines
            payload = tail_lines[0][len("bootstrap: ") :]
            assert payload == "€" * 1365
            assert len(payload.encode("utf-8")) <= 4096
        else:
            assert "bootstrap: " + ("z" * 4096) in err
            assert "bootstrap: " + ("z" * 4097) not in err
        assert err.rstrip().endswith(
            "bootstrap: run again with --verbose for full output"
        )
        assert not list(case.glob("*.log"))


def test_bootstrap_ps1_installer_capture_default_and_verbose(tmp_path: Path) -> None:
    """The PS1 wrapper hides installer chatter by default and streams it with --verbose."""
    pwsh = require_tool("pwsh")
    for label, verbose in (("default", False), ("verbose", True)):
        case = tmp_path / label
        case.mkdir()
        args = (
            ("--with-check-deps",)
            if not verbose
            else ("--verbose", "--with-check-deps", "apply", "--flag")
        )
        env, driver, trace, _home = _prepare_ps1_installer_test(
            case,
            installer_body=_ps1_install_chatter_script(),
            args=args,
        )
        completed = capture(
            (pwsh, "-NoProfile", "-File", str(driver)), cwd=REPO_ROOT, env=env
        )
        output = completed.stdout + completed.stderr
        assert completed.returncode == 0, f"{label}: {output}"
        assert f"bootstrap: uv {_PINNED_UV} installed at" in completed.stdout
        if verbose:
            assert "installer-chatter-out" in output
            assert "installer-chatter-err" in output
        else:
            assert "installer-chatter-out" not in output
            assert "installer-chatter-err" not in output
        lines = trace.read_text(encoding="utf-8").splitlines()
        assert lines[:4] == ["run", "--locked", "--project", str(REPO_ROOT)]
        assert lines[4:] == ["nucleus", "bootstrap", *args]
        assert not list(case.rglob("*.log"))


def test_bootstrap_ps1_verbose_detection_covers_deps_and_stops_at_apply(
    tmp_path: Path,
) -> None:
    """PS1 deps --verbose streams pre-uv installer output while apply tokens do not."""
    pwsh = require_tool("pwsh")
    cases = (
        (
            "deps-verbose",
            ("deps", "--with-check-deps", "--verbose"),
            True,
        ),
        ("apply-verbose", ("apply", "--verbose"), False),
    )
    for label, args, verbose in cases:
        case = tmp_path / label
        case.mkdir()
        env, driver, trace, _home = _prepare_ps1_installer_test(
            case,
            installer_body=_ps1_install_chatter_script(),
            args=args,
        )
        completed = capture(
            (pwsh, "-NoProfile", "-File", str(driver)), cwd=REPO_ROOT, env=env
        )
        output = completed.stdout + completed.stderr
        assert completed.returncode == 0, f"{label}: {output}"
        assert f"bootstrap: uv {_PINNED_UV} installed at" in completed.stdout
        if verbose:
            assert "installer-chatter-out" in output
            assert "installer-chatter-err" in output
        else:
            assert "installer-chatter-out" not in output
            assert "installer-chatter-err" not in output
        lines = trace.read_text(encoding="utf-8").splitlines()
        assert lines[:4] == ["run", "--locked", "--project", str(REPO_ROOT)]
        assert lines[4:] == ["nucleus", "bootstrap", *args]
        assert not list(case.rglob("*.log"))


def test_bootstrap_ps1_failure_tail_and_hint(tmp_path: Path) -> None:
    """A PS1 installer failure shows the existing error, bounded tail, and hint."""
    pwsh = require_tool("pwsh")
    bodies = {
        "lines": (
            "for ($i = 0; $i -lt 30; $i++) {\n"
            '  Write-Output "installer-line-$i"\n'
            "}\n"
            "exit 7\n"
        ),
        "bytes": "Write-Output (-join ('z' * 5000))\nexit 7\n",
    }
    for label, body in bodies.items():
        case = tmp_path / label
        case.mkdir()
        env, driver, _trace, _home = _prepare_ps1_installer_test(
            case, installer_body=body, args=("--with-check-deps",)
        )
        completed = capture(
            (pwsh, "-NoProfile", "-File", str(driver)), cwd=REPO_ROOT, env=env
        )
        output = completed.stdout + completed.stderr
        assert completed.returncode != 0, output
        err = completed.stderr
        assert (
            f"bootstrap: error: uv installer failed for https://astral.sh/uv/{_PINNED_UV}/install.ps1"
            in err
        )
        assert "installer-line-0" not in completed.stdout + err
        err_lines = err.splitlines()
        if label == "lines":
            for index in range(10, 30):
                assert f"bootstrap: installer-line-{index}" in err_lines
            for index in range(10):
                assert f"bootstrap: installer-line-{index}" not in err_lines
        else:
            assert "bootstrap: " + ("z" * 4096) in err
            assert "bootstrap: " + ("z" * 4097) not in err
        assert err.rstrip().endswith(
            "bootstrap: run again with --verbose for full output"
        )
        assert not list(case.rglob("*.log"))


def test_bootstrap_ps1_multibyte_failure_tail_decodes_cleanly(
    tmp_path: Path,
) -> None:
    """A long multibyte PS1 tail trims on a UTF-8 boundary before decoding."""
    pwsh = require_tool("pwsh")
    case = tmp_path / "multibyte"
    case.mkdir()
    powershell_body = (
        "Write-Output ([string]::new([char]0x20AC, 3000))\n$global:LASTEXITCODE = 7\n"
    )
    env, driver, _trace, _home = _prepare_ps1_installer_test(
        case,
        installer_body="exit 0\n",
        args=("--with-check-deps",),
        powershell_body=powershell_body,
    )
    completed = capture(
        (pwsh, "-NoProfile", "-File", str(driver)), cwd=REPO_ROOT, env=env
    )
    output = completed.stdout + completed.stderr
    assert completed.returncode != 0, output
    err = completed.stderr
    assert (
        f"bootstrap: error: uv installer failed for https://astral.sh/uv/{_PINNED_UV}/install.ps1"
        in err
    )
    assert "\ufffd" not in err
    tail_lines = [
        line
        for line in err.splitlines()
        if line.startswith("bootstrap: ")
        and not line.startswith("bootstrap: error:")
        and not line.startswith("bootstrap: run again")
    ]
    assert len(tail_lines) == 1, err.splitlines()
    payload = tail_lines[0][len("bootstrap: ") :]
    assert payload == "€" * 1365
    assert len(payload.encode("utf-8")) <= 4096
    assert err.rstrip().endswith("bootstrap: run again with --verbose for full output")
    assert not list(case.rglob("*.log"))


def test_bootstrap_ps1_catch_path_omits_empty_tail_and_hint(tmp_path: Path) -> None:
    """A non-verbose installer exception prints the concrete error and no empty tail."""
    pwsh = require_tool("pwsh")
    case = tmp_path / "catch"
    case.mkdir()
    env, driver, trace, _home = _prepare_ps1_installer_test(
        case,
        installer_body="exit 0\n",
        args=("--with-check-deps",),
        powershell_body='throw "powershell-boom"',
    )
    completed = capture(
        (pwsh, "-NoProfile", "-File", str(driver)), cwd=REPO_ROOT, env=env
    )
    output = completed.stdout + completed.stderr
    assert completed.returncode != 0, output
    err = completed.stderr
    assert (
        f"bootstrap: error: uv installer failed for https://astral.sh/uv/{_PINNED_UV}/install.ps1"
        in err
    )
    assert "powershell-boom" in err
    assert "bootstrap: run again with --verbose for full output" not in err
    assert "bootstrap: " not in err.splitlines()
    assert not trace.exists()
    assert not list(case.rglob("*.log"))


def test_cmd_echo_escapes_literals_and_keeps_bang_literal() -> None:
    """The cmd.exe echo stub escapes block metacharacters and leaves ``!`` literal."""
    assert "delayed expansion" in (_cmd_echo.__doc__ or "")
    assert _cmd_echo("a&b|c<d>e(f)%g^h!i") == "a^&b^|c^<d^>e^(f^)%%g^^h!i"
