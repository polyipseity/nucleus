"""Tests for ``android_config``: which steps run and what they tell the guest.

Every guest interaction goes through ``android.shell``, ``android.getprop`` or the
module's own ``_execute``, so each test patches those three seams and proves the
argv it builds and the messages it writes. No test runs adb, fastboot, curl, or
unzip.
"""

import shlex
from collections.abc import Callable, Generator, Sequence
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

import pytest

from nucleus.core.process import Completed
from nucleus_vm import android, android_config, console, context
from nucleus_vm.options import Options

"""Public API of this test module."""
__all__ = ()


class Seams:
    """Every effect ``android_config`` can have, recorded instead of performed."""

    def __init__(self) -> None:
        """Hold empty recordings."""
        self.commands: list[tuple[str, ...]] = []
        self.shells: list[tuple[str, str]] = []
        self.states: list[str] = ["recovery"]
        self.properties: dict[str, str] = {}
        self.responder: Callable[[str], tuple[int, str] | None] | None = None
        self.shells_answer: dict[str, tuple[int, str]] = {
            "id -u": (0, "0\n"),
            "echo 1": (0, "1\n"),
            "ip link show": (0, ""),
        }

    def execute(
        self, argv: Sequence[str], *, timeout: float | None = None
    ) -> Completed:
        """Record a host command and answer the fixture's state."""
        command = tuple(argv)
        self.commands.append(command)
        if command[:2] == ("adb", "devices"):
            state = self.states[0]
            return _completed(command, f"localhost:22040\t{state}\n")
        if command[0] == "adb" and command[1] == "connect":
            return _completed(command)
        if command[:2] == ("adb", "disconnect"):
            return _completed(command)
        return _completed(command)

    def shell(self, vm: object, command: str) -> tuple[int, str]:
        """Record a guest shell command and answer the fixture's guest.

        A ``resetprop`` write is folded into the property table, so a later read
        sees what the guest took, as the real guest would.
        """
        self.shells.append((str(vm), command))
        for name in self.properties:
            marker = f"resetprop {name} "
            if marker in command:
                written = command.split(marker, 1)[1].split()[0]
                self.properties[name] = written.rstrip("'\"")
        for name in self.properties:
            marker = f"getprop {name}"
            if marker in command:
                return (0, f"{self.properties[name]}\n")
        if self.responder is not None:
            answer = self.responder(command)
            if answer is not None:
                return (answer[0], answer[1])
        matches = [name for name in self.shells_answer if name in command]
        if matches:
            answer = self.shells_answer[max(matches, key=len)]
            return (answer[0], answer[1])
        return (0, "")

    def guest(self, fragment: str) -> list[str]:
        """Return every recorded guest command holding ``fragment``."""
        return [command for _, command in self.shells if fragment in command]

    def su_commands(self) -> list[str]:
        """Return every recorded ``su -c`` command with its quoting resolved."""
        commands: list[str] = []
        for command in self.guest("su -c "):
            fields = shlex.split(command)
            if len(fields) == 3:
                commands.append(fields[2])
        return commands

    def getprop(self, vm: object, name: str) -> str:
        """Answer one guest property from the fixture's table."""
        return self.properties.get(name, "")


def _completed(argv: Sequence[str], stdout: str = "") -> Completed:
    """Return a successful child result for ``argv``."""
    return Completed(tuple(argv), returncode=0, stdout=stdout, stderr="")


@pytest.fixture
def seams(monkeypatch: pytest.MonkeyPatch) -> Seams:
    """Patch every seam ``android_config`` reaches, with no sleep on the wall clock."""
    recorded = Seams()
    monkeypatch.setattr(android_config, "_execute", recorded.execute)
    monkeypatch.setattr(android, "shell", recorded.shell)
    monkeypatch.setattr(android, "getprop", recorded.getprop)
    for wait in (
        android.wait_authorized,
        android.wait_recovery,
        android.wait_boot_completed,
        android.wait_fastboot,
    ):
        monkeypatch.setattr(android, wait.__name__, lambda *a, **k: None)
    return recorded


def _guest(resolved: context.Context, index: int = 0) -> android.Android:
    """Return the guest ``index`` names, with no wall clock in its waits."""
    return android.as_android(resolved.vms[index], poll=lambda _seconds: None)


@contextmanager
def _vm(tmp_path: Path) -> Generator[context.Context]:
    """Yield a checkout whose manifest holds one Android guest and one other."""
    repo = tmp_path / "repo"
    (repo / "src" / "nucleus_vm" / "manifests").mkdir(parents=True)
    (repo / "src" / "flake.nix").write_text("", encoding="utf-8")
    (repo / "src" / "nucleus_vm" / "guests").mkdir(parents=True)
    (repo / "src" / "nucleus_vm" / "manifests" / "VMs.json").write_text(
        '{"VMs": ['
        '{"id": "Android", "type": "Android", "enabled": true, "hostname": "Android",'
        ' "shareDevDir": false, "portForwards": ['
        '{"guestPort": 5555, "hostPort": 22040},'
        '{"guestPort": 5554, "hostPort": 22041}],'
        ' "Android": {"gappsUrl": "https://example.invalid/gapps.zip",'
        ' "magiskUrl": "https://example.invalid/Magisk.apk", "gsiUrl": null}},'
        '{"id": "NixOS", "type": "NixOS", "enabled": true, "hostname": "NixOS",'
        ' "shareDevDir": true, "portForwards": ['
        '{"guestPort": 22, "hostPort": 22020}]}'
        "]}",
        encoding="utf-8",
    )
    (tmp_path / "home" / ".android").mkdir(parents=True)
    (tmp_path / "home" / ".android" / "adbkey.pub").write_text(
        "key\n", encoding="utf-8"
    )
    yield context.build(
        Options(repo_root=str(repo), vm_dir_override=str(tmp_path / "virtual machines"))
    )


def test_no_flag_prints_the_manual(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The manual is printed before any tool is required, so a bare host works."""
    monkeypatch.setattr(android_config.tools, "require", _refuse_tool)
    with _vm(tmp_path) as resolved:
        options = Options(
            repo_root=str(resolved.repo_root),
            vm_dir_override=str(resolved.vm_dir),
            arguments=("Android",),
        )
        assert android_config.run(options) == 0
    assert capsys.readouterr().out == android_config.MANUAL


def test_help_prints_the_usage() -> None:
    """``--help`` writes the usage text and ends the run."""
    assert android_config.USAGE.endswith("Show usage.\n")
    assert android_config._steps(["--help"]) is None
    assert android_config._steps(["-h"]) is None


def test_adb_debug_names_the_flag_it_meant() -> None:
    """``--adb-debug`` reports the near miss instead of a bare refusal."""
    with pytest.raises(
        console.VmError, match=r"--adb-debug \(did you mean --adb-keys\?\)"
    ):
        android_config._steps(["--adb-debug"])


def test_an_unknown_flag_is_refused() -> None:
    """An unsupported flag is named, not ignored."""
    with pytest.raises(console.VmError, match="unsupported flag: --bogus"):
        android_config._steps(["--bogus"])


def test_the_steps_run_in_declared_order() -> None:
    """Flags are reordered into the order ``STEPS`` declares."""
    assert android_config._steps(
        ["--fake-wifi", "--root", "--magisk", "--adb-keys", "--gapps"]
    ) == ["gapps", "adb-keys", "magisk", "root", "fake-wifi"]


def test_each_flag_is_one_step() -> None:
    """A repeated flag stays one step."""
    assert android_config._steps(["--magisk", "--magisk"]) == ["magisk"]


def test_a_missing_vm_name_is_an_error() -> None:
    """No VM name is refused before anything runs."""
    with pytest.raises(console.VmError, match="android-config requires a VM name"):
        android_config.run(Options(arguments=()))


def test_a_non_android_guest_is_an_error(tmp_path: Path, seams: Seams) -> None:
    """A name that is not an Android guest reports the action and its real type."""
    with _vm(tmp_path) as resolved:
        options = Options(
            repo_root=str(resolved.repo_root),
            vm_dir_override=str(resolved.vm_dir),
            arguments=("NixOS",),
        )
        with pytest.raises(console.VmError, match="is type NixOS"):
            android_config.run(options)


def test_the_required_tools_are_all_asked_for(
    tmp_path: Path, seams: Seams, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every flag needs adb, curl, fastboot, and unzip, in declared order."""
    asked: list[str] = []
    ran: list[str] = []
    monkeypatch.setattr(android_config.tools, "require", asked.append)
    for name in ("_gapps", "_adb_keys", "_magisk", "_root", "_fake_wifi"):
        monkeypatch.setattr(
            android_config, name, lambda *args, step=name: ran.append(step)
        )
    with _vm(tmp_path) as resolved:
        options = Options(
            repo_root=str(resolved.repo_root),
            vm_dir_override=str(resolved.vm_dir),
            arguments=("Android", "--gapps"),
        )
        assert android_config.run(options) == 0
    assert asked == ["adb", "curl", "fastboot", "unzip"]
    assert ran == ["_gapps"]


def test_gapps_refuses_a_booted_guest(tmp_path: Path, seams: Seams) -> None:
    """GApps needs recovery, so a booted guest is refused by name."""
    seams.states[0] = "device"
    with (
        _vm(tmp_path) as resolved,
        pytest.raises(console.VmError, match="requires LineageOS Recovery"),
    ):
        android_config._gapps(resolved, _guest(resolved))


def test_gapps_sideloads_the_cached_zip(tmp_path: Path, seams: Seams) -> None:
    """Sideload pushes the archive the manifest's URL names."""
    seams.states[0] = "sideload"
    with _vm(tmp_path) as resolved:
        archive = resolved.src_dir / "Android" / android_config._GAPPS_ZIP
        archive.parent.mkdir(parents=True)
        archive.write_text("zip\n", encoding="utf-8")
        android_config._gapps(resolved, _guest(resolved))
    assert (
        "adb",
        "-s",
        "localhost:22040",
        "sideload",
        str(archive),
    ) in seams.commands


def test_a_missing_gapps_url_is_an_error(tmp_path: Path, seams: Seams) -> None:
    """An unset ``gappsUrl`` is named, not silently skipped."""
    with _vm(tmp_path) as resolved:
        vm = replace(
            resolved.vms[0], document={**resolved.vms[0].document, "Android": {}}
        )
        guest = android.as_android(vm, poll=lambda _seconds: None)
        with pytest.raises(console.VmError, match="Android.gappsUrl is not set"):
            android_config._gapps(resolved, guest)


def _home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    """Pin the home the key install reads on the host's own variable.

    WHY both names: ``Path.home`` reads HOME on POSIX and USERPROFILE on Windows,
    so an unpinned run reads the runner's real profile and reports its own key.
    """
    for variable in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(variable, str(tmp_path / name))


def test_adb_keys_needs_the_host_key(
    tmp_path: Path, seams: Seams, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A host without ``adbkey.pub`` is told how to generate one."""
    _home(tmp_path, monkeypatch, "empty home")
    with _vm(tmp_path) as resolved:
        seams.states[0] = "recovery"
        with pytest.raises(console.VmError, match="host ADB public key not found"):
            android_config._adb_keys(_guest(resolved))


def test_adb_keys_pushes_the_pubkey_in_recovery(
    tmp_path: Path, seams: Seams, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Recovery installs the key directly, with its mode and SELinux label."""
    _home(tmp_path, monkeypatch, "home")
    with _vm(tmp_path) as resolved:
        seams.states[0] = "recovery"
        android_config._adb_keys(_guest(resolved))
    pushes = [command for command in seams.commands if "push" in command]
    assert pushes[0][-1] == "/data/misc/adb/adb_keys"
    assert any(
        command[-1].startswith("chmod 640 /data/misc/adb/adb_keys")
        for command in seams.commands
    )


def test_adb_keys_refuses_an_unauthorized_guest(
    tmp_path: Path, seams: Seams, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An unauthorized guest names both ways to authorize it."""
    # WHY: the key install reads the host public key before the guest state, so an
    # unpinned home reports the missing key instead of the guest's refusal.
    _home(tmp_path, monkeypatch, "home")
    with _vm(tmp_path) as resolved:
        seams.states[0] = "unauthorized"
        with pytest.raises(console.VmError, match="ADB unauthorized"):
            android_config._adb_keys(_guest(resolved))


def test_a_booted_adb_keys_install_needs_magisk_su(
    tmp_path: Path, seams: Seams, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A booted user build without Magisk su is refused before any push."""
    _home(tmp_path, monkeypatch, "home")
    monkeypatch.setattr(android_config, "_su_probe", lambda guest: False)
    with _vm(tmp_path) as resolved:
        seams.states[0] = "device"
        with pytest.raises(console.VmError, match="requires Magisk su"):
            android_config._adb_keys(_guest(resolved))


def test_root_refuses_a_guest_without_magisk_su(
    tmp_path: Path, seams: Seams, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Rooted debugging needs Magisk su, which ``--magisk`` installs."""
    monkeypatch.setattr(android_config, "_su_probe", lambda guest: False)
    with _vm(tmp_path) as resolved:
        seams.states[0] = "device"
        with pytest.raises(console.VmError, match="requires Magisk su"):
            android_config._root(_guest(resolved))


def test_root_repairs_and_persists_the_properties(tmp_path: Path, seams: Seams) -> None:
    """The root pass rewrites both properties and their boot script, then verifies."""
    seams.properties = {"ro.debuggable": "1", "persist.sys.root_access": "0"}
    with _vm(tmp_path) as resolved:
        seams.states[0] = "device"
        android_config._root(_guest(resolved))
    assert seams.guest("resetprop ro.debuggable 0")
    assert seams.guest("resetprop persist.sys.root_access 3")
    assert seams.guest(android_config._ROOT_PROPS_SERVICE)
    assert seams.properties == {
        "ro.debuggable": "0",
        "persist.sys.root_access": "3",
    }


def test_a_wrong_root_access_is_reported(
    tmp_path: Path, seams: Seams, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A property the guest did not take is named with both values."""
    monkeypatch.setattr(android_config, "_su_getprop", lambda guest, name: "0")
    with (
        _vm(tmp_path) as resolved,
        pytest.raises(console.VmError, match="persist.sys.root_access is 0"),
    ):
        android_config._verify_root_props(_guest(resolved))


def test_a_debuggable_user_build_is_reported(
    tmp_path: Path, seams: Seams, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A user build that reports ``ro.debuggable=1`` after the pass is a failure."""
    properties = {"persist.sys.root_access": "3", "ro.debuggable": "1"}
    monkeypatch.setattr(
        android_config, "_su_getprop", lambda guest, name: properties[name]
    )
    with (
        _vm(tmp_path) as resolved,
        pytest.raises(console.VmError, match="ro.debuggable is 1"),
    ):
        android_config._verify_root_props(_guest(resolved))


def test_magisk_refuses_a_gsi_guest(
    tmp_path: Path, seams: Seams, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Magisk patches a Lineage boot image, so a GSI build is refused."""
    monkeypatch.setattr(android, "getprop", lambda vm, name: "lineage_gsI_arm64")
    with _vm(tmp_path) as resolved:
        seams.states[0] = "device"
        with pytest.raises(console.VmError, match="boot Lineage, not GSI"):
            android_config._magisk(resolved, _guest(resolved))


def test_magisk_stages_the_patch_kit(tmp_path: Path, seams: Seams) -> None:
    """The APK's patch kit pins the staged kit member names."""
    members = android_config._PATCH_MEMBERS
    assert members[0] == "assets/boot_patch.sh"
    assert "libinit-ld.so" in members


def test_fake_wifi_setup_command_keeps_every_guest_branch() -> None:
    """The fixed setup command preserves the join, module, interface, and link steps."""
    setup = android_config._FAKE_WIFI_SETUP
    for snippet in (
        "svc wifi enable 2>/dev/null || true",
        "cmd wifi set-wifi-enabled enabled 2>/dev/null || true",
        "sleep 1",
        "cmd wifi connect-network VirtWifi open 2>/dev/null",
        "cmd -w wifi connect-network VirtWifi open 2>/dev/null || true",
        "sleep 2",
        "if ip link show wlan0",
        "ip link set wlan0 up 2>/dev/null || true",
        "for dir in /vendor/lib/modules /odm/lib/modules /vendor_dlkm/lib/modules; do",
        'modprobe -d "$dir" virt_wifi 2>/dev/null',
        "modprobe virt_wifi 2>/dev/null || true",
        "[ ! -e /sys/module/virt_wifi ]",
        "virt_wifi: module not loaded (checked /vendor/lib/modules, /odm/lib/modules, /vendor_dlkm/lib/modules)",
        "for iface in eth0 eth1; do",
        "ip -o link show 2>/dev/null | awk -F': ' '/: eth/",
        "awk -F': ' '/: eth/{sub(/[:@].*/, \"\", $2); print $2; exit}'",
        'if [ -z "$eth" ]; then',
        "virt_wifi: no ethernet interface found",
        'ip link set "$eth" down',
        'ip link set "$eth" name wifi_eth',
        "ip link set wifi_eth up",
        "ip link add link wifi_eth name wlan0 type virt_wifi",
        "ip link set wlan0 up || exit 1",
    ):
        assert snippet in setup
    assert setup.count('sub(/[:@].*/, "", $2)') == 1
    assert setup.count("  exit 1\n") == 2
    assert setup.index("ip link set wlan0 up || exit 1") < setup.rindex(
        "cmd wifi connect-network VirtWifi open"
    )
    assert android_config._FAKE_WIFI_BOOT_SCRIPT == ("#!/system/bin/sh\n" + setup)


def test_fake_wifi_runs_fixed_setup_async_and_persists_boot_script(
    tmp_path: Path, seams: Seams, capsys: pytest.CaptureFixture[str]
) -> None:
    """Live setup backgrounds after one second and writes the same setup as a boot script."""
    seams.states[0] = "device"
    applied = False

    def responder(command: str) -> tuple[int, str] | None:
        """Answer the wlan0 probe after the background setup was kicked off."""
        nonlocal applied
        if "virt_wifi: module not loaded" in command and "mkdir -p" not in command:
            applied = True
            return (0, "")
        if "ip link show wlan0" in command and "\n" not in command:
            return (0, "2: wlan0: <BROADCAST>" if applied else "")
        return None

    seams.responder = responder
    with _vm(tmp_path) as resolved:
        android_config._fake_wifi(_guest(resolved))
    commands = seams.su_commands()
    kickoff = next(command for command in commands if command.startswith("(\n"))
    assert kickoff.startswith("(\n  sleep 1\n")
    assert kickoff.endswith(") >/dev/null 2>&1 &")
    assert android_config._FAKE_WIFI_SETUP in kickoff
    assert any(command[:2] == ("adb", "reconnect") for command in seams.commands)
    persist = next(
        command for command in commands if "mkdir -p /data/adb/service.d" in command
    )
    assert "printf '%s' " in persist
    assert shlex.quote(android_config._FAKE_WIFI_BOOT_SCRIPT) in persist
    assert f"> {android_config._FAKE_WIFI_SERVICE}" in persist
    assert f"chmod 755 {android_config._FAKE_WIFI_SERVICE}" in persist
    output = capsys.readouterr().out
    assert "loading virt_wifi and creating wlan0 on localhost:22040" in output
    assert (
        f"persisted fake Wi-Fi startup at {android_config._FAKE_WIFI_SERVICE}" in output
    )
    assert "fake Wi-Fi enabled on localhost:22040" in output


def test_fake_wifi_skips_apply_when_wlan0_is_present(
    tmp_path: Path, seams: Seams, capsys: pytest.CaptureFixture[str]
) -> None:
    """An existing wlan0 skips the async apply and still persists the boot script."""
    seams.states[0] = "device"
    seams.shells_answer["ip link show wlan0"] = (0, "2: wlan0: <BROADCAST>")
    with _vm(tmp_path) as resolved:
        android_config._fake_wifi(_guest(resolved))
    commands = seams.su_commands()
    assert not [command for command in commands if command.startswith("(\n")]
    assert any("mkdir -p /data/adb/service.d" in command for command in commands)
    out = capsys.readouterr().out
    assert "wlan0 already present on localhost:22040 (VirtWifi already joined)" in out


def test_fake_wifi_kickoff_failure_reports_diagnostics(
    tmp_path: Path, seams: Seams, capsys: pytest.CaptureFixture[str]
) -> None:
    """A failed async kickoff reports diagnostics and abandons the step."""
    seams.states[0] = "device"

    def responder(command: str) -> tuple[int, str] | None:
        """Fail the background kickoff and the diagnostics probe."""
        if "mkdir -p /data/adb/service.d" in command:
            return (0, "")
        if "virt_wifi: module not loaded" in command:
            return (1, "")
        if "uname -r;" in command:
            return (1, "")
        return None

    seams.responder = responder
    with (
        _vm(tmp_path) as resolved,
        pytest.raises(
            console.VmError, match="failed to start fake Wi-Fi setup on guest"
        ),
    ):
        android_config._fake_wifi(_guest(resolved))
    assert len(seams.guest("virt_wifi: module not loaded")) == 3
    err = capsys.readouterr().err
    assert "could not collect fake Wi-Fi diagnostics (is Magisk su available?)" in err


def test_fake_wifi_wait_failure_reports_diagnostics(
    tmp_path: Path,
    seams: Seams,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A guest that never reports wlan0 fails after diagnostics."""
    seams.states[0] = "device"
    monkeypatch.setattr(android_config, "_VIRT_WIFI_TIMEOUT", 4.0)

    def responder(command: str) -> tuple[int, str] | None:
        """Let the kickoff succeed and keep wlan0 absent."""
        if "virt_wifi: module not loaded" in command and "mkdir -p" not in command:
            return (0, "")
        return None

    seams.responder = responder
    with (
        _vm(tmp_path) as resolved,
        pytest.raises(
            console.VmError,
            match="ADB or wlan0 did not become ready after fake Wi-Fi setup",
        ),
    ):
        android_config._fake_wifi(_guest(resolved))
    assert seams.guest("uname -r;")
    assert (
        "waiting for guest VirtWifi setup on localhost:22040" in capsys.readouterr().out
    )


def test_fake_wifi_persist_failure_warns_and_finishes(
    tmp_path: Path, seams: Seams, capsys: pytest.CaptureFixture[str]
) -> None:
    """A failed service.d write warns but still reports fake Wi-Fi enabled."""
    seams.states[0] = "device"
    seams.shells_answer["ip link show wlan0"] = (0, "2: wlan0: <BROADCAST>")

    def responder(command: str) -> tuple[int, str] | None:
        """Fail the persist command."""
        if "mkdir -p /data/adb/service.d" in command:
            return (1, "")
        return None

    seams.responder = responder
    with _vm(tmp_path) as resolved:
        android_config._fake_wifi(_guest(resolved))
    captured = capsys.readouterr()
    assert (
        "could not persist fake Wi-Fi script (Magisk service.d may be unavailable); "
        "re-run after reboot if needed" in captured.err
    )
    assert "fake Wi-Fi enabled on localhost:22040" in captured.out


def test_fake_wifi_revert_cleans_links_asynchronously(
    tmp_path: Path, seams: Seams, capsys: pytest.CaptureFixture[str]
) -> None:
    """A present wlan0 is removed by the async revert command and ADB recovers."""
    seams.states[0] = "device"
    seams.shells_answer["ip link show wlan0"] = (0, "2: wlan0: <BROADCAST>")
    with _vm(tmp_path) as resolved:
        android_config._fake_wifi_revert(_guest(resolved))
    commands = seams.su_commands()
    assert f"rm -f {android_config._FAKE_WIFI_SERVICE}" in commands
    assert any(command[:2] == ("adb", "reconnect") for command in seams.commands)
    revert = next(command for command in commands if command.startswith("(\n"))
    assert revert.startswith("(\n  sleep 1\n")
    assert revert.endswith(") >/dev/null 2>&1 &")
    for snippet in (
        "ip link set wlan0 down 2>/dev/null || true",
        "ip link delete wlan0 2>/dev/null || true",
        "ip link set wifi_eth down 2>/dev/null || true",
        "ip link set wifi_eth name eth0 2>/dev/null || true",
        "ip link set eth0 up 2>/dev/null || true",
        "[ -e /sys/module/virt_wifi ]",
        "rmmod virt_wifi 2>/dev/null || true",
    ):
        assert snippet in revert
    captured = capsys.readouterr()
    assert captured.err == ""
    assert "reverting fake Wi-Fi on localhost:22040..." in captured.out
    assert "fake Wi-Fi reverted on localhost:22040" in captured.out


def test_fake_wifi_revert_warns_when_adb_does_not_recover(
    tmp_path: Path,
    seams: Seams,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A link change that never restores root shell warns with recovery commands."""
    seams.states[0] = "device"
    seams.shells_answer["ip link show wlan0"] = (0, "2: wlan0: <BROADCAST>")
    probes = 0

    def responder(command: str) -> tuple[int, str] | None:
        """Answer the first su probe, then refuse root after the revert kickoff."""
        nonlocal probes
        if "id -u" in command:
            probes += 1
            return (0, "0\n") if probes == 1 else (1, "")
        return None

    seams.responder = responder
    monkeypatch.setattr(android_config, "_ADB_RECOVER_TIMEOUT", 4.0)
    with _vm(tmp_path) as resolved:
        android_config._fake_wifi_revert(_guest(resolved))
    err = capsys.readouterr().err
    assert (
        "ADB did not recover within 4s after revert; if commands hang, run: "
        "adb disconnect localhost:22040 && adb connect localhost:22040"
    ) in err


def test_fake_wifi_revert_reports_eth0_when_wlan0_is_absent(
    tmp_path: Path, seams: Seams, capsys: pytest.CaptureFixture[str]
) -> None:
    """Without wlan0 the revert removes the boot script and reports eth0 up."""
    seams.states[0] = "device"
    seams.shells_answer["ip link show eth0"] = (0, "2: eth0: <BROADCAST>")
    with _vm(tmp_path) as resolved:
        android_config._fake_wifi_revert(_guest(resolved))
    commands = seams.su_commands()
    assert f"rm -f {android_config._FAKE_WIFI_SERVICE}" in commands
    assert not [command for command in commands if command.startswith("(\n")]
    out = capsys.readouterr().out
    assert "wlan0 already absent; eth0 is up on localhost:22040" in out
    assert "fake Wi-Fi reverted on localhost:22040" in out


def test_fake_wifi_refuses_a_guest_without_su(
    tmp_path: Path, seams: Seams, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Fake Wi-Fi needs Magisk su, which ``--magisk`` installs."""
    monkeypatch.setattr(android_config, "_su_probe", lambda guest: False)
    with _vm(tmp_path) as resolved:
        seams.states[0] = "device"
        with pytest.raises(console.VmError, match="fake Wi-Fi requires Magisk su"):
            android_config._fake_wifi(_guest(resolved))


def test_a_missing_gapps_archive_is_downloaded(tmp_path: Path, seams: Seams) -> None:
    """An uncached archive is fetched with curl before the sideload."""
    seams.states[0] = "sideload"
    with _vm(tmp_path) as resolved:
        android_config._gapps(resolved, _guest(resolved))
    curl = [command for command in seams.commands if command[0] == "curl"]
    assert curl[0][:2] == ("curl", "-fL")


def _refuse_tool(name: str) -> None:
    """Refuse a tool, so a test proves which branch reached it."""
    raise AssertionError(f"{name} must not be required")
