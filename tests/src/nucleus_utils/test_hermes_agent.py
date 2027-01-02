"""The Hermes gateway runs upstream's one host gateway with a local config file.

Upstream multiplexes every profile from one host gateway and refuses a gateway
started from a named profile, and the launchd gateway cannot read the config
through an iCloud Drive path, so the service argv drops the profile flag and
activation deploys real local files that the repo overlay mirrors.
"""

import os
import re
import subprocess
from pathlib import Path

from tests.scripts_support import REPO_ROOT

"""Public API of this test module (empty)."""
__all__ = ()

"""The Nix module that declares the Hermes service and profiles."""
_MODULE = REPO_ROOT / "src/nucleus_utils/hermes-agent.nix"

"""The markers the deployment block carries so a test can extract it."""
_SHELL_START = "# hermes-config-shell-begin"

"""The end marker of the deployment block."""
_SHELL_END = "# hermes-config-shell-end"

"""The deployed CLI config path relative to the Hermes home."""
_CLI_CONFIG = "config.yaml"

"""The deployed gateway config path relative to the Hermes home."""
_GATEWAY_CONFIG = "profiles/gateway/config.yaml"


def _module_text() -> str:
    """Return the Hermes Nix module text."""
    return _MODULE.read_text(encoding="utf-8")


def _services_block(text: str) -> str:
    """Return the body of the ``services.hermes-agent = { ... };`` block."""
    marker = "services.hermes-agent = {"
    start = text.find(marker)
    assert start != -1, f"missing {marker}"
    end = text.find("\n  };", start)
    assert end != -1, "services.hermes-agent block has no closing };"
    return text[start + len(marker) : end]


def _extra_args(block: str) -> list[str]:
    """Return the strings of the ``extraArgs`` list inside ``block``."""
    match = re.search(r"extraArgs\s*=\s*\[(.*?)\];", block, re.DOTALL)
    assert match is not None, "services.hermes-agent declares no extraArgs"
    return [str(found.group(1)) for found in re.finditer(r'"([^"]*)"', match.group(1))]


def _config_shell(text: str) -> str:
    """Return the deployment shell block the module passes to ``sh -s``."""
    start = text.find(_SHELL_START)
    assert start != -1, f"missing {_SHELL_START}"
    end = text.find(_SHELL_END, start)
    assert end != -1, f"missing {_SHELL_END}"
    return text[start : end + len(_SHELL_END)]


def _activation_block(text: str, name: str) -> str:
    """Return the body of the ``home.activation.<name>`` entry."""
    marker = f"home.activation.{name} ="
    start = text.find(marker)
    assert start != -1, f"missing {marker}"
    rest = text[start:]
    end = rest.find("\n  home.activation.", 1)
    return rest if end == -1 else rest[:end]


def _seed(shell: str, home: Path, overlays: tuple[Path, Path]) -> None:
    """Run the deployment block against ``home`` and the two overlays."""
    completed = subprocess.run(
        [
            "sh",
            "-s",
            "--",
            str(home / _CLI_CONFIG),
            str(home / _GATEWAY_CONFIG),
            str(overlays[0]),
            str(overlays[1]),
        ],
        input=shell,
        text=True,
        capture_output=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr


def test_the_gateway_service_runs_the_host_gateway_without_a_profile() -> None:
    """Upstream owns every profile from one host gateway, so no profile flag is passed."""
    block = _services_block(_module_text())

    assert _extra_args(block) == ["run", "--replace"]
    assert "--profile" not in _extra_args(block), (
        "upstream refuses a gateway started from a named profile"
    )


def test_activation_deploys_local_files_instead_of_checkout_symlinks() -> None:
    """The deployed config is a real local file, never a link into the checkout."""
    text = _module_text()
    seed = _activation_block(text, "seedHermesUserConfig")

    assert "symlinks seed-writable" not in seed, (
        "a writable symlink into the checkout is an iCloud Drive read for the gateway"
    )
    assert "hermesConfigShell" in seed, "activation does not run the deployment block"
    assert _SHELL_START in text and _SHELL_END in text


def test_the_deployment_writes_local_files_and_mirrors_the_overlay(
    tmp_path: Path,
) -> None:
    """Both configs become real files, and a newer deployed file is copied back."""
    home = tmp_path / "home"
    (home / "profiles" / "gateway").mkdir(parents=True)
    overlays = (tmp_path / "cli-config.yml", tmp_path / "gateway-config.yml")
    overlays[0].write_text("model:\n  provider: auto\n", encoding="utf-8")
    overlays[1].write_text("terminal:\n  backend: docker\n", encoding="utf-8")
    cli = home / _CLI_CONFIG
    gateway = home / _GATEWAY_CONFIG
    cli.write_text("model:\n  provider: edited\n", encoding="utf-8")
    gateway.write_text("terminal:\n  backend: edited\n", encoding="utf-8")
    newer = overlays[0].stat().st_mtime + 60
    for path in (cli, gateway):
        os.utime(path, (newer, newer))

    _seed(_config_shell(_module_text()), home, overlays)

    for deployed in (cli, gateway):
        assert deployed.is_file() and not deployed.is_symlink()
        if os.name != "nt":
            assert deployed.stat().st_mode & 0o777 == 0o600
    assert overlays[0].read_text(encoding="utf-8") == "model:\n  provider: edited\n"
    assert overlays[1].read_text(encoding="utf-8") == "terminal:\n  backend: edited\n"
    assert cli.read_text(encoding="utf-8") == overlays[0].read_text(encoding="utf-8")
    assert gateway.read_text(encoding="utf-8") == overlays[1].read_text(
        encoding="utf-8"
    )


def test_an_overlay_edited_in_the_repo_wins_over_an_older_copy(tmp_path: Path) -> None:
    """A repo edit newer than the deployed copy is deployed, never overwritten."""
    home = tmp_path / "home"
    (home / "profiles" / "gateway").mkdir(parents=True)
    overlays = (tmp_path / "cli-config.yml", tmp_path / "gateway-config.yml")
    overlays[0].write_text("model:\n  provider: repo\n", encoding="utf-8")
    overlays[1].write_text("terminal:\n  backend: docker\n", encoding="utf-8")
    cli = home / _CLI_CONFIG
    cli.write_text("model:\n  provider: stale\n", encoding="utf-8")
    older = overlays[0].stat().st_mtime - 60
    os.utime(cli, (older, older))

    _seed(_config_shell(_module_text()), home, overlays)

    assert overlays[0].read_text(encoding="utf-8") == "model:\n  provider: repo\n"
    assert cli.read_text(encoding="utf-8") == "model:\n  provider: repo\n"


def test_a_deployed_symlink_becomes_a_real_file(tmp_path: Path) -> None:
    """A link at the deployed path is replaced, because install would write through it."""
    home = tmp_path / "home"
    (home / "profiles" / "gateway").mkdir(parents=True)
    overlays = (tmp_path / "cli-config.yml", tmp_path / "gateway-config.yml")
    overlays[0].write_text("model:\n  provider: auto\n", encoding="utf-8")
    overlays[1].write_text("terminal:\n  backend: docker\n", encoding="utf-8")
    cli = home / _CLI_CONFIG
    cli.symlink_to(overlays[0])

    _seed(_config_shell(_module_text()), home, overlays)

    assert cli.is_file() and not cli.is_symlink()
    assert cli.read_text(encoding="utf-8") == "model:\n  provider: auto\n"
