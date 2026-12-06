"""PSGallery nupkg pins: the SRI-form SHA256 the lockfile records.

``lockfile.json``'s ``psgallery`` entries are a plain version string or a
``{version, hash}`` object whose ``hash`` is the nupkg SHA256 in SRI form.
PSGallery has no release-age feature, so the version pin plus that hash is the
mitigation, and the hash is recomputed on every version bump rather than carried
over from the previous version.

The SRI spelling has to be exactly what the Nix side records
(``nix store prefetch-file --json --hash-type sha256``), so tests pin the encoding
against fixed byte inputs rather than against this implementation.
"""

import base64
import hashlib
import urllib.request

"""Public API of this module."""
__all__ = ("nupkg_hash", "sri_hash")

"""The package download endpoint, whose path segments are the module name and version."""
_PACKAGE_URL = "https://www.powershellgallery.com/api/v2/package/{module}/{version}"


def sri_hash(path: str) -> str:
    """Return the SRI-form SHA256 of the file at ``path``.

    A missing file raises ``FileNotFoundError``: an artifact that is not there
    cannot be verified, and a hash of nothing would pin garbage.
    """
    with open(path, "rb") as handle:
        digest = hashlib.sha256(handle.read()).digest()
    return "sha256-" + base64.b64encode(digest).decode("ascii")


def nupkg_hash(module_name: str, version: str) -> str:
    """Return the SRI-form SHA256 of one PSGallery module nupkg.

    An empty string means the download failed, which the caller reports as an
    unverified hash and leaves the lockfile entry unchanged. Only the payload is
    hashed, so no temporary file outlives the call.
    """
    url = _PACKAGE_URL.format(module=module_name, version=version)
    try:
        with urllib.request.urlopen(url) as response:  # noqa: S310 - fixed https URL
            payload = response.read()
    except OSError:
        return ""
    return "sha256-" + base64.b64encode(hashlib.sha256(payload).digest()).decode(
        "ascii"
    )
