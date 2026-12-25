"""camilladsp heartbeat: resident playback-device binding loop for CamillaDSP.

This is the only component that pushes the config, and it serves every host,
including the Windows counterpart. One process holds the websocket connection
and reads the default output device in-process, so a tick spawns nothing: a
fork-per-probe loop would spawn about sixteen processes per tick, and every
`SwitchAudioSource` spawn would cost a TCC attribution through coreaudiod.

Per host behaviour:

- macOS reads CoreAudio through ctypes, so this host never spawns
  `SwitchAudioSource` or `system_profiler`.
- Windows reads WASAPI through ctypes, so the endpoint list and the friendly
  name come from the same in-process call.
- Linux reads `aplay -l`, because there is no in-process equivalent without a
  new dependency, and those hosts have no TCC cost. The NixOS config is
  `type: Alsa`, so an ALSA identifier is the only candidate CamillaDSP can
  open: a WirePlumber description or a PulseAudio sink name is not.

A WASAPI loopback capture reads a render endpoint, so `devices.capture.loopback`
makes the capture side the default playback endpoint, which is the endpoint
playback must avoid. Source: camilladsp v4.1.3 `src/wasapi_backend/device.rs`
(`find_device` switches to the Render direction in loopback mode) and
`backend_wasapi.md`. The loopback endpoint is written into the pushed config, so
the device this process measured is the device CamillaDSP opens.

The daemon has three stopped states, so a dead endpoint costs nothing:

- endpoint absent: no probe and no push, a cheap retry.
- connected but not Running: push under the doubling backoff.
- Running: skip unless the device, the config, or the live device drifted.

State lives under `$XDG_STATE_HOME/camilladsp`, or `%LOCALAPPDATA%\\nucleus\\
camilladsp` on Windows. The device cache is keyed on the capture device plus a
TTL plus the required-device rule, never on the raw probe string, which flips
between ticks.

Toggles come from `~/.local/state/nucleus/config.json`:
`camilladsp.heartbeat` gates the loop, `camilladsp.enable` gates device binding.
"""

import argparse
import ctypes
import errno
import hashlib
import importlib
import json
import os
import re
import shutil
import socket
import sys
import time
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import yaml

from nucleus.core import stream

"""Public API of this module."""
__all__ = ("main",)


"""The wait after a successful tick, in seconds."""
BASE_SLEEP = 5
"""The longest backoff between failed ticks, in seconds."""
MAX_SLEEP = 300
# An absent endpoint gets its own cadence: no probe, no push, just a cheap TCP
# connect, so the loop still notices camilladsp starting inside ten seconds.
"""The retry cadence while the endpoint is absent, in seconds."""
ABSENT_SLEEP = 10
"""The default device-cache lifetime, in seconds."""
DEFAULT_TTL = 300
"""The websocket port CamillaDSP listens on unless overridden."""
DEFAULT_PORT = 1234

"""The runtime toggle file services read directly."""
NUCLEUS_CONFIG = Path.home() / ".local/state/nucleus/config.json"
"""The per-user CamillaDSP config the heartbeat pushes."""
DEFAULT_CONFIG = Path.home() / ".config/camilladsp/configs/config.yml"

# CoreAudio selectors and scopes, as four-character codes.
# Source: CoreAudio.framework/Headers/AudioHardware.h:608-611 and
# AudioHardwareBase.h:203-334. A wrong code returns kAudioHardwareUnknownPropertyError
# ('who?'), which every caller here reads as "no device".
"""The CoreAudio system object, whose property is the default device."""
_SYSTEM_OBJECT = 1
"""`kAudioHardwarePropertyDefaultOutputDevice`."""
_SEL_DEFAULT_OUTPUT = int.from_bytes(b"dOut", "big")
"""`kAudioHardwarePropertyDevices`."""
_SEL_DEVICES = int.from_bytes(b"dev#", "big")
"""`kAudioObjectPropertyName`."""
_SEL_NAME = int.from_bytes(b"lnam", "big")
"""`kAudioDevicePropertyStreamConfiguration`."""
_SEL_STREAM_CONFIG = int.from_bytes(b"slay", "big")
"""`kAudioObjectPropertyScopeGlobal`."""
_SCOPE_GLOBAL = int.from_bytes(b"glob", "big")
"""`kAudioObjectPropertyScopeOutput`."""
_SCOPE_OUTPUT = int.from_bytes(b"outp", "big")
"""`kAudioObjectPropertyElementMain`."""
_ELEMENT_MAIN = 0
"""The CoreFoundation encoding constant for UTF-8."""
_CFSTRING_UTF8 = 0x08000100

"""The loaded CoreAudio framework, once `_coreaudio` has run."""
_ca = None
"""The loaded CoreFoundation framework, once `_coreaudio` has run."""
_cf = None


class _PropertyAddress(ctypes.Structure):
    """A CoreAudio property address: selector, scope, and element."""

    _fields_ = [
        ("selector", ctypes.c_uint32),
        ("scope", ctypes.c_uint32),
        ("element", ctypes.c_uint32),
    ]


def _note(message: str) -> None:
    """Write one timestamped record line to stderr."""
    # The heartbeat log is append-only and read long after the fact, so every
    # line carries its own local time.
    stamp = time.strftime("%Y-%m-%dT%H:%M:%S")
    print(f"{stamp} camilladsp-heartbeat: {message}", file=sys.stderr, flush=True)


def _warn(message: str) -> None:
    """Write one timestamped warning line to stderr."""
    _note(f"warning: {message}")


class _Once:
    """One cause-keyed warning record, so a broken topology logs once per tick.

    WHY mutable: the resident loop resolves every tick, so an unchanged cause
    would otherwise repeat the same line every five seconds. A different cause
    speaks up, and a successful step clears the record so the next failure is
    reported.
    """

    __slots__ = ("cause",)

    def __init__(self) -> None:
        """Start with no recorded cause."""
        self.cause = ""

    def warn(self, cause: str, message: str) -> None:
        """Warn when ``cause`` differs from the last one, then record it."""
        if self.cause == cause:
            return
        self.cause = cause
        _warn(message)

    def clear(self) -> None:
        """Forget the last cause, so the next failure is reported."""
        self.cause = ""


"""The once-per-cause record for resolution warnings."""
_TOPOLOGY = _Once()
"""The once-per-cause record for push refusals."""
_REFUSAL = _Once()


def _list_xattrs(path: str) -> list[str]:
    """Extended attribute names on path, read through libc.

    os.listxattr is absent from this interpreter build on both hosts, and a tick
    must not spawn a process, so libc is the only reader available. Any error is
    an empty list: the caller is already reporting a failure.
    """
    try:
        libc = ctypes.CDLL(None)
        libc.listxattr.restype = ctypes.c_ssize_t
        encoded = os.fsencode(path)
        if sys.platform == "darwin":
            libc.listxattr.argtypes = [
                ctypes.c_char_p,
                ctypes.c_char_p,
                ctypes.c_size_t,
                ctypes.c_int,
            ]
            size = libc.listxattr(encoded, None, 0, 0)
        else:
            libc.listxattr.argtypes = [
                ctypes.c_char_p,
                ctypes.c_char_p,
                ctypes.c_size_t,
            ]
            size = libc.listxattr(encoded, None, 0)
        if size <= 0:
            return []
        buffer = ctypes.create_string_buffer(size)
        if sys.platform == "darwin":
            written = libc.listxattr(encoded, buffer, size, 0)
        else:
            written = libc.listxattr(encoded, buffer, size)
        if written <= 0:
            return []
        return [
            name.decode("utf-8", "replace")
            for name in buffer.raw[:written].split(b"\0")
            if name
        ]
    except Exception:  # noqa: BLE001 - a diagnostic must never raise over the EDEADLK
        return []


def _provider_state(path: Path) -> str:
    """Compact description of how iCloud provisioned path, for an EDEADLK.

    A File Provider read that has to materialize content can return EDEADLK from
    a launchd context. Nothing else in the log distinguishes that from a stale
    file handle, so the failure carries the evidence needed to tell them apart.
    """
    try:
        resolved = os.path.realpath(path)
    except Exception:  # noqa: BLE001 - a diagnostic must never raise over the EDEADLK
        resolved = os.fspath(path)
    parts = [f"path={resolved}"]
    names = _list_xattrs(resolved)
    present = sorted(
        name
        for name in names
        if name.startswith("com.apple.fileprovider") or name == "com.apple.macl"
    )
    parts.append(f"xattrs={','.join(present) or 'none'}")
    placeholder = Path(resolved).parent / f".{Path(resolved).name}.icloud"
    parts.append(f"placeholder={'yes' if placeholder.exists() else 'no'}")
    return " ".join(parts)


def state_dir() -> Path:
    """Directory holding the heartbeat's device state.

    Windows keeps it under the USER root the service registry names, and POSIX
    follows XDG so a test can point ``XDG_STATE_HOME`` at a temporary directory
    instead of a live daemon's state.
    """
    if sys.platform == "win32":
        local = os.environ.get("LOCALAPPDATA")
        if not bool(local):
            raise OSError("LOCALAPPDATA is unset, so the state directory is unknown")
        return Path(local) / "nucleus" / "camilladsp"
    base = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local/state")
    return Path(base) / "camilladsp"


def _cache_paths() -> tuple[Path, Path]:
    """The device cache and its metadata file."""
    directory = state_dir()
    return directory / "available-devices.txt", directory / "available-devices.meta"


def _last_device_path() -> Path:
    """The file holding the last successfully pushed device."""
    return state_dir() / "last-device.txt"


def _last_push_path() -> Path:
    """The file holding the last pushed config fingerprint."""
    return state_dir() / "last-push.txt"


# --- CoreAudio backend -------------------------------------------------------


def _coreaudio() -> tuple[ctypes.CDLL, ctypes.CDLL]:
    """Load CoreAudio and CoreFoundation once, with every signature bound."""
    global _ca, _cf
    if _ca is not None and _cf is not None:
        return _ca, _cf
    if sys.platform != "darwin":
        raise OSError("CoreAudio is only available on macOS")
    ca = ctypes.CDLL("/System/Library/Frameworks/CoreAudio.framework/CoreAudio")
    cf = ctypes.CDLL(
        "/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation"
    )
    ca.AudioObjectGetPropertyData.argtypes = [
        ctypes.c_uint32,
        ctypes.POINTER(_PropertyAddress),
        ctypes.c_uint32,
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_uint32),
        ctypes.c_void_p,
    ]
    ca.AudioObjectGetPropertyData.restype = ctypes.c_int32
    ca.AudioObjectGetPropertyDataSize.argtypes = [
        ctypes.c_uint32,
        ctypes.POINTER(_PropertyAddress),
        ctypes.c_uint32,
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_uint32),
    ]
    ca.AudioObjectGetPropertyDataSize.restype = ctypes.c_int32
    cf.CFStringGetCString.argtypes = [
        ctypes.c_void_p,
        ctypes.c_char_p,
        ctypes.c_long,
        ctypes.c_uint32,
    ]
    cf.CFStringGetCString.restype = ctypes.c_bool
    _ca, _cf = ca, cf
    return ca, cf


def _read_u32(object_id: int, selector: int) -> int | None:
    """Read one uint32 property, or None when CoreAudio refuses it."""
    ca, _ = _coreaudio()
    address = _PropertyAddress(selector, _SCOPE_GLOBAL, _ELEMENT_MAIN)
    value = ctypes.c_uint32(0)
    size = ctypes.c_uint32(ctypes.sizeof(value))
    status = ca.AudioObjectGetPropertyData(
        object_id,
        ctypes.byref(address),
        0,
        None,
        ctypes.byref(size),
        ctypes.byref(value),
    )
    if status != 0:
        return None
    return value.value


def _read_cfstring(
    object_id: int, selector: int, scope: int = _SCOPE_GLOBAL
) -> str | None:
    """Read one string property, or None when it is unavailable."""
    ca, cf = _coreaudio()
    address = _PropertyAddress(selector, scope, _ELEMENT_MAIN)
    ref = ctypes.c_void_p()
    size = ctypes.c_uint32(ctypes.sizeof(ref))
    status = ca.AudioObjectGetPropertyData(
        object_id, ctypes.byref(address), 0, None, ctypes.byref(size), ctypes.byref(ref)
    )
    if status != 0 or not ref:
        return None
    buffer = ctypes.create_string_buffer(1024)
    if not cf.CFStringGetCString(ref, buffer, len(buffer), _CFSTRING_UTF8):
        return None
    return cast("bytes", buffer.value).decode("utf-8", "replace")


def _device_ids() -> list[int]:
    """Every device id the HAL reports."""
    ca, _ = _coreaudio()
    address = _PropertyAddress(_SEL_DEVICES, _SCOPE_GLOBAL, _ELEMENT_MAIN)
    size = ctypes.c_uint32(0)
    status = ca.AudioObjectGetPropertyDataSize(
        _SYSTEM_OBJECT, ctypes.byref(address), 0, None, ctypes.byref(size)
    )
    if status != 0 or size.value < ctypes.sizeof(ctypes.c_uint32):
        return []
    count = size.value // ctypes.sizeof(ctypes.c_uint32)
    buffer = (ctypes.c_uint32 * count)()
    status = ca.AudioObjectGetPropertyData(
        _SYSTEM_OBJECT, ctypes.byref(address), 0, None, ctypes.byref(size), buffer
    )
    if status != 0:
        return []
    return list(buffer)


def _has_output(device_id: int) -> bool:
    """True when the device exposes at least one output stream.

    An AudioBufferList starts with its buffer count, which is enough to answer
    the only question asked here: does this device play audio.
    """
    ca, _ = _coreaudio()
    address = _PropertyAddress(_SEL_STREAM_CONFIG, _SCOPE_OUTPUT, _ELEMENT_MAIN)
    size = ctypes.c_uint32(0)
    status = ca.AudioObjectGetPropertyDataSize(
        device_id, ctypes.byref(address), 0, None, ctypes.byref(size)
    )
    if status != 0 or size.value < ctypes.sizeof(ctypes.c_uint32):
        return False
    buffer = ctypes.create_string_buffer(size.value)
    status = ca.AudioObjectGetPropertyData(
        device_id, ctypes.byref(address), 0, None, ctypes.byref(size), buffer
    )
    if status != 0:
        return False
    return cast("int", ctypes.cast(buffer, ctypes.POINTER(ctypes.c_uint32))[0]) > 0


def _macos_default_output() -> str | None:
    """Name of the macOS default output, or None."""
    device_id = _read_u32(_SYSTEM_OBJECT, _SEL_DEFAULT_OUTPUT)
    if device_id is None:
        return None
    return _read_cfstring(device_id, _SEL_NAME)


def _macos_list_available(capture_device: str) -> list[str] | None:
    """Output-capable devices except the capture, byte-sorted."""
    device_ids = _device_ids()
    if not device_ids:
        # An empty HAL is a failed enumeration, not an empty device list: treating
        # it as success would silently push a null device.
        return None
    names: list[str] = []
    for device_id in device_ids:
        if not _has_output(device_id):
            continue
        name = _read_cfstring(device_id, _SEL_NAME)
        if bool(name) and name != capture_device:
            names.append(name)
    # Locale-independent ordering.
    return sorted(names, key=lambda value: value.encode("utf-8"))


# --- WASAPI backend ----------------------------------------------------------
#
# WASAPI is a COM surface, and its endpoint objects are IUnknown-only
# interfaces, so the vtable has to be declared in order: reflection cannot see
# IMMDevice's members, and a wrong slip in the order reads nothing without
# failing. These declarations spell the same interfaces.
#
# WHY the backend is unexercised off Windows: a render endpoint needs a live
# audio service and a real device. Only the heartbeat reads it, on every tick it
# resolves, and its `device_selection` record names the endpoint that came back.
# Nothing here is stubbed for a host that cannot run it.

"""The MMDevice enumerator's class id."""
_CLSID_MM_DEVICE_ENUMERATOR = "BCDE0395-E52F-467C-8E3D-C4579291692E"
"""The MMDevice enumerator's interface id."""
_IID_MM_DEVICE_ENUMERATOR = "A95664D2-9614-4F35-A746-DE8DB63617E6"
"""The COM class context that accepts any server."""
_CLSCTX_ALL = 0x17
"""The property-store mode that opens for reading."""
_STGM_READ = 0
"""`eRender`, the data flow playback uses."""
_DATA_FLOW_RENDER = 0
# WHY eConsole: it is the role Sound settings calls the default device, and the
# role the retired interop read; eMultimedia can name a different endpoint.
"""`eConsole`, the role Sound settings calls the default."""
_ROLE_CONSOLE = 0
"""The endpoint state that means the device is present."""
_STATE_ACTIVE = 0x1
"""The PROPVARIANT type tag for a wide string."""
_VT_LPWSTR = 31
"""The friendly-name property's format GUID."""
_PKEY_DEVICE_FRIENDLY_NAME = "a45c254e-df1c-4efd-8020-67d146a850e0"
"""The friendly-name property's id within its format."""
_PKEY_DEVICE_FRIENDLY_NAME_ID = 14

"""The stdcall factory on Windows, and the cdecl one where it is never called."""
_CALL_TYPE = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)

"""An interface pointer, which every COM vtable slot takes as its first argument."""
_VOID = ctypes.c_void_p

"""The loaded ole32 library, once `_ole32_library` has run."""
_ole32: ctypes.CDLL | None = None


class _Guid(ctypes.Structure):
    """A Windows GUID, in the byte order CoCreateInstance and PROPERTYKEY expect."""

    _fields_ = (
        ("data1", ctypes.c_uint32),
        ("data2", ctypes.c_uint16),
        ("data3", ctypes.c_uint16),
        ("data4", ctypes.c_ubyte * 8),
    )


class _PropertyKey(ctypes.Structure):
    """A PROPERTYKEY: the property's format GUID plus its id."""

    _fields_ = (("format_id", _Guid), ("property_id", ctypes.c_uint32))


class _PropVariant(ctypes.Structure):
    """The PROPVARIANT prefix this module reads: type tag, padding, pointer."""

    _fields_ = (
        ("value_type", ctypes.c_uint16),
        ("reserved1", ctypes.c_uint16),
        ("reserved2", ctypes.c_uint16),
        ("reserved3", ctypes.c_uint16),
        ("pointer", ctypes.c_void_p),
        ("value", ctypes.c_int32),
    )


class _Unknown(ctypes.Structure):
    """The three IUnknown slots every COM interface starts with."""

    _fields_ = (
        ("query_interface", _CALL_TYPE(ctypes.c_int32, _VOID, _VOID, _VOID)),
        ("add_ref", _CALL_TYPE(ctypes.c_uint32, _VOID)),
        ("release", _CALL_TYPE(ctypes.c_uint32, _VOID)),
    )


class _Enumerator(ctypes.Structure):
    """IMMDeviceEnumerator, in vtable order after IUnknown."""

    _fields_ = (
        ("query_interface", _CALL_TYPE(ctypes.c_int32, _VOID, _VOID, _VOID)),
        ("add_ref", _CALL_TYPE(ctypes.c_uint32, _VOID)),
        ("release", _CALL_TYPE(ctypes.c_uint32, _VOID)),
        (
            "enum_audio_endpoints",
            _CALL_TYPE(ctypes.c_int32, _VOID, ctypes.c_int32, ctypes.c_int32, _VOID),
        ),
        (
            "get_default_audio_endpoint",
            _CALL_TYPE(ctypes.c_int32, _VOID, ctypes.c_int32, ctypes.c_int32, _VOID),
        ),
    )


class _DeviceCollection(ctypes.Structure):
    """IMMDeviceCollection, in vtable order after IUnknown."""

    _fields_ = (
        ("query_interface", _CALL_TYPE(ctypes.c_int32, _VOID, _VOID, _VOID)),
        ("add_ref", _CALL_TYPE(ctypes.c_uint32, _VOID)),
        ("release", _CALL_TYPE(ctypes.c_uint32, _VOID)),
        ("get_count", _CALL_TYPE(ctypes.c_int32, _VOID, _VOID)),
        ("item", _CALL_TYPE(ctypes.c_int32, _VOID, ctypes.c_uint32, _VOID)),
    )


class _Device(ctypes.Structure):
    """IMMDevice, in vtable order after IUnknown."""

    _fields_ = (
        ("query_interface", _CALL_TYPE(ctypes.c_int32, _VOID, _VOID, _VOID)),
        ("add_ref", _CALL_TYPE(ctypes.c_uint32, _VOID)),
        ("release", _CALL_TYPE(ctypes.c_uint32, _VOID)),
        (
            "activate",
            _CALL_TYPE(ctypes.c_int32, _VOID, _VOID, ctypes.c_int32, _VOID, _VOID),
        ),
        (
            "open_property_store",
            _CALL_TYPE(ctypes.c_int32, _VOID, ctypes.c_int32, _VOID),
        ),
    )


class _PropertyStore(ctypes.Structure):
    """IPropertyStore, in vtable order after IUnknown."""

    _fields_ = (
        ("query_interface", _CALL_TYPE(ctypes.c_int32, _VOID, _VOID, _VOID)),
        ("add_ref", _CALL_TYPE(ctypes.c_uint32, _VOID)),
        ("release", _CALL_TYPE(ctypes.c_uint32, _VOID)),
        ("get_count", _CALL_TYPE(ctypes.c_int32, _VOID, _VOID)),
        ("get_at", _CALL_TYPE(ctypes.c_int32, _VOID, ctypes.c_uint32, _VOID)),
        ("get_value", _CALL_TYPE(ctypes.c_int32, _VOID, _VOID, _VOID)),
    )


def _guid(text: str) -> _Guid:
    """Parse the canonical 8-4-4-4-12 spelling into the struct's byte order."""
    return _Guid.from_buffer_copy(uuid.UUID(text).bytes_le)


def _ole32_library() -> ctypes.CDLL:
    """Load ole32 once, binding the three calls this module makes through it."""
    global _ole32
    if _ole32 is not None:
        return _ole32
    loader = getattr(ctypes, "WinDLL", ctypes.CDLL)
    library = cast("ctypes.CDLL", loader("ole32"))
    library.CoCreateInstance.argtypes = (
        ctypes.POINTER(_Guid),
        _VOID,
        ctypes.c_uint32,
        ctypes.POINTER(_Guid),
        ctypes.POINTER(ctypes.c_void_p),
    )
    library.CoCreateInstance.restype = ctypes.c_int32
    library.CoInitializeEx.argtypes = (_VOID, ctypes.c_uint32)
    library.CoInitializeEx.restype = ctypes.c_int32
    library.PropVariantClear.argtypes = (ctypes.POINTER(_PropVariant),)
    library.PropVariantClear.restype = ctypes.c_int32
    _ole32 = library
    return library


def _co_initialize() -> None:
    """Enter the multithreaded COM apartment for this thread.

    WHY there is no matching CoUninitialize: the apartment lives until the
    process exits, and this process is the resident loop. A refused call
    (S_FALSE) leaves the thread usable either way.
    """
    _ole32_library().CoInitializeEx(None, 0)


def _interface(pointer: ctypes.c_void_p) -> _Unknown:
    """Read any interface pointer as its IUnknown prefix."""
    return ctypes.cast(pointer, ctypes.POINTER(_Unknown)).contents


def _release(pointer: ctypes.c_void_p) -> None:
    """Drop one COM reference, whatever interface it points at."""
    if pointer:
        _interface(pointer).release(pointer)


def _property_store(pointer: ctypes.c_void_p) -> _PropertyStore:
    """Read a property-store pointer as its vtable."""
    return ctypes.cast(pointer, ctypes.POINTER(_PropertyStore)).contents


def _friendly_name(device: ctypes.c_void_p) -> str | None:
    """PKEY_Device_FriendlyName of one endpoint, or None when it is unreadable."""
    store = ctypes.c_void_p()
    opened = ctypes.cast(device, ctypes.POINTER(_Device)).contents.open_property_store(
        device, _STGM_READ, ctypes.byref(store)
    )
    if opened != 0 or not store:
        return None
    try:
        key = _PropertyKey(
            _guid(_PKEY_DEVICE_FRIENDLY_NAME), _PKEY_DEVICE_FRIENDLY_NAME_ID
        )
        value = _PropVariant()
        read = _property_store(store).get_value(
            store, ctypes.byref(key), ctypes.byref(value)
        )
        if read != 0:
            return None
        try:
            if value.value_type != _VT_LPWSTR or not value.pointer:
                return None
            return ctypes.wstring_at(value.pointer)
        finally:
            _ole32_library().PropVariantClear(ctypes.byref(value))
    finally:
        _release(store)


def _enumerator() -> ctypes.c_void_p | None:
    """Create the MMDevice enumerator, or None when COM refuses one."""
    pointer = ctypes.c_void_p()
    status = _ole32_library().CoCreateInstance(
        ctypes.byref(_guid(_CLSID_MM_DEVICE_ENUMERATOR)),
        None,
        _CLSCTX_ALL,
        ctypes.byref(_guid(_IID_MM_DEVICE_ENUMERATOR)),
        ctypes.byref(pointer),
    )
    if status != 0 or not pointer:
        return None
    return pointer


def _windows_default_output() -> str | None:
    """Friendly name of the default render endpoint, or None when unreadable."""
    _co_initialize()
    pointer = _enumerator()
    if pointer is None:
        return None
    try:
        device = ctypes.c_void_p()
        status = ctypes.cast(
            pointer, ctypes.POINTER(_Enumerator)
        ).contents.get_default_audio_endpoint(
            pointer, _DATA_FLOW_RENDER, _ROLE_CONSOLE, ctypes.byref(device)
        )
        if status != 0 or not device:
            return None
        try:
            return _friendly_name(device)
        finally:
            _release(device)
    finally:
        _release(pointer)


def _windows_list_available(capture_device: str) -> list[str] | None:
    """Active render endpoint names, capture device excluded and sorted."""
    _co_initialize()
    pointer = _enumerator()
    if pointer is None:
        return None
    names: list[str] = []
    try:
        collection = ctypes.c_void_p()
        status = ctypes.cast(
            pointer, ctypes.POINTER(_Enumerator)
        ).contents.enum_audio_endpoints(
            pointer, _DATA_FLOW_RENDER, _STATE_ACTIVE, ctypes.byref(collection)
        )
        if status != 0 or not collection:
            return None
        try:
            count = ctypes.c_uint32(0)
            collection_vtable = ctypes.cast(
                collection, ctypes.POINTER(_DeviceCollection)
            ).contents
            if collection_vtable.get_count(collection, ctypes.byref(count)) != 0:
                return None
            for index in range(count.value):
                device = ctypes.c_void_p()
                if collection_vtable.item(collection, index, ctypes.byref(device)) != 0:
                    continue
                try:
                    name = _friendly_name(device)
                finally:
                    _release(device)
                if bool(name and name != capture_device):
                    names.append(name)
        finally:
            _release(collection)
    finally:
        _release(pointer)
    # Locale-independent ordering, matching the other two backends.
    return sorted(names, key=lambda value: value.encode("utf-8"))


# --- Linux backend -----------------------------------------------------------


def _run(command: list[str]) -> str | None:
    """Run one backend probe, or None when the tool is absent."""
    # A missing tool is an absent backend rather than a per-tick warning.
    if shutil.which(command[0]) is None:
        return None
    try:
        completed = stream.run(
            command,
            display=stream.Display.HIDDEN,
            label="camilladsp-heartbeat",
            reason=stream.HiddenReason.BACKGROUND,
            timeout=10,
            check=False,
        )
    except (OSError, TimeoutError) as error:
        _warn(f"{command[0]} failed: {error}")
        return None
    return completed.stdout


# `aplay -l` prints one line per playback device:
#   card 0: PCH [HDA Intel PCH], device 0: ALC295 Analog [ALC295 Analog]
"""One `aplay -l` device line, capturing the card id and index."""
_APLAY_DEVICE_LINE = re.compile(
    r"^card (?P<card>\d+): (?P<card_id>\S+) \[[^\]]*\], device (?P<device>\d+):"
)
# aplay capitalizes the id: `card 0: Loopback [Loopback]`.
"""The aplay card id of the loopback capture side."""
_ALSA_LOOPBACK_CARD_ID = "loopback"


def _alsa_devices(output: str) -> list[tuple[str, int]]:
    """(card id, device index) for every playback device `aplay -l` reports.

    A loopback card is the capture side of a DSP chain and never a playback
    target, so it is not a candidate.
    """
    devices: list[tuple[str, int]] = []
    for line in output.splitlines():
        match = _APLAY_DEVICE_LINE.match(line)
        if match is None:
            continue
        card_id = match.group("card_id")
        if card_id.lower() == _ALSA_LOOPBACK_CARD_ID:
            continue
        devices.append((card_id, int(match.group("device"))))
    return devices


def _alsa_name(card_id: str, device: int) -> str:
    """CamillaDSP device string. `CARD=` matches the id, never the index."""
    return f"hw:CARD={card_id},DEV={device}"


def _linux_default_output() -> str | None:
    """First device of the first card, or None when `aplay -l` yields nothing.

    ALSA exposes no notion of a default output, so the first card wins. A host
    with several cards pins the intended device in the config, which the
    resolver leaves untouched.
    """
    output = _run(["aplay", "-l"])
    if not bool(output):
        return None
    devices = _alsa_devices(output)
    if not devices:
        return None
    card_id, device = devices[0]
    return _alsa_name(card_id, device)


def _linux_list_available(capture_device: str) -> list[str] | None:
    """Every ALSA playback device except the capture device, byte-sorted.

    A report with no parseable device line is a failed read, but a report whose
    every device is the capture device is a successful read with nothing left:
    ``first_available`` warns about a topology defect for the second and about a
    broken audio service for the first, so the two must stay apart here.
    """
    output = _run(["aplay", "-l"])
    if not bool(output):
        return None
    devices = _alsa_devices(output)
    if not devices:
        return None
    candidates = [
        _alsa_name(card_id, device)
        for card_id, device in devices
        if _alsa_name(card_id, device) != capture_device
    ]
    # Locale-independent ordering.
    return sorted(candidates, key=lambda value: value.encode("utf-8"))


# --- Device detection --------------------------------------------------------


def _default_output_backend() -> Callable[[], str | None]:
    """The default-output reader this host has."""
    if sys.platform == "darwin":
        return _macos_default_output
    if sys.platform == "win32":
        return _windows_default_output
    # WHY: every remaining POSIX host is ALSA, which has no in-process reader.
    return _linux_default_output


def _available_backend() -> Callable[[str], list[str] | None]:
    """The device-enumeration reader this host has."""
    if sys.platform == "darwin":
        return _macos_list_available
    if sys.platform == "win32":
        return _windows_list_available
    return _linux_list_available


def probe_default_output() -> str | None:
    """Name of the current system default output, or None when unknown."""
    try:
        return _default_output_backend()()
    except OSError as error:
        _warn(f"default output probe failed: {error}")
        return None


def list_available_devices(capture_device: str) -> list[str] | None:
    """Output-capable devices, capture device excluded, sorted by name."""
    try:
        return _available_backend()(capture_device)
    except OSError as error:
        _warn(f"device enumeration failed: {error}")
        return None


def device_cache_ttl() -> int:
    """The configured cache lifetime, falling back to the default."""
    raw = os.environ.get("CAMILLADSP_DEVICE_CACHE_TTL", str(DEFAULT_TTL))
    try:
        return int(raw)
    except ValueError:
        return DEFAULT_TTL


def list_available_devices_cached(
    capture_device: str, required_device: str = ""
) -> list[str] | None:
    """Cached enumeration, re-read whenever the cache cannot answer.

    The key is the capture device plus the TTL plus the required device. The raw
    probe string is deliberately absent: it flips between ticks and turned every
    flip into a full enumeration.
    """
    cache_file, meta_file = _cache_paths()
    ttl = device_cache_ttl()
    if cache_file.is_file() and meta_file.is_file():
        meta = meta_file.read_text().splitlines()
        if len(meta) >= 2:
            cached_capture, cached_at = meta[0], meta[1]
            try:
                age = int(time.time()) - int(cached_at)
            except ValueError:
                age = -1
            cached = [line for line in cache_file.read_text().splitlines() if line]
            reusable = (
                cached_capture == capture_device
                and 0 <= age < ttl
                and (not required_device or required_device in cached)
            )
            if reusable:
                return cached

    devices = list_available_devices(capture_device)
    if devices is None:
        return None
    state_dir().mkdir(parents=True, exist_ok=True)
    meta_file.write_text(f"{capture_device}\n{int(time.time())}\n")
    cache_file.write_text("".join(f"{name}\n" for name in devices))
    return devices


def invalidate_device_cache() -> None:
    """Drop the device cache so the next tick re-enumerates."""
    for path in _cache_paths():
        try:
            path.unlink()
        except FileNotFoundError:
            continue


def first_available(capture_device: str) -> tuple[str, bool]:
    """First available playback device, and whether the enumeration failed.

    The empty string with a success flag means the enumeration worked and left
    nothing, which is a different defect from a failed read: one needs a second
    endpoint, the other needs a working audio service.
    """
    devices = list_available_devices_cached(capture_device)
    if devices is None:
        return "", True
    for name in devices:
        if name != capture_device:
            return name, False
    return "", False


def save_last_device(device: str) -> None:
    """Record a device that CamillaDSP accepted."""
    if not device:
        return
    state_dir().mkdir(parents=True, exist_ok=True)
    _last_device_path().write_text(device)


def load_last_device() -> str | None:
    """The last accepted device, or None when none is recorded."""
    path = _last_device_path()
    if not path.is_file():
        return None
    value = path.read_text().strip()
    return value or None


def clear_last_device() -> None:
    """Forget the last accepted device."""
    try:
        _last_device_path().unlink()
    except FileNotFoundError:
        return


# --- Config resolution -------------------------------------------------------


def _parse_config(text: str) -> dict[str, Any]:
    """Parse one CamillaDSP config text.

    WHY an empty document reads as an empty mapping: CamillaDSP accepts a config
    with no keys, and ``safe_load`` answers ``None`` for it. A document that does
    not parse still raises, so no failure is masked here.
    """
    parsed = yaml.safe_load(text)
    if parsed is None:
        return {}
    if not isinstance(parsed, dict):
        raise yaml.YAMLError(f"config is {type(parsed).__name__}, not a mapping")
    return parsed


def _load_config(config_file: Path) -> dict[str, Any]:
    """Read and parse one CamillaDSP config file."""
    return _parse_config(config_file.read_text())


def _devices(config: dict[str, Any]) -> dict[str, Any]:
    """The `devices` mapping of a config, or an empty one."""
    value = config.get("devices")
    return value if isinstance(value, dict) else {}


def _device_of(config: dict[str, Any], direction: str) -> str:
    """The device string of one direction, or an empty string."""
    section = _devices(config).get(direction)
    if not isinstance(section, dict):
        return ""
    value = section.get("device")
    return value if isinstance(value, str) else ""


def is_loopback(config: dict[str, Any]) -> bool:
    """Whether the capture side reads a render endpoint, as WASAPI loopback does."""
    capture = _devices(config).get("capture")
    return isinstance(capture, dict) and capture.get("loopback") is True


def _capture_endpoint_of(config: dict[str, Any]) -> tuple[str, str]:
    """(device playback must avoid, loopback endpoint to write back).

    A loopback capture reads a render endpoint, so a null capture device means
    the default playback endpoint, which is the one applications play into. An
    explicit capture device is returned as is. The second member is empty for a
    capture that is not loopback: its device is a capture-side name, and writing
    a render endpoint there would replace it.
    """
    if not is_loopback(config):
        return _device_of(config, "capture"), ""
    endpoint = _device_of(config, "capture") or (probe_default_output() or "")
    return endpoint, endpoint


def loopback_capture_device(config_file: Path) -> str:
    """Render endpoint a loopback capture reads, or an empty string."""
    return _capture_endpoint_of(_load_config(config_file))[1]


def capture_exclusion(config_file: Path) -> str:
    """The device playback must avoid: the loopback endpoint, else the capture device."""
    return _capture_endpoint_of(_load_config(config_file))[0]


def _dump_config(config: dict[str, Any]) -> str:
    """Serialise a config with its key order preserved."""
    return yaml.safe_dump(config, sort_keys=False, allow_unicode=True)


def _with_device(config: dict[str, Any], device: str, capture_device: str = "") -> str:
    """Config text with the playback device set, and a loopback capture's endpoint.

    WHY the capture endpoint is written too: a loopback capture with a null
    device makes CamillaDSP resolve the default render endpoint a second time,
    so the device this process measured and the one CamillaDSP opens could
    differ. The caller passes the second member of ``_capture_endpoint_of``,
    which is empty unless the capture is loopback.
    """
    devices = _devices(config)
    playback = devices.get("playback")
    if not isinstance(playback, dict):
        playback = {}
        devices["playback"] = playback
    playback["device"] = device
    if capture_device and is_loopback(config):
        capture = devices.get("capture")
        if isinstance(capture, dict):
            capture["device"] = capture_device
    config["devices"] = devices
    return _dump_config(config)


def _resolve_in(config: dict[str, Any], capture_device: str) -> str:
    """Device detection selects from one parsed config, or an empty string."""
    probe = probe_default_output() or ""
    detected = "" if probe == capture_device else probe

    if not detected:
        saved = load_last_device()
        if bool(saved) and saved != capture_device:
            devices = list_available_devices_cached(capture_device, saved)
            if devices is None or saved in devices:
                detected = saved
            else:
                clear_last_device()

    if detected:
        return detected
    first, failed = first_available(capture_device)
    if failed:
        _TOPOLOGY.warn(
            "enumeration-failed",
            "cannot enumerate playback devices: the audio endpoint list is "
            "unavailable, so no playback device was selected",
        )
    elif not first:
        if is_loopback(config):
            _TOPOLOGY.warn(
                "no-candidate",
                "no playback device available: the loopback capture takes the "
                "default playback endpoint, so this host needs a second playback "
                "endpoint",
            )
        else:
            _TOPOLOGY.warn(
                "no-candidate",
                "no playback device available: every enumerated device is the "
                "capture endpoint",
            )
    return first


def resolve_playback_device(config_file: Path) -> str:
    """Config text with the playback device resolved when it is null.

    Resolution order: system default output, last saved device validated against
    the available list, first available device. The capture endpoint is never
    chosen, because playback and capture on one device is an audio loop. A
    config that already sets a device is returned with its original text, so
    nothing is reserialized needlessly.
    """
    original = config_file.read_text()
    config = _parse_config(original)
    if _device_of(config, "playback"):
        return original
    capture_device, loopback = _capture_endpoint_of(config)
    detected = _resolve_in(config, capture_device)
    if not detected:
        return original
    _TOPOLOGY.clear()
    save_last_device(detected)
    return _with_device(config, detected, loopback)


def target_playback_device(config_file: Path) -> str:
    """The device detection would select right now, or an empty string."""
    if not config_file.is_file():
        return ""
    try:
        config = _parse_config(resolve_playback_device(config_file))
    except yaml.YAMLError as error:
        _warn(f"resolved config is not valid YAML: {error}")
        return ""
    return _device_of(config, "playback")


def needs_push(
    state: str, live_device: str, target_device: str, config_changed: bool
) -> bool:
    """Pure skip decision.

    A null target is skipped while Running, because the resolver falls back to
    the first available device and a null device is never actually pushed.
    """
    if state == "Running" and not target_device:
        return False
    return not (
        state == "Running"
        and live_device
        and live_device == target_device
        and not config_changed
    )


def config_fingerprint(
    config_file: Path, target_device: str, capture_device: str = ""
) -> str:
    """Fingerprint over the config bytes and both resolved devices.

    The devices are part of it because the config stores them as null, so a
    device change would otherwise look like no change. A loopback capture
    follows the default playback endpoint, which can change with the config
    bytes untouched, so the capture name needs its own separator.
    """
    digest = hashlib.sha256()
    digest.update(config_file.read_bytes())
    digest.update(b"\n--playback-device--\n")
    digest.update(target_device.encode("utf-8"))
    digest.update(b"\n--capture-device--\n")
    digest.update(capture_device.encode("utf-8"))
    return digest.hexdigest()


def config_changed(
    config_file: Path, target_device: str, capture_device: str = ""
) -> bool:
    """Whether the pushed config no longer matches the current one."""
    path = _last_push_path()
    if not path.is_file():
        return True
    return path.read_text().strip() != config_fingerprint(
        config_file, target_device, capture_device
    )


def record_push(fingerprint: str) -> None:
    """Record the fingerprint of an accepted push."""
    if not fingerprint:
        return
    state_dir().mkdir(parents=True, exist_ok=True)
    _last_push_path().write_text(fingerprint)


# --- Websocket client --------------------------------------------------------


class CamillaClient:
    """One long-lived websocket connection, reconnected on demand."""

    def __init__(self, port: int) -> None:
        """Keep the port and start with no connection."""
        self.port = port
        self._socket = None

    @property
    def url(self) -> str:
        """The websocket URL of the local CamillaDSP instance."""
        return f"ws://127.0.0.1:{self.port}"

    def endpoint_up(self) -> bool:
        """Cheap TCP check, so an absent endpoint costs no probe and no push."""
        try:
            with socket.create_connection(("127.0.0.1", self.port), timeout=1):
                return True
        except OSError:
            return False

    def reset(self) -> None:
        """Drop the connection so the next request reconnects."""
        connection = self._socket
        self._socket = None
        if connection is None:
            return
        try:
            connection.close()
        except Exception as error:  # noqa: BLE001 - closing a broken socket
            _warn(f"closing the stale connection failed: {error}")

    def _connect(self):
        """Open one websocket connection to the local endpoint."""
        # WHY resolved at call time: the app carries websockets, but the
        # project's dependency set does not, so a module-level import would make
        # this module unimportable where every decision here is exercised.
        connect = importlib.import_module("websockets.sync.client").connect
        return connect(self.url, open_timeout=3, close_timeout=1, max_size=None)

    def request(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Send one protocol request and return its reply."""
        if self._socket is None:
            self._socket = self._connect()
        self._socket.send(json.dumps(payload))
        raw = self._socket.recv(timeout=10)
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8")
        return json.loads(raw)


def _state_of(response: dict[str, Any]) -> str:
    """The state string of a `GetState` reply, or empty."""
    section = response.get("GetState")
    if not isinstance(section, dict):
        return ""
    value = section.get("value")
    return value if isinstance(value, str) else ""


def _live_device(client: CamillaClient) -> str:
    """The playback device of the running config, or empty."""
    section = client.request({"GetConfig": None}).get("GetConfig")
    if not isinstance(section, dict):
        return ""
    text = section.get("value")
    if not isinstance(text, str):
        return ""
    try:
        config = _parse_config(text)
    except yaml.YAMLError:
        return ""
    return _device_of(config, "playback")


def _set_config_result(response: dict[str, Any]) -> str:
    """The result string of a `SetConfig` reply, or empty."""
    section = response.get("SetConfig")
    if not isinstance(section, dict):
        return ""
    value = section.get("result")
    return value if isinstance(value, str) else ""


def push_config(
    client: CamillaClient,
    config_file: Path,
    target_device: str,
    capture_device: str = "",
) -> bool:
    """Resolve and push the config, returning whether camilladsp accepted it.

    A loopback capture is never pushed onto the device it would feed from: an
    empty playback device binds the system default output, which is the loopback
    capture endpoint, an unresolved capture endpoint cannot be proven different
    from that output, and a playback device equal to the capture endpoint makes
    CamillaDSP capture its own output. A capture that is not loopback is pushed
    even with an empty playback device, because CamillaDSP then binds its own
    default output and nothing feeds it back.
    """
    config = _load_config(config_file)
    if target_device:
        text = _with_device(config, target_device, capture_device)
    else:
        text = resolve_playback_device(config_file)

    parsed = _parse_config(text)
    pushed_device = _device_of(parsed, "playback")
    if is_loopback(parsed):
        # WHY the capture endpoint is the one the tick resolved: resolving it
        # again here could observe a different default and prove nothing.
        if not pushed_device:
            # The resolver has already warned about the cause.
            return False
        if not capture_device:
            _REFUSAL.warn(
                "unknown-capture",
                "not pushing: the loopback capture endpoint is unresolved because "
                "no default playback endpoint was found, so playback cannot be "
                "proven different from it",
            )
            return False
        if pushed_device == capture_device:
            _REFUSAL.warn(
                "capture-equals-playback",
                f"not pushing: playback device '{pushed_device}' is also the "
                f"capture endpoint '{capture_device}', so CamillaDSP would "
                "capture its own output",
            )
            return False

    response = client.request({"SetConfig": text})
    if _set_config_result(response) != "Ok":
        # Rejected rather than unreachable, so the resolved device is probably
        # gone even though the cache still lists it.
        invalidate_device_cache()
        return False

    _REFUSAL.clear()
    save_last_device(pushed_device)
    record_push(config_fingerprint(config_file, pushed_device, capture_device))
    return True


# --- Loop --------------------------------------------------------------------


def read_toggles() -> tuple[bool, bool]:
    """(heartbeat, binding) from the nucleus runtime config, defaulting to on."""
    if not NUCLEUS_CONFIG.is_file():
        return True, True
    try:
        data = json.loads(NUCLEUS_CONFIG.read_text())
    except (OSError, json.JSONDecodeError) as error:
        _warn(f"cannot read {NUCLEUS_CONFIG}: {error}")
        return True, True
    node = data.get("camilladsp")
    if not isinstance(node, dict):
        return True, True
    heartbeat = node.get("heartbeat")
    binding = node.get("enable")
    # `or` would collapse an explicit false, so compare against None.
    return (True if heartbeat is None else bool(heartbeat)), (
        True if binding is None else bool(binding)
    )


class _Changed:
    """One record per distinct decision, so an unchanged tick repeats nothing.

    WHY mutable: the resident loop resolves every tick, so an unchanged
    selection would otherwise repeat the same line every five seconds.
    """

    __slots__ = ("selection",)

    def __init__(self) -> None:
        """Start with no recorded selection."""
        self.selection: tuple[str, str, str, str] | None = None

    def record(
        self, selection: tuple[str, str, str, str], line: Callable[[], str]
    ) -> None:
        """Log ``line`` when ``selection`` differs from the last one."""
        if self.selection == selection:
            return
        self.selection = selection
        _note(line())


def _selection_line(config_file: Path, capture: str, target: str, reason: str) -> str:
    """The `device_selection` record for one resolved decision."""
    default = probe_default_output()
    fields = [
        f"config={config_file}",
        f"capture={capture}",
        f"default_output={'unknown' if default is None else default}",
        f"target_available={'yes' if target else 'no'}",
        f"target={target}",
    ]
    if reason:
        fields.append(f"reason={reason}")
    return f"device_selection {' '.join(fields)}"


def record_device_selection(
    selection: _Changed, config_file: Path, present: bool, target: str, capture: str
) -> None:
    """Log the device decision on the first resolved tick and whenever it changes.

    The record carries the decision, never the raw default-output string: that
    string flips between ticks, and keying the record on it would turn every
    flip into a line. `default_output` joins the record only when it is
    emitted, so an unchanged tick costs no extra backend read.
    """
    if target:
        reason = ""
    elif present:
        reason = "unresolved"
    else:
        reason = "no-config"
    selection.record(
        (str(config_file), capture, target, reason),
        lambda: _selection_line(config_file, capture, target, reason),
    )


def run(port: int, config_file: Path) -> int:
    """Run the resident loop forever, answering only on interruption."""
    client = CamillaClient(port)
    selection = _Changed()
    sleep_seconds = BASE_SLEEP

    while True:
        heartbeat, binding = read_toggles()
        if not heartbeat or not binding:
            # The loop keeps running so the websocket API stays up for
            # camillagui, but nothing opens a capture device.
            time.sleep(BASE_SLEEP)
            continue

        if not client.endpoint_up():
            client.reset()
            sleep_seconds = BASE_SLEEP
            time.sleep(ABSENT_SLEEP)
            continue

        success = False
        try:
            state = _state_of(client.request({"GetState": None}))
            live = _live_device(client) if state == "Running" else ""
            present = config_file.is_file()
            target = target_playback_device(config_file) if present else ""
            capture = capture_exclusion(config_file) if present else ""
            record_device_selection(selection, config_file, present, target, capture)
            changed = present and config_changed(config_file, target, capture)
            if needs_push(state, live, target, changed):
                success = push_config(client, config_file, target, capture)
            else:
                success = True
        except OSError as error:
            detail = (
                f" [{_provider_state(config_file)}]"
                if error.errno == errno.EDEADLK
                else ""
            )
            _warn(f"tick failed: {error}{detail}")
            client.reset()
        except Exception as error:  # noqa: BLE001 - websockets raises its own types
            _warn(f"tick failed: {error}")
            client.reset()

        sleep_seconds = BASE_SLEEP if success else min(sleep_seconds * 2, MAX_SLEEP)
        time.sleep(sleep_seconds)


@dataclass(frozen=True, slots=True)
class _Options:
    """The parsed command line."""

    port: int
    config: Path


def _parse(arguments: Sequence[str]) -> _Options:
    """Parse the heartbeat's own flags."""
    # WHY prog is fixed: the Windows handover starts this module through `-c`, so
    # the derived argv[0] would spell the usage line `-c`.
    parser = argparse.ArgumentParser(
        prog="nucleus svc daemon camilladsp-heartbeat",
        description="CamillaDSP device binding heartbeat",
    )
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    namespace = parser.parse_args(tuple(arguments))
    return _Options(port=int(namespace.port), config=Path(namespace.config))


def main(argv: Sequence[str]) -> int:
    """Run the resident loop and answer the caller's status."""
    options = _parse(argv)
    return run(options.port, options.config)
