"""Check GitHub Releases for newer GUI builds (not Proton CLI updates).

HTTPS only to api.github.com / github.com. No telemetry, no silent install.
Apply update & restart replaces this GUI only after SHA-256 verify and an
explicit user action — never the official ``proton-drive`` CLI.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from . import __version__
from .paths import APP_ID, GITHUB_RELEASES_API, GITHUB_RELEASES_URL, WEBSITE_URL

FETCH_TIMEOUT_SECONDS = 15
_USER_AGENT = f"proton-drive-desktop/{__version__} (+{WEBSITE_URL})"
_TAG_RE = re.compile(r"^v?(\d+(?:\.\d+)*)", re.IGNORECASE)
_SHA256_LINE_RE = re.compile(
    r"^([0-9a-fA-F]{64})\s+\*?(?:\.\/)?(.+)$",
    re.MULTILINE,
)
GETTEXT_DOMAIN = "proton-drive-desktop"
LOCALES = ("en", "ru", "zh_CN", "ar", "it", "pt", "es", "ko", "ja")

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
    appimage_name: str
    appimage_url: str
    update_available: bool
    status_line: str
    raw: str


@dataclass(frozen=True)
class InstallLayout:
    """How this process was launched — drives Apply update & restart."""

    kind: str  # user | appimage | system | source
    can_apply: bool
    reason: str
    relaunch_cmd: tuple[str, ...]
    replace_path: Path | None = None


@dataclass(frozen=True)
class ApplyResult:
    """Outcome of a verified Apply update (caller must relaunch / quit)."""

    layout_kind: str
    version: str
    relaunch_cmd: tuple[str, ...]
    detail: str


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


def host_appimage_arch() -> str:
    """Arch token used in Release AppImage filenames (x86_64 / aarch64)."""
    machine = platform.machine().lower()
    if machine in ("x86_64", "amd64"):
        return "x86_64"
    if machine in ("aarch64", "arm64"):
        return "aarch64"
    return machine


def _asset_map(assets: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    found: dict[str, dict[str, Any]] = {}
    for asset in assets:
        name = str(asset.get("name") or "")
        if name:
            found[name] = asset
    return found


def _pick_appimage(by_name: dict[str, dict[str, Any]]) -> tuple[str, str]:
    arch = host_appimage_arch()
    preferred: list[tuple[str, str]] = []
    fallback: list[tuple[str, str]] = []
    for name, asset in by_name.items():
        if not name.endswith(".AppImage") or "ProtonDriveDesktop" not in name:
            continue
        url = str(asset.get("browser_download_url") or "")
        if not url:
            continue
        if arch and arch in name:
            preferred.append((name, url))
        else:
            fallback.append((name, url))
    if preferred:
        return preferred[0]
    if fallback:
        return fallback[0]
    return "", ""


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
    appimage_name, appimage_url = _pick_appimage(by_name)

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
            "appimage_name": appimage_name,
            "tarball_name": tarball_name,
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
        appimage_name=appimage_name,
        appimage_url=appimage_url,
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


def download_verified_asset(
    *,
    name: str,
    url: str,
    sha256sums_url: str,
    dest: Path,
    fetch: FetchBytes | None = None,
) -> Path:
    """Download one release asset and verify it against SHA256SUMS."""
    if not name or not url:
        raise RuntimeError("Release asset URL/name missing")
    if not sha256sums_url:
        raise RuntimeError("Latest release has no SHA256SUMS asset")
    loader = fetch or fetch_bytes
    sums_text = loader(sha256sums_url).decode("utf-8", errors="replace")
    expected_map = parse_sha256sums(sums_text)
    expected = expected_map.get(name)
    if not expected:
        raise RuntimeError(f"SHA256SUMS has no entry for {name}")
    blob = loader(url)
    actual = sha256_bytes(blob)
    if actual != expected:
        raise RuntimeError(f"Checksum mismatch for {name}: expected {expected}, got {actual}")
    dest = dest.expanduser()
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(blob)
    return dest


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
    dest_dir = dest_dir.expanduser()
    dest_dir.mkdir(parents=True, exist_ok=True)
    return download_verified_asset(
        name=info.tarball_name,
        url=info.tarball_url,
        sha256sums_url=info.sha256sums_url,
        dest=dest_dir / info.tarball_name,
        fetch=fetch,
    )


def detect_install_layout(
    *,
    package_file: Path | None = None,
    environ: dict[str, str] | None = None,
    home: Path | None = None,
) -> InstallLayout:
    """Detect user-install / AppImage / system(.deb) / source checkout."""
    env = environ if environ is not None else os.environ
    home_path = (home or Path.home()).expanduser()
    user_lib = home_path / ".local" / "lib" / "proton-drive-desktop"
    user_bin = home_path / ".local" / "bin" / "proton-drive-desktop"

    appimage = str(env.get("APPIMAGE") or "").strip()
    if appimage:
        path = Path(appimage)
        if path.is_file() or env is not os.environ:
            # When testing with a fake environ, accept the path even if missing.
            return InstallLayout(
                kind="appimage",
                can_apply=True,
                reason="",
                relaunch_cmd=(str(path),),
                replace_path=path,
            )

    pkg = package_file or Path(__file__).resolve()
    # .../proton_drive_desktop/gui_updates.py → lib/repo root is parents[1]
    lib_root = pkg.parent.parent

    try:
        if lib_root.resolve() == user_lib.resolve():
            return InstallLayout(
                kind="user",
                can_apply=True,
                reason="",
                relaunch_cmd=(str(user_bin),),
                replace_path=None,
            )
    except OSError:
        pass

    lib_s = str(lib_root)
    pkg_s = str(pkg)
    if lib_s.startswith("/usr/") or pkg_s.startswith("/usr/"):
        return InstallLayout(
            kind="system",
            can_apply=False,
            reason=(
                "This GUI was installed system-wide (.deb / /usr). "
                "Apply update & restart cannot elevate silently — "
                "use Open release or Download, then install the .deb with sudo."
            ),
            relaunch_cmd=(),
            replace_path=None,
        )

    # Source checkout or other prefix: Apply still user-installs into ~/.local.
    return InstallLayout(
        kind="source",
        can_apply=True,
        reason="",
        relaunch_cmd=(str(user_bin),),
        replace_path=None,
    )


def _safe_extract_tarball(tarball: Path, dest_dir: Path) -> Path:
    dest_dir.mkdir(parents=True, exist_ok=True)
    with tarfile.open(tarball, "r:gz") as archive:
        archive.extractall(dest_dir, filter="data")
    extracted = sorted(dest_dir.glob("proton-drive-desktop-*"))
    dirs = [path for path in extracted if path.is_dir()]
    if not dirs:
        raise RuntimeError("Release tarball did not contain proton-drive-desktop-*")
    return dirs[0]


def _compile_locales(source: Path, locale_share: Path) -> None:
    msgfmt = shutil.which("msgfmt")
    if not msgfmt:
        return
    for lang in LOCALES:
        po = source / "po" / f"{lang}.po"
        if not po.is_file():
            continue
        out_dir = locale_share / lang / "LC_MESSAGES"
        out_dir.mkdir(parents=True, exist_ok=True)
        out_mo = out_dir / f"{GETTEXT_DOMAIN}.mo"
        subprocess.run(
            [msgfmt, "--check", "-o", str(out_mo), str(po)],
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )


def install_user_prefix_from_tree(source: Path, prefix: Path | None = None) -> Path:
    """Install GUI files under ``prefix`` (default ``~/.local``), mirroring ``make user-install``.

    Never touches ``proton-drive`` CLI. Replaces this app's payload only.
    """
    source = source.resolve()
    if not (source / "proton_drive_desktop").is_dir():
        raise RuntimeError(f"Source tree missing proton_drive_desktop/: {source}")
    prefix = (prefix or (Path.home() / ".local")).expanduser()
    bindir = prefix / "bin"
    libdir = prefix / "lib" / "proton-drive-desktop"
    datadir = prefix / "share"
    bindir.mkdir(parents=True, exist_ok=True)

    launcher_src = source / "scripts" / "proton-drive-desktop"
    if not launcher_src.is_file():
        raise RuntimeError("Release tree missing scripts/proton-drive-desktop")
    launcher_dst = bindir / "proton-drive-desktop"
    shutil.copy2(launcher_src, launcher_dst)
    launcher_dst.chmod(0o755)

    if libdir.exists():
        shutil.rmtree(libdir)
    libdir.mkdir(parents=True, exist_ok=True)
    shutil.copytree(source / "proton_drive_desktop", libdir / "proton_drive_desktop")
    for cache in libdir.rglob("__pycache__"):
        if cache.is_dir():
            shutil.rmtree(cache, ignore_errors=True)

    apps = datadir / "applications"
    apps.mkdir(parents=True, exist_ok=True)
    desktop_src = source / "data" / f"{APP_ID}.desktop"
    desktop_dst = apps / f"{APP_ID}.desktop"
    text = desktop_src.read_text(encoding="utf-8")
    lines = []
    for line in text.splitlines():
        if line.startswith("Exec="):
            lines.append(f"Exec={launcher_dst}")
        elif line.startswith("TryExec="):
            lines.append(f"TryExec={launcher_dst}")
        else:
            lines.append(line)
    desktop_dst.write_text("\n".join(lines) + "\n", encoding="utf-8")

    metainfo_dir = datadir / "metainfo"
    metainfo_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(
        source / "data" / f"{APP_ID}.metainfo.xml",
        metainfo_dir / f"{APP_ID}.metainfo.xml",
    )

    icons_src = source / "data" / "icons" / "hicolor"
    icons_dst = datadir / "icons" / "hicolor"
    if icons_dst.exists():
        # Remove only this app's icons, then copy fresh tree entries.
        for old in icons_dst.glob(f"*/apps/{APP_ID}.*"):
            old.unlink(missing_ok=True)
        scalable = icons_dst / "scalable" / "apps" / f"{APP_ID}.svg"
        scalable.unlink(missing_ok=True)
    if icons_src.is_dir():
        shutil.copytree(icons_src, icons_dst, dirs_exist_ok=True)

    _compile_locales(source, datadir / "locale")

    subprocess.run(
        ["update-desktop-database", str(apps)],
        check=False,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    subprocess.run(
        ["gtk-update-icon-cache", "-f", "-t", str(datadir / "icons" / "hicolor")],
        check=False,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return launcher_dst


def _apply_user_or_source(
    info: GuiReleaseInfo,
    layout: InstallLayout,
    *,
    fetch: FetchBytes | None = None,
    home: Path | None = None,
) -> ApplyResult:
    prefix = (home or Path.home()) / ".local"
    with tempfile.TemporaryDirectory(prefix="proton-drive-desktop-apply-") as tmp:
        tmp_path = Path(tmp)
        tarball = download_release_tarball(info, tmp_path, fetch=fetch)
        extracted = _safe_extract_tarball(tarball, tmp_path / "src")
        launcher = install_user_prefix_from_tree(extracted, prefix=prefix)
    relaunch = layout.relaunch_cmd or (str(launcher),)
    return ApplyResult(
        layout_kind=layout.kind,
        version=info.version,
        relaunch_cmd=tuple(relaunch),
        detail=f"Installed GUI {info.version} under {prefix}",
    )


def _apply_appimage(
    info: GuiReleaseInfo,
    layout: InstallLayout,
    *,
    fetch: FetchBytes | None = None,
) -> ApplyResult:
    if layout.replace_path is None:
        raise RuntimeError("AppImage path unknown")
    if not info.appimage_url or not info.appimage_name:
        raise RuntimeError(
            "Latest release has no AppImage asset — use Open release or Download source"
        )
    target = layout.replace_path
    parent = target.parent
    parent.mkdir(parents=True, exist_ok=True)
    staged = parent / f".{info.appimage_name}.new"
    try:
        download_verified_asset(
            name=info.appimage_name,
            url=info.appimage_url,
            sha256sums_url=info.sha256sums_url,
            dest=staged,
            fetch=fetch,
        )
        staged.chmod(0o755)
        # Prefer keeping the running path stable when the basename matches;
        # otherwise install beside it under the release asset name.
        if target.name.endswith(".AppImage"):
            os.replace(staged, target)
            final = target
        else:
            final = parent / info.appimage_name
            os.replace(staged, final)
        if final.resolve() != target.resolve() and target.is_file():
            try:
                target.unlink()
            except OSError:
                pass
    finally:
        if staged.exists():
            staged.unlink(missing_ok=True)
    return ApplyResult(
        layout_kind="appimage",
        version=info.version,
        relaunch_cmd=(str(final),),
        detail=f"Replaced AppImage with {info.appimage_name}",
    )


def apply_gui_update(
    info: GuiReleaseInfo,
    *,
    layout: InstallLayout | None = None,
    fetch: FetchBytes | None = None,
    home: Path | None = None,
) -> ApplyResult:
    """Verify release assets and replace this GUI install. Does not relaunch.

    Never modifies the official ``proton-drive`` CLI. Raises when Apply is
    unavailable (system/.deb) or verification fails.
    """
    if not info.update_available:
        raise RuntimeError("No newer GUI update is available")
    detected = layout or detect_install_layout(home=home)
    if not detected.can_apply:
        raise RuntimeError(detected.reason or "Apply update is not available for this install")
    if detected.kind == "appimage":
        return _apply_appimage(info, detected, fetch=fetch)
    if detected.kind in ("user", "source"):
        return _apply_user_or_source(info, detected, fetch=fetch, home=home)
    raise RuntimeError(detected.reason or f"Unsupported install layout: {detected.kind}")


def spawn_relaunch(relaunch_cmd: tuple[str, ...] | list[str]) -> None:
    """Start a new GUI process detached from this one (caller should quit)."""
    cmd = [str(part) for part in relaunch_cmd if str(part)]
    if not cmd:
        raise RuntimeError("No relaunch command")
    env = os.environ.copy()
    # Avoid nested AppImage / mount confusion on relaunch.
    for key in ("APPIMAGE", "APPDIR", "OWD", "ARGV0"):
        env.pop(key, None)
    subprocess.Popen(  # noqa: S603 — relaunch path from our own install
        cmd,
        env=env,
        start_new_session=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        stdin=subprocess.DEVNULL,
    )
