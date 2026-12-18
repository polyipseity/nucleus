"""Contract tests for the CamillaDSP configs under ``src/modules/configs/camilladsp/configs``.

A config whose ``devices.*.type`` is Alsa may name that device only as null or
as an ALSA identifier, because an ALSA backend cannot open a CoreAudio or
WASAPI name. A copied loopback name is a chain that cannot start on that host.
The ALSA default device that feeds the loopback must also be the capture
side's pair, so the two ends cannot drift apart in a one-sided edit, and no
playback device may resolve back into that loopback. A captured name also
belongs to one backend only, and a Wasapi capture with a null device reads
system audio only when it says it is loopback.
"""

import re
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import cast

import yaml

from tests.scripts_support import REPO_ROOT

"""Public API of this test module (empty)."""
__all__ = ()

"""The CamillaDSP configuration tree under test."""
_CONFIG_DIR = REPO_ROOT / "src/modules/configs/camilladsp/configs"

"""The ALSA default device definition feeding the loopback card."""
_ASOUND_CONF = REPO_ROOT / "src/modules/configs/asound/asound.conf"

"""The ALSA prefixes this repository uses for a PCM name."""
_ALSA_PREFIXES = ("hw:", "plughw:", "sysdefault:", "default", "dsnoop:")

"""Prefixes whose remainder addresses a card."""
_CARD_PREFIXES = ("hw:", "plughw:", "sysdefault:", "default:", "dsnoop:")

"""The hw:<card>,<device>,<subdevice> form naming a card and both device numbers."""
_HW_DEVICE = re.compile(r"^hw:([^,\s]+),(\d+),(\d+)$")

"""The pcm.!default block in the ALSA default configuration."""
_DEFAULT_BLOCK = re.compile(r"pcm\.!default\s*\{([^}]*)\}")

"""The slave.pcm name inside pcm.!default."""
_DEFAULT_SLAVE = re.compile(r'slave\.pcm\s+"?([^"\s}]+)"?')


def _config_mapping(path: Path) -> Mapping[str, object]:
    """Parse one CamillaDSP config file as a mapping."""
    loaded: object = yaml.safe_load(path.read_text(encoding="utf-8"))
    if loaded is None:
        return {}
    if not isinstance(loaded, Mapping):
        raise TypeError(f"{path}: expected a YAML mapping")
    return cast("Mapping[str, object]", loaded)


def _devices(config: Mapping[str, object], path: Path) -> Mapping[str, object]:
    """Return the devices mapping of one config."""
    devices = config.get("devices")
    if not devices:
        return {}
    if not isinstance(devices, Mapping):
        raise TypeError(f"{path}: devices is not a mapping")
    return cast("Mapping[str, object]", devices)


def _all_endpoints(
    config_dir: Path,
) -> Iterator[tuple[Path, str, Mapping[str, object]]]:
    """Yield (path, key, endpoint) for every devices.<key> block, deduped by file."""
    seen: set[Path] = set()
    for path in sorted(config_dir.glob("**/*.yml")):
        resolved = path.resolve()
        if resolved in seen:
            continue
        seen.add(resolved)
        config = _config_mapping(path)
        for key, endpoint in _devices(config, path).items():
            if not isinstance(endpoint, Mapping):
                continue
            yield path, key, cast("Mapping[str, object]", endpoint)


def _alsa_endpoints(config_dir: Path) -> Iterator[tuple[Path, str, object]]:
    """Yield (path, key, device) for every Alsa devices.<key> block, deduped by file."""
    for path, key, endpoint in _all_endpoints(config_dir):
        if endpoint.get("type") == "Alsa":
            yield path, key, endpoint.get("device")


def _default_slave(asound: Path) -> tuple[str, tuple[str, str, str]] | None:
    """Return (raw, (card, device, subdevice)) for pcm.!default's slave.pcm, or None."""
    block = _DEFAULT_BLOCK.search(asound.read_text(encoding="utf-8"))
    if block is None:
        return None
    slave = _DEFAULT_SLAVE.search(block.group(1))
    if slave is None:
        return None
    raw = str(slave.group(1))
    parsed = _HW_DEVICE.match(raw)
    if parsed is None:
        return None
    return raw, (
        str(parsed.group(1)),
        str(parsed.group(2)),
        str(parsed.group(3)),
    )


def _names_card(raw: str, card: str) -> bool:
    """Return whether an ALSA PCM name addresses ``card`` in any prefix spelling."""
    name = raw
    for prefix in _CARD_PREFIXES:
        if name.startswith(prefix):
            name = name[len(prefix) :]
            break
    keyed = re.match(r"CARD=(?P<card>[^,]+)", name, re.IGNORECASE)
    head = keyed if keyed is not None else re.match(r"(?P<card>[^,=]+)", name)
    return head is not None and str(head.group("card")).lower() == card.lower()


def test_alsa_devices_name_alsa_devices() -> None:
    """Every Alsa device is null or an ALSA PCM identifier."""
    problems: list[str] = []
    inspected = 0
    for path, key, device in _alsa_endpoints(_CONFIG_DIR):
        inspected += 1
        if device is None:
            continue
        if not isinstance(device, str) or not device.startswith(_ALSA_PREFIXES):
            problems.append(f"{path}: devices.{key}.device = {device!r}")
    assert inspected > 0, (
        f"no Alsa device found under {_CONFIG_DIR}, so the property passed vacuously"
    )
    assert not problems, "an Alsa backend cannot open " + "; ".join(problems)


def test_default_device_pairs_with_capture() -> None:
    """The ALSA default slave pairs with capture and never feeds playback."""
    asound = _ASOUND_CONF
    assert asound.is_file(), f"{asound} does not exist"
    slave = _default_slave(asound)
    assert slave is not None, (
        f"{asound}: no pcm.!default slave.pcm of the hw:<card>,<device>,<subdevice> shape"
    )
    raw, (card, playback_device, subdevice) = slave
    # ref: Documentation/sound/cards/aloop.rst -- a loopback card's playback
    # device 0 pairs with its capture device 1.
    capture_device = str(int(playback_device) + 1)

    # WHY scan every host config: the Alsa configs are the NixOS ones, so an
    # Alsa hw: capture in any other host config is a host that needs this file too.
    unpaired: list[str] = []
    mismatched: list[str] = []
    self_feeding: list[str] = []
    paired = 0
    capture_count = 0
    for path, key, device in _alsa_endpoints(_CONFIG_DIR):
        # WHY reject default and loopback-card playback: default resolves through
        # asound.conf into the loopback, so playback would re-capture its own output,
        # as would any other name on that card.
        if key == "playback":
            if not isinstance(device, str):
                continue
            if device == "default":
                self_feeding.append(
                    f"{path}: playback device {device!r} resolves through the ALSA default"
                )
            elif _names_card(device, card):
                self_feeding.append(
                    f"{path}: playback device {device!r} names the loopback card {card!r}"
                )
            continue
        if key != "capture":
            continue
        capture_count += 1
        capture = _HW_DEVICE.match(device) if isinstance(device, str) else None
        if capture is None:
            unpaired.append(f"{path}: capture device {device!r}")
            continue
        paired += 1
        if (capture.group(1), capture.group(2), capture.group(3)) != (
            card,
            capture_device,
            subdevice,
        ):
            mismatched.append(
                f"{path}: capture device {device!r} is not the other side of "
                f"{asound} slave.pcm {raw!r}"
            )
    assert paired == capture_count, (
        f"{paired} of {capture_count} Alsa capture endpoints under {_CONFIG_DIR} "
        f"cannot be paired with {asound}: " + "; ".join(unpaired)
    )
    assert paired > 0, (
        f"no Alsa capture endpoint under {_CONFIG_DIR}, "
        f"so the pairing of {asound} was never exercised"
    )
    assert not mismatched, "; ".join(mismatched)
    assert not self_feeding, (
        f"an Alsa playback device resolves through {asound} back into the loopback "
        "it captures from: " + "; ".join(self_feeding)
    )


def test_backend_device_names() -> None:
    """A device name belongs to one backend and a null Wasapi capture is loopback."""
    wrong_backend: list[str] = []
    missing_loopback: list[str] = []
    wasapi_capture = 0
    for path, key, endpoint in _all_endpoints(_CONFIG_DIR):
        device = endpoint.get("device")
        kind = endpoint.get("type")
        if isinstance(device, str) and "BlackHole" in device and kind != "CoreAudio":
            wrong_backend.append(
                f"{path}: devices.{key}.device = {device!r} is a CoreAudio name under {kind}"
            )
        if key == "capture" and kind == "Wasapi":
            wasapi_capture += 1
            if device is None and endpoint.get("loopback") is not True:
                missing_loopback.append(
                    f"{path}: Wasapi capture with no device needs loopback: true"
                )
    assert wasapi_capture > 0, (
        f"no Wasapi capture endpoint under {_CONFIG_DIR}, so the loopback property passed vacuously"
    )
    assert not wrong_backend, "a device name belongs to one backend: " + "; ".join(
        wrong_backend
    )
    assert not missing_loopback, "; ".join(missing_loopback)
