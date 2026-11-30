"""Check GitHub Releases for newer GUI builds (not Proton CLI updates).

HTTPS only to api.github.com / github.com. No telemetry, no silent install.
"""

from __future__ import annotations

import hashlib
import json
import re
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from . import __version__
from .paths import GITHUB_RELEASES_API, GITHUB_RELEASES_URL, WEBSITE_URL

FETCH_TIMEOUT_SECONDS = 15
_USER_AGENT = f"proton-drive-desktop/{__version__} (+{WEBSITE_URL})"
_TAG_RE = re.compile(r"^v?(\d+(?:\.\d+)*)", re.IGNORECASE)
_SHA256_LINE_RE = re.compile(
    r"^([0-9a-fA-F]{64})\s+\*?(?:\.\/)?(.+)$",
    re.MULTILINE,
)

FetchJson = Callable[[str], Any]
FetchBytes = Callable[[str], bytes]


@dataclass(frozen=True)
class GuiReleaseInfo:
    """Latest published GUI release compared to the running ``__version__``."""

    tag: str
    version: str
    html_url: str
    body: str
    tarball_name: str
    tarball_url: str
    sha256sums_url: str
    update_available: bool
    status_line: str
    raw: str


def normalize_version(value: str) -> tuple[int, ...]:
    """Parse a tag or version string into a comparable int tuple."""
    text = (value or "").strip()
    match = _TAG_RE.match(text)
    if not match:
        return ()
    return tuple(int(part) for part in match.group(1).split("."))


def is_newer_version(remote: str, local: str = __version__) -> bool:
    """True when ``remote`` is a strictly newer semver than ``local``."""
    left = normalize_version(remote)
    right = normalize_version(local)
    if not left or not right:
        return False
    # Pad shorter tuples so 1.19 > 1.18.2
    width = max(len(left), len(right))
    left = left + (0,) * (width - len(left))
    right = right + (0,) * (width - len(right))
    return left > right


def _asset_map(assets: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    found: dict[str, dict[str, Any]] = {}
    for asset in assets:
        name = str(asset.get("name") or "")
        if name:
            found[name] = asset
    return found


def parse_latest_release_payload(
    payload: dict[str, Any],
    *,
    local_version: str = __version__,
) -> GuiReleaseInfo:
    """Build ``GuiReleaseInfo`` from a GitHub Releases API JSON object."""
    tag = str(payload.get("tag_name") or "").strip()
    version = normalize_version(tag)
    version_str = ".".join(str(part) for part in version) if version else tag.lstrip("vV")
    html_url = str(payload.get("html_url") or GITHUB_RELEASES_URL).strip() or GITHUB_RELEASES_URL
    body = str(payload.get("body") or "")
    assets = payload.get("assets") if isinstance(payload.get("assets"), list) else []
    by_name = _asset_map([a for a in assets if isinstance(a, dict)])

    tarball_name = ""
    tarball_url = ""
    # Prefer the release source tarball asset published by this project's workflow.
    for name, asset in by_name.items():
        if name.endswith(".tar.gz") and "proton-drive-desktop" in name:
            tarball_name = name
            tarball_url = str(asset.get("browser_download_url") or "")
            break
    sha_asset = by_name.get("SHA256SUMS")
    sha256sums_url = str((sha_asset or {}).get("browser_download_url") or "")

    newer = is_newer_version(version_str or tag, local_version)
    if newer:
        status = f"A newer GUI is available: {version_str or tag} (you have {local_version})."
    else:
        status = f"You are running the latest GUI ({local_version})."
    raw = json.dumps(
        {
            "tag_name": tag,
            "html_url": html_url,
            "local_version": local_version,
            "update_available": newer,
        },
        indent=2,
    )
    return GuiReleaseInfo(
        tag=tag,
        version=version_str or tag,
        html_url=html_url,
        body=body,
        tarball_name=tarball_name,
        tarball_url=tarball_url,
        sha256sums_url=sha256sums_url,
        update_available=newer,
        status_line=status,
        raw=raw,
    )


def fetch_json(
    url: str,
    *,
    timeout: float = FETCH_TIMEOUT_SECONDS,
) -> Any:
    """GET JSON from a fixed GitHub HTTPS URL."""
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": _USER_AGENT,
            "Accept": "application/vnd.github+json",
        },
        method="GET",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 — fixed GitHub URL
        charset = response.headers.get_content_charset() or "utf-8"
        return json.loads(response.read().decode(charset, errors="replace"))


def fetch_bytes(
    url: str,
    *,
    timeout: float = FETCH_TIMEOUT_SECONDS,
) -> bytes:
    """GET raw bytes from a fixed GitHub HTTPS URL."""
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": _USER_AGENT,
            "Accept": "application/octet-stream",
        },
        method="GET",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 — fixed GitHub URL
        return response.read()


def check_latest_gui_release(
    *,
    local_version: str = __version__,
    api_url: str = GITHUB_RELEASES_API,
    fetch: FetchJson | None = None,
) -> GuiReleaseInfo:
    """Query GitHub Releases latest and compare to the running GUI version."""
    loader = fetch or fetch_json
    try:
        payload = loader(api_url)
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError, ValueError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Could not check GitHub Releases: {exc}") from exc
    if not isinstance(payload, dict):
        raise RuntimeError("GitHub Releases response was not a JSON object")
    return parse_latest_release_payload(payload, local_version=local_version)


def parse_sha256sums(text: str) -> dict[str, str]:
    """Parse ``SHA256SUMS`` lines into basename → lowercase hex digest."""
    found: dict[str, str] = {}
    for match in _SHA256_LINE_RE.finditer(text or ""):
        digest = match.group(1).strip().lower()
        name = Path(match.group(2).strip()).name
        if name:
            found[name] = digest
    return found


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def download_release_tarball(
    info: GuiReleaseInfo,
    dest_dir: Path,
    *,
    fetch: FetchBytes | None = None,
) -> Path:
    """Download the release source tarball and verify against SHA256SUMS.

    Does not install or replace the running GUI. Raises on missing assets,
    network errors, or checksum mismatch.
    """
    if not info.tarball_url or not info.tarball_name:
        raise RuntimeError("Latest release has no source tarball asset")
    if not info.sha256sums_url:
        raise RuntimeError("Latest release has no SHA256SUMS asset")
    loader = fetch or fetch_bytes
    sums_text = loader(info.sha256sums_url).decode("utf-8", errors="replace")
    expected_map = parse_sha256sums(sums_text)
    expected = expected_map.get(info.tarball_name)
    if not expected:
        raise RuntimeError(f"SHA256SUMS has no entry for {info.tarball_name}")
    blob = loader(info.tarball_url)
    actual = sha256_bytes(blob)
    if actual != expected:
        raise RuntimeError(
            f"Checksum mismatch for {info.tarball_name}: expected {expected}, got {actual}"
        )
    dest_dir = dest_dir.expanduser()
    dest_dir.mkdir(parents=True, exist_ok=True)
    target = dest_dir / info.tarball_name
    target.write_bytes(blob)
    return target
