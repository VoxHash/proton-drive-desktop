"""GTK4 / libadwaita desktop UI for the official Proton Drive CLI."""

from __future__ import annotations

import datetime as dt
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")

from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk, Pango

from . import __version__
from .cli import (
    CliError,
    CliVersionInfo,
    NotLoggedIn,
    ProtonDriveCli,
    TransferCancelled,
    TransferProgress,
    account_email,
    added_by_email,
    album_cli_path,
    cli_help_exposes_storage_quota,
    find_binary,
    format_size,
    invitation_name,
    invitation_uid,
    join_path,
    member_email,
    member_role,
    node_name,
    node_size,
    normalize_takeout_includes,
    parse_filesystem_size_payload,
    parse_version_output,
    photo_cli_path,
    TAKEOUT_INCLUDE_CHOICES,
)
from .config import (
    SYNC_INTERVAL_SECONDS_MAX,
    SYNC_INTERVAL_SECONDS_MIN,
    SYNC_PASS_TIMEOUT_SECONDS_MAX,
    SYNC_PASS_TIMEOUT_SECONDS_MIN,
    SYNC_PASS_TIMEOUT_SECONDS_SUGGESTED,
    TRANSFER_MAX_CONCURRENCY_MAX,
    TRANSFER_MAX_CONCURRENCY_MIN,
    apply_theme,
    download_folder,
    empty_sync_pair,
    ensure_sync_pairs,
    load as load_config,
    normalize_sync_conflict_policy,
    normalize_sync_direction,
    normalize_sync_interval_seconds,
    normalize_sync_pass_timeout_seconds,
    normalize_sync_remote_root,
    normalize_transfer_max_concurrency,
    save as save_config,
    set_gui_busy,
    sync_folder as configured_sync_folder,
    sync_pair_local_paths,
)
from .i18n import _, apply_gtk_direction, language_choices, ngettext, normalize_language, restore_session_locale_env
from .cli_verify import verify_proton_drive_binary
from .gui_updates import (
    ApplyResult,
    GuiReleaseInfo,
    InstallLayout,
    apply_gui_update,
    check_latest_gui_release,
    detect_install_layout,
    download_release_tarball,
    spawn_relaunch,
)
from .notify import notify_worker_failure
from .path_trigger import (
    PATH_TRIGGER_DEBOUNCE_SECONDS,
    GioTreeMonitor,
    MultiGioTreeMonitor,
    local_watch_available,
    request_pass_soon,
)
from .sync import (
    activity_snapshot,
    due_for_pass,
    format_preview_message,
    format_seed_message,
    format_status_line,
    mark_worker_idle,
    mark_worker_paused,
    mark_worker_stopped,
    preview_pass,
    seed_sync_delta,
    spawn_worker,
    sync_is_paused,
)
from .paths import (
    ACCOUNT_URL,
    APP_ICON_NAME,
    APP_ID,
    CLI_DOWNLOAD_URL,
    CLI_HELP_URL,
    DRIVE_WEB_URL,
    GITHUB_RELEASES_URL,
    HELP_URL,
    ISSUE_URL,
    PRIVACY_URL,
    TERMS_URL,
    WEBSITE_URL,
    cli_data_dir,
    hicolor_dir,
    icon_png,
    icon_theme_search_path,
    repo_root,
    sync_systemd_path_unit_path,
    xdg_autostart_path,
)
from .systemd_sync import (
    set_sync_path_trigger,
    set_sync_systemd,
    sync_path_unit_is_enabled,
    sync_timer_is_enabled,
    systemd_user_available,
)
from .tray import StatusNotifierTray
from .transfer_queue import QueueSnapshot, TransferJob, TransferQueue
from .upload_ignore import prepare_upload_paths
from .deep_search import (
    DEEP_SEARCH_SCOPE_CURRENT,
    DEEP_SEARCH_SCOPE_FILTER,
    DEEP_SEARCH_SCOPE_MY_FILES,
    DEEP_SEARCH_SCOPE_SHARED,
    DeepSearchCancelled,
    DeepSearchHit,
    deep_search_root,
    deep_search_scope_allowed,
    normalize_deep_search_scope,
    walk_name_matches,
)

_UNSHAREABLE_ROOTS = {"/my-files", "/photos", "/shared-with-me", "/trash"}
_INVITE_ROLES = ("viewer", "editor", "admin")
_LINK_ROLES = ("viewer", "editor")

# Toolbar: back / search / view / menu / new / upload / download / refresh /
# trash-section empty+delete-permanent / login. Item actions (rename, copy, move,
# share, open, trash, properties) are right-click only — see ROADMAP.

# GDK4 only names primary/middle/secondary. On Linux, button 8 is Back and
# button 9 is Forward (X11/Wayland; gaming mice that emit standard buttons work).
_GDK_BUTTON_BACK = 8
_GDK_BUTTON_FORWARD = 9
# Session-only browse history bound (paths/view state in RAM; never written to disk).
_NAV_HISTORY_MAX = 64


def _sections() -> tuple[tuple[str, str, str], ...]:
    return (
        (_("My files"), "/my-files", "folder-documents-symbolic"),
        (_("Photos"), "/photos", "folder-pictures-symbolic"),
        (_("Shared with me"), "/shared-with-me", "system-users-symbolic"),
        (_("Trash"), "/trash", "user-trash-symbolic"),
    )


def _item_count(count: int) -> str:
    return ngettext("{count} item", "{count} items", count).format(count=count)


def sidebar_account_text(*, signed_in: bool, email: str = "") -> str:
    """Sidebar account line: signed-in email (footer stays email-free)."""
    if not signed_in:
        return _("Not signed in")
    text = (email or "").strip()
    return text if text else _("Signed in")


def listing_status_extra(*, invitation_count: int = 0, photos_timeline_count: int | None = None) -> str:
    """Footer status suffix without account email."""
    if photos_timeline_count is not None:
        return ngettext("{count} photo", "{count} photos", photos_timeline_count).format(
            count=photos_timeline_count
        )
    if invitation_count > 0:
        return ngettext("{count} invitation", "{count} invitations", invitation_count).format(
            count=invitation_count
        )
    return ""


def pending_upload_names_missing(existing_names: set[str] | frozenset[str], pending_names: set[str] | frozenset[str] | list[str]) -> list[str]:
    """Basenames still in-flight and not yet present in the live listing."""
    existing = {str(n) for n in existing_names}
    return sorted(str(n) for n in pending_names if str(n) and str(n) not in existing)


def listing_name_matches(name: str, query: str) -> bool:
    """Case-insensitive substring match for in-list folder filtering (Ctrl+F)."""
    needle = query.strip().casefold()
    if not needle:
        return True
    return needle in name.casefold()


_NON_DOWNLOADABLE_KINDS = frozenset({"day", "album", "invitation", "uploading"})
_NON_MOVABLE_KINDS = frozenset({"invitation", "day", "album", "uploading"})


def is_downloadable_kind(kind: str) -> bool:
    """True when toolbar Download can run proton-drive filesystem/photo download."""
    return kind not in _NON_DOWNLOADABLE_KINDS


# Open vs Download (Proton-style): folders navigate; files download then launch.
OPEN_INTENT_NAVIGATE = "navigate"
OPEN_INTENT_LAUNCH = "launch"
OPEN_INTENT_INVITATION = "invitation"
OPEN_INTENT_REFUSE = "refuse"


def open_intent_for_kind(kind: str) -> str:
    """How Open should treat a listing row (not the same as Download).

    * ``navigate`` — enter folder / day / album
    * ``launch`` — ensure a local copy, then open with the default app
    * ``invitation`` — accept/reject dialog
    * ``refuse`` — cannot open
    """
    key = str(kind or "").strip().lower()
    if key in {"folder", "day", "album"}:
        return OPEN_INTENT_NAVIGATE
    if key == "invitation":
        return OPEN_INTENT_INVITATION
    if key in {"file", "photo"} or is_downloadable_kind(key):
        return OPEN_INTENT_LAUNCH
    return OPEN_INTENT_REFUSE


def open_action_tooltip(kind: str) -> str:
    """Context-menu tooltip for Open (distinct from Download)."""
    intent = open_intent_for_kind(kind)
    if intent == OPEN_INTENT_NAVIGATE:
        return _("Enter this folder")
    if intent == OPEN_INTENT_LAUNCH:
        return _("Download if needed, then open with the default app")
    if intent == OPEN_INTENT_INVITATION:
        return _("Review this invitation")
    return _("Cannot open this item")


def download_action_tooltip() -> str:
    """Context-menu / toolbar tooltip for Download (save only)."""
    return _("Save to the download folder (does not open the file)")


def snapshot_dir_names(folder: Path) -> set[str]:
    """Names currently present in *folder* (for resolving a new download)."""
    if not folder.is_dir():
        return set()
    try:
        return {p.name for p in folder.iterdir()}
    except OSError:
        return set()


def resolve_downloaded_path(
    dest: Path,
    remote_name: str,
    *,
    before_names: set[str] | None = None,
) -> Path | None:
    """Locate the local path produced by downloading *remote_name* into *dest*.

    When *before_names* is set (snapshot before the CLI download), prefer newly
    created paths so a ``rename`` conflict does not open a stale same-named file.
    """
    if not dest.is_dir():
        return None
    try:
        children = list(dest.iterdir())
    except OSError:
        return None
    exact = dest / remote_name
    before = before_names if before_names is not None else set()
    newcomers = [p for p in children if p.name not in before]
    # Exact name appeared during this download.
    if exact.exists() and (before_names is None or remote_name not in before):
        return exact
    if len(newcomers) == 1:
        return newcomers[0]
    stem = Path(remote_name).stem.casefold()
    pool = newcomers if newcomers else children
    matches = [
        p
        for p in pool
        if Path(p.name).stem.casefold() == stem or p.name.casefold().startswith(stem)
    ]
    if len(matches) == 1:
        return matches[0]
    if matches:
        try:
            return max(matches, key=lambda p: p.stat().st_mtime)
        except OSError:
            return matches[0]
    if exact.exists():
        return exact
    return None


def drag_out_section_allowed(section: str) -> bool:
    """Drag-out download is limited to My files (not Shared / Trash / Photos chrome)."""
    return section == "/my-files"


def filter_drag_out_items(section: str, items: list) -> list:
    """Selected listing rows eligible for drag-out → local folder download."""
    if not drag_out_section_allowed(section):
        return []
    out = []
    for item in items:
        kind = getattr(item, "kind", "")
        path = getattr(item, "path", "")
        if not is_downloadable_kind(str(kind)):
            continue
        if not str(path).startswith("/my-files"):
            continue
        out.append(item)
    return out


def drag_out_selection_key(items: list) -> tuple[str, ...]:
    """Stable fingerprint for a drag-out selection (paths only)."""
    return tuple(sorted(str(getattr(item, "path", "")) for item in items if getattr(item, "path", "")))


def collect_staged_paths(staging: Path) -> list[Path]:
    """Top-level children produced by a drag-out staging download."""
    if not staging.is_dir():
        return []
    return sorted(p for p in staging.iterdir() if p.exists())


def key_requests_trash(keyval: int) -> bool:
    """True when Delete / KP_Delete / Backspace should run toolbar Trash."""
    return keyval in (Gdk.KEY_Delete, Gdk.KEY_KP_Delete, Gdk.KEY_BackSpace)


def mouse_button_action(button: int) -> str | None:
    """Map a mouse button to a supported action name, or None if unused.

    ``history-back`` — X11/Wayland Back (button 8), same as Alt+Left / toolbar Back.
    ``history-forward`` — X11/Wayland Forward (button 9), same as Alt+Right.
    ``open`` — middle click opens the item under the pointer.
    Parent folder remains Alt+Up (separate from history, Nautilus-style).
    """
    if int(button) == _GDK_BUTTON_BACK:
        return "history-back"
    if int(button) == _GDK_BUTTON_FORWARD:
        return "history-forward"
    if int(button) == int(Gdk.BUTTON_MIDDLE):
        return "open"
    return None


@dataclass(frozen=True)
class BrowseLocation:
    """One in-memory browse position (section + remote path + crumb trail)."""

    section: str
    path: str
    crumbs: tuple[tuple[str, str], ...]

    def crumb_list(self) -> list[tuple[str, str]]:
        return list(self.crumbs)


class NavigationHistory:
    """Session-only back/forward stacks for folder browsing (never persisted)."""

    def __init__(self, max_entries: int = _NAV_HISTORY_MAX) -> None:
        self._back: list[BrowseLocation] = []
        self._forward: list[BrowseLocation] = []
        self._max = max(1, int(max_entries))

    def can_go_back(self) -> bool:
        return bool(self._back)

    def can_go_forward(self) -> bool:
        return bool(self._forward)

    def record_navigation(self, previous: BrowseLocation) -> None:
        """User left *previous*; push it onto back and clear forward (browser semantics)."""
        self._back.append(previous)
        if len(self._back) > self._max:
            del self._back[: len(self._back) - self._max]
        self._forward.clear()

    def go_back(self, current: BrowseLocation) -> BrowseLocation | None:
        if not self._back:
            return None
        self._forward.append(current)
        if len(self._forward) > self._max:
            del self._forward[: len(self._forward) - self._max]
        return self._back.pop()

    def go_forward(self, current: BrowseLocation) -> BrowseLocation | None:
        if not self._forward:
            return None
        self._back.append(current)
        if len(self._back) > self._max:
            del self._back[: len(self._back) - self._max]
        return self._forward.pop()


def context_click_selection_action(*, already_selected: bool, ctrl_held: bool) -> str:
    """How to update MultiSelection before showing a file context menu.

    Returns ``keep`` when the clicked row is already selected (preserve multi-select),
    ``additive`` when Ctrl is held (add the clicked row), or ``exclusive`` (sole
    selection on the clicked row).
    """
    if ctrl_held:
        return "additive"
    if already_selected:
        return "keep"
    return "exclusive"


def is_movable_item(kind: str, path: str, section: str) -> bool:
    """True when Move can run proton-drive filesystem move on this listing row."""
    if kind in _NON_MOVABLE_KINDS:
        return False
    if section == "/trash" or path.startswith("/trash"):
        return False
    if path in _UNSHAREABLE_ROOTS:
        return False
    return True


def dest_is_inside_source(dest: str, source: str) -> bool:
    """True when dest is the source path or a child of it (illegal move target)."""
    if dest == source:
        return True
    prefix = source.rstrip("/") + "/"
    return dest.startswith(prefix)


def crumbs_after_navigate(
    crumbs: list[tuple[str, str]], index: int
) -> list[tuple[str, str]] | None:
    """Return crumb trail truncated to *index* (inclusive), or None if no-op."""
    if index < 0 or index >= len(crumbs):
        return None
    if index == len(crumbs) - 1:
        return None
    return crumbs[: index + 1]


def normalize_view_mode(value: object) -> str:
    """Return ``list`` or ``grid`` for the file browser view preference."""
    return "grid" if str(value or "").strip().lower() == "grid" else "list"


_LIST_SORT_COLUMNS = ("name", "modified", "size")
_FOLDER_LIKE_KINDS = frozenset({"folder", "album", "day"})


def normalize_list_sort_column(value: object) -> str:
    """Return ``name``, ``modified``, or ``size`` for client-side listing sort."""
    key = str(value or "").strip().lower()
    return key if key in _LIST_SORT_COLUMNS else "name"


def normalize_list_sort_direction(value: object) -> str:
    """Return ``asc`` or ``desc`` for listing sort direction."""
    raw = str(value or "").strip().lower()
    if raw in ("desc", "descending", "down", "gtk_sort_descending", "1"):
        return "desc"
    return "asc"


def compare_listing_items(
    *,
    a_kind: str,
    a_name: str,
    a_modified: str,
    a_size: int | None,
    b_kind: str,
    b_name: str,
    b_modified: str,
    b_size: int | None,
    column: str,
) -> int:
    """Compare two listing rows for client-side sort (folders/albums/days first)."""
    a_folder = 0 if (a_kind or "").lower() in _FOLDER_LIKE_KINDS else 1
    b_folder = 0 if (b_kind or "").lower() in _FOLDER_LIKE_KINDS else 1
    if a_folder != b_folder:
        return a_folder - b_folder
    key = normalize_list_sort_column(column)
    if key == "modified":
        a_mod = (a_modified or "").strip()
        b_mod = (b_modified or "").strip()
        if a_mod != b_mod:
            # Empty timestamps sort after real values.
            if not a_mod:
                return 1
            if not b_mod:
                return -1
            return -1 if a_mod < b_mod else 1
    elif key == "size":
        a_sz = -1 if a_size is None else int(a_size)
        b_sz = -1 if b_size is None else int(b_size)
        if a_sz != b_sz:
            return -1 if a_sz < b_sz else 1
    a_nm = (a_name or "").casefold()
    b_nm = (b_name or "").casefold()
    if a_nm != b_nm:
        return -1 if a_nm < b_nm else 1
    return 0


def transfer_strip_label(
    queue_message: str,
    *,
    progress: TransferProgress | None = None,
    active_count: int = 0,
) -> str:
    """Short queue summary for the sidebar strip — never mirrors filename/percent.

    Single active job: empty (file line + bar own the detail). Multi-job: keep the
    short queue_message only (e.g. ``2 running``). ``progress`` is accepted for
    call-site compatibility but intentionally unused so percent is not duplicated.
    """
    del progress  # file line / bar own percent; do not echo status_text here
    if active_count <= 1:
        return ""
    return (queue_message or "").strip()


_TRANSFER_NAME_MAX = 22


def truncate_transfer_filename(name: str, max_len: int = _TRANSFER_NAME_MAX) -> str:
    """Shorten a transfer basename to about 20–25 chars; keep extension when possible."""
    text = (name or "").strip()
    if not text or len(text) <= max_len:
        return text
    stem, dot, ext = text.rpartition(".")
    if dot and ext and stem and len(ext) <= 8 and ("/" not in ext) and ("\\" not in ext):
        suffix = f".{ext}"
        budget = max_len - len(suffix) - 1
        if budget >= 4:
            return f"{stem[:budget]}…{suffix}"
    return f"{text[: max_len - 1]}…"


def transfer_progress_bar_caption(
    progress: TransferProgress,
    *,
    active_count: int = 1,
    pending_count: int = 0,
) -> tuple[str | None, float | None]:
    """Return ``(file_line, fraction)`` for the sidebar file line + progress bar.

    One friendly percent style (``0.0%``). Queue counts stay on the summary label,
    not on this line. ``fraction`` is 0..1 when percent is known, 1.0 for a summary
    tick, or None when the bar should stay at idle/hidden.
    """
    del active_count  # summary label owns "N running"
    if progress.percent is not None:
        fraction = max(0.0, min(1.0, progress.percent / 100.0))
        label = f"{progress.percent:.1f}%"
        if progress.name:
            label = f"{truncate_transfer_filename(progress.name)} — {label}"
        if progress.size_label:
            label = f"{label} ({progress.size_label})"
        return label, fraction
    if progress.summary:
        summary = progress.summary
        if pending_count:
            summary = _("{label} · {count} queued").format(label=summary, count=pending_count)
        return summary, 1.0
    return None, None


_DEFAULT_WINDOW_WIDTH = 1180
_DEFAULT_WINDOW_HEIGHT = 760
_SECTION_ROOTS = ("/my-files", "/photos", "/shared-with-me", "/trash")


def section_for_path(path: str) -> str:
    """Map a remote Drive path to its sidebar section root."""
    p = str(path or "").strip() or "/my-files"
    if p == "/photos" or p.startswith("/photos/") or p.startswith("/albums"):
        return "/photos"
    if p == "/shared-with-me" or p.startswith("/shared-with-me/"):
        return "/shared-with-me"
    if p == "/trash" or p.startswith("/trash/"):
        return "/trash"
    if p == "/my-files" or p.startswith("/my-files/"):
        return "/my-files"
    return "/my-files"


def normalize_last_path(value: object) -> str:
    """Return a usable remote path, or ``/my-files`` when the value is unknown."""
    path = str(value or "").strip()
    if not path.startswith("/"):
        return "/my-files"
    while path.endswith("/") and path != "/":
        path = path[:-1]
    if path in _SECTION_ROOTS:
        return path
    for prefix in ("/my-files/", "/photos/", "/shared-with-me/", "/trash/", "/albums/"):
        if path.startswith(prefix) and len(path) > len(prefix):
            return path
    if path == "/albums":
        return "/photos"
    return "/my-files"


def normalize_window_width(value: object) -> int:
    try:
        width = int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return _DEFAULT_WINDOW_WIDTH
    if width <= 0:
        return _DEFAULT_WINDOW_WIDTH
    return max(400, min(width, 10000))


def normalize_window_height(value: object) -> int:
    try:
        height = int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return _DEFAULT_WINDOW_HEIGHT
    if height <= 0:
        return _DEFAULT_WINDOW_HEIGHT
    return max(300, min(height, 10000))


def _split_escaped_segments(rest: str) -> list[str]:
    """Split a path remainder on unescaped ``/`` into unescaped segment names."""
    segments: list[str] = []
    buf: list[str] = []
    i = 0
    while i < len(rest):
        ch = rest[i]
        if ch == "\\" and i + 1 < len(rest):
            buf.append(rest[i + 1])
            i += 2
            continue
        if ch == "/":
            segments.append("".join(buf))
            buf = []
            i += 1
            continue
        buf.append(ch)
        i += 1
    segments.append("".join(buf))
    return [seg for seg in segments if seg]


def crumbs_for_path(path: str) -> list[tuple[str, str]]:
    """Build breadcrumb ``(label, path)`` pairs for a remote Drive path."""
    path = normalize_last_path(path)
    section = section_for_path(path)
    labels = {root: name for name, root, _icon in _sections()}
    root_label = labels.get(section, section)
    if path.startswith("/albums/"):
        segs = _split_escaped_segments(path[len("/albums/") :])
        display = segs[-1] if segs else path.rsplit("/", 1)[-1]
        return [(root_label, "/photos"), (display, path)]
    if path == section:
        return [(root_label, section)]
    if not path.startswith(section + "/"):
        return [(root_label, section)]
    rest = path[len(section) + 1 :]
    segs = _split_escaped_segments(rest)
    crumbs: list[tuple[str, str]] = [(root_label, section)]
    acc = section
    for seg in segs:
        acc = join_path(acc, seg)
        day = _photos_day(acc) if section == "/photos" else None
        label = _format_day(day) if day else seg
        crumbs.append((label, acc))
    return crumbs


# Themed icons for list/grid rows. Official CLI 0.9.x exposes ``mediaType`` on
# listings but has no thumbnail/preview download command — pixel thumbs would
# require full ``filesystem download`` / ``photo download`` per row (opsec:
# bandwidth + temp plaintext). Prefer these MIME/extension icons until Proton
# ships a CLI-native preview.
_EXT_ICONS: dict[str, str] = {
    ".7z": "package-x-generic",
    ".aac": "audio-x-generic",
    ".ai": "image-x-generic",
    ".apk": "package-x-generic",
    ".appimage": "application-x-iso9660-appimage",
    ".avi": "video-x-generic",
    ".avif": "image-x-generic",
    ".bash": "text-x-script",
    ".bmp": "image-x-generic",
    ".bz2": "package-x-generic",
    ".c": "text-x-generic",
    ".cpp": "text-x-generic",
    ".css": "text-css",
    ".csv": "text-csv",
    ".deb": "package-x-generic",
    ".dmg": "media-optical",
    ".doc": "x-office-document",
    ".docx": "x-office-document",
    ".epub": "application-epub+zip",
    ".flac": "audio-x-generic",
    ".flv": "video-x-generic",
    ".gif": "image-x-generic",
    ".go": "text-x-generic",
    ".gz": "package-x-generic",
    ".heic": "image-x-generic",
    ".heif": "image-x-generic",
    ".htm": "text-html",
    ".html": "text-html",
    ".ico": "image-x-generic",
    ".img": "media-optical",
    ".iso": "media-optical",
    ".java": "text-x-generic",
    ".jpeg": "image-x-generic",
    ".jpg": "image-x-generic",
    ".js": "text-x-script",
    ".json": "text-x-generic",
    ".m4a": "audio-x-generic",
    ".m4v": "video-x-generic",
    ".md": "text-x-generic",
    ".mkv": "video-x-generic",
    ".mobi": "application-epub+zip",
    ".mov": "video-x-generic",
    ".mp3": "audio-x-generic",
    ".mp4": "video-x-generic",
    ".odg": "x-office-drawing",
    ".odp": "x-office-presentation",
    ".ods": "x-office-spreadsheet",
    ".odt": "x-office-document",
    ".ogg": "audio-x-generic",
    ".opus": "audio-x-generic",
    ".otf": "font-x-generic",
    ".pdf": "application-pdf",
    ".png": "image-x-generic",
    ".ppt": "x-office-presentation",
    ".pptx": "x-office-presentation",
    ".psd": "image-x-generic",
    ".py": "text-x-python",
    ".rar": "package-x-generic",
    ".rpm": "package-x-generic",
    ".rs": "text-x-generic",
    ".rtf": "x-office-document",
    ".sh": "text-x-script",
    ".sql": "text-x-generic",
    ".svg": "image-x-generic",
    ".tar": "package-x-generic",
    ".tgz": "package-x-generic",
    ".tif": "image-x-generic",
    ".tiff": "image-x-generic",
    ".torrent": "network-workgroup",
    ".ts": "text-x-script",
    ".ttf": "font-x-generic",
    ".txt": "text-x-generic",
    ".wav": "audio-x-generic",
    ".webm": "video-x-generic",
    ".webp": "image-x-generic",
    ".woff": "font-x-generic",
    ".woff2": "font-x-generic",
    ".xls": "x-office-spreadsheet",
    ".xlsx": "x-office-spreadsheet",
    ".xml": "text-xml",
    ".xz": "package-x-generic",
    ".yaml": "text-x-generic",
    ".yml": "text-x-generic",
    ".zip": "package-x-generic",
    ".zst": "package-x-generic",
}

_MIME_ICONS: dict[str, str] = {
    "application/pdf": "application-pdf",
    "application/zip": "package-x-generic",
    "application/x-7z-compressed": "package-x-generic",
    "application/x-rar-compressed": "package-x-generic",
    "application/vnd.rar": "package-x-generic",
    "application/gzip": "package-x-generic",
    "application/x-tar": "package-x-generic",
    "application/x-bzip2": "package-x-generic",
    "application/x-xz": "package-x-generic",
    "application/zstd": "package-x-generic",
    "application/epub+zip": "application-epub+zip",
    "application/x-iso9660-image": "media-optical",
    "application/x-cd-image": "media-optical",
    "application/x-apple-diskimage": "media-optical",
    "application/vnd.android.package-archive": "package-x-generic",
    "application/vnd.debian.binary-package": "package-x-generic",
    "application/x-rpm": "package-x-generic",
    "application/x-bittorrent": "network-workgroup",
    "application/font-sfnt": "font-x-generic",
    "application/font-woff": "font-x-generic",
    "font/ttf": "font-x-generic",
    "font/otf": "font-x-generic",
    "font/woff": "font-x-generic",
    "font/woff2": "font-x-generic",
    "application/json": "text-x-generic",
    "application/xml": "text-xml",
    "text/csv": "text-csv",
    "text/html": "text-html",
    "text/css": "text-css",
    "text/javascript": "text-x-script",
    "text/x-python": "text-x-python",
    "text/x-shellscript": "text-x-script",
    "application/javascript": "text-x-script",
    "application/typescript": "text-x-script",
    "application/x-python": "text-x-python",
    "application/x-shellscript": "text-x-script",
    "application/msword": "x-office-document",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "x-office-document",
    "application/vnd.oasis.opendocument.text": "x-office-document",
    "application/vnd.ms-excel": "x-office-spreadsheet",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": "x-office-spreadsheet",
    "application/vnd.oasis.opendocument.spreadsheet": "x-office-spreadsheet",
    "application/vnd.ms-powerpoint": "x-office-presentation",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": "x-office-presentation",
    "application/vnd.oasis.opendocument.presentation": "x-office-presentation",
    "application/vnd.oasis.opendocument.graphics": "x-office-drawing",
}


def file_type_icon(*, kind: str, name: str = "", media_type: str = "") -> str:
    """Pick a themed icon for list/grid from kind, ``mediaType``, or extension.

    Folders always use the folder icon (no invented cover/preview). Pixel image
    thumbnails are intentionally not generated: CLI 0.9.x has no preview API.
    """
    kind_l = (kind or "").lower()
    if kind_l == "folder":
        return "folder"
    if kind_l == "uploading":
        return "emblem-synchronizing-symbolic"
    if kind_l == "invitation":
        return "mail-unread-symbolic"
    if kind_l in ("day", "album"):
        return "folder-pictures"
    if kind_l == "photo":
        media = (media_type or "").lower()
        if media.startswith("video"):
            return "video-x-generic"
        return "image-x-generic"

    mime = (media_type or "").strip().lower()
    if mime:
        if mime in _MIME_ICONS:
            return _MIME_ICONS[mime]
        if mime.startswith("image/"):
            return "image-x-generic"
        if mime.startswith("video/"):
            return "video-x-generic"
        if mime.startswith("audio/"):
            return "audio-x-generic"
        if mime.startswith("font/"):
            return "font-x-generic"
        if mime.startswith("text/"):
            if "html" in mime:
                return "text-html"
            if "python" in mime:
                return "text-x-python"
            if "shell" in mime or mime.endswith("/x-sh"):
                return "text-x-script"
            return "text-x-generic"
        if any(token in mime for token in ("zip", "compressed", "archive", "tar", "gzip", "bzip", "xz", "zstd")):
            return "package-x-generic"
        if "spreadsheet" in mime or "excel" in mime:
            return "x-office-spreadsheet"
        if "presentation" in mime or "powerpoint" in mime:
            return "x-office-presentation"
        if "wordprocessing" in mime or "msword" in mime or "opendocument.text" in mime:
            return "x-office-document"
        if "opendocument.graphics" in mime or "drawing" in mime:
            return "x-office-drawing"
        if "epub" in mime:
            return "application-epub+zip"
        if "iso9660" in mime or "cd-image" in mime or "diskimage" in mime:
            return "media-optical"
        if "bittorrent" in mime:
            return "network-workgroup"

    ext = Path(name or "").suffix.lower()
    if ext in _EXT_ICONS:
        return _EXT_ICONS[ext]

    if name:
        guessed, _uncertain = Gio.content_type_guess(name, None)
        if guessed:
            mapped = _MIME_ICONS.get(guessed.lower())
            if mapped:
                return mapped
            if guessed.startswith("image/"):
                return "image-x-generic"
            if guessed.startswith("video/"):
                return "video-x-generic"
            if guessed.startswith("audio/"):
                return "audio-x-generic"
            if guessed.startswith("font/"):
                return "font-x-generic"
            gicon = Gio.content_type_get_icon(guessed)
            if isinstance(gicon, Gio.ThemedIcon):
                for candidate in gicon.get_names():
                    if candidate:
                        return candidate
    return "text-x-generic"


def _css_path() -> str:
    return str(Path(__file__).resolve().parent.parent / "data" / "style.css")


class DriveItem(GObject.GObject):
    def __init__(self, node: dict, path: str) -> None:
        super().__init__()
        self.node = node
        self.path = path
        self.name = node_name(node)
        self.kind = str(node.get("type") or "unknown")
        self.modified = str(node.get("modificationTime") or "")
        self.size = node_size(node)
        self.shared = bool(node.get("isShared") or node.get("isSharedByUrl"))


def _format_when(iso: str) -> str:
    if not iso:
        return "—"
    try:
        when = dt.datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone()
        return when.strftime("%b %d, %Y %H:%M")
    except ValueError:
        return iso


def format_item_type(kind: str) -> str:
    """Human label for a listing node type from the official CLI."""
    key = (kind or "").strip().lower()
    labels = {
        "file": _("File"),
        "folder": _("Folder"),
        "photo": _("Photo"),
        "album": _("Album"),
        "day": _("Day"),
        "invitation": _("Invitation"),
        "uploading": _("Uploading"),
    }
    if key in labels:
        return labels[key]
    if key:
        return key.replace("-", " ").title()
    return _("Unknown")


def format_share_status(*, is_shared: bool = False, is_shared_by_url: bool = False) -> str:
    """Share status from listing ``isShared`` / ``isSharedByUrl`` flags."""
    if is_shared and is_shared_by_url:
        return _("Shared (people and link)")
    if is_shared:
        return _("Shared")
    if is_shared_by_url:
        return _("Shared via link")
    return _("Not shared")


def item_property_rows(
    *,
    name: str,
    kind: str,
    size: int | None,
    modified: str,
    path: str,
    is_shared: bool = False,
    is_shared_by_url: bool = False,
) -> list[tuple[str, str]]:
    """Read-only Properties fields from listing data (no invented metadata)."""
    return [
        (_("Name"), name or "—"),
        (_("Type"), format_item_type(kind)),
        (_("Size"), format_size(size)),
        (_("Modified"), _format_when(modified)),
        (
            _("Share status"),
            format_share_status(is_shared=is_shared, is_shared_by_url=is_shared_by_url),
        ),
        (_("Full path"), path or "—"),
    ]


def _format_day(iso_date: str) -> str:
    try:
        return dt.datetime.strptime(iso_date, "%Y-%m-%d").strftime("%b %d, %Y")
    except ValueError:
        return iso_date


def _photos_day(path: str) -> str | None:
    prefix = "/photos/"
    if not path.startswith(prefix):
        return None
    day = path[len(prefix) :]
    if len(day) == 10 and day[4] == "-" and day[7] == "-":
        return day
    return None


def _photos_album_path(path: str) -> str | None:
    prefix = "/albums/"
    if path.startswith(prefix) and path != prefix:
        return path
    return None


class DriveWindow(Adw.ApplicationWindow):
    def __init__(self, app: Adw.Application) -> None:
        super().__init__(application=app, title=_("Proton Drive"))
        cfg = load_config()
        width = normalize_window_width(cfg.get("window_width"))
        height = normalize_window_height(cfg.get("window_height"))
        self.set_default_size(width, height)
        if bool(cfg.get("window_maximized")):
            self.maximize()
        self.cli = ProtonDriveCli()
        restored = normalize_last_path(cfg.get("last_path"))
        self.section = section_for_path(restored)
        self.current_path = restored
        self.crumbs: list[tuple[str, str]] = crumbs_for_path(restored)
        self._nav_history = NavigationHistory()
        self._pending_path_restore = self.current_path != self.section
        self.busy = False
        self.email = ""
        self.store = Gio.ListStore.new(DriveItem)
        self._search_query = ""
        self._listing_status_extra = ""
        self._timeline_cache: list | None = None
        self._transfer_fatal = False
        self._last_download_folder: str | None = None
        self._drag_out_staging: Path | None = None
        self._drag_out_ready_key: tuple[str, ...] | None = None
        self._drag_out_pending_key: tuple[str, ...] | None = None
        self._drag_out_gesture_active = False
        self._deep_search_cancel: threading.Event | None = None
        self._deep_search_active = False
        self._deep_search_hits: list[DeepSearchHit] = []
        self._window_persist_source = 0
        # parent remote path → basenames still uploading (real queue state)
        self._upload_pending: dict[str, set[str]] = {}
        self._view_mode = normalize_view_mode(cfg.get("view_mode"))
        self.set_icon_name(APP_ICON_NAME)
        self._init_transfer_queue()
        self._build()
        self.connect("notify::default-width", self._schedule_persist_window)
        self.connect("notify::default-height", self._schedule_persist_window)
        self.connect("notify::maximized", self._schedule_persist_window)
        self.reload()

    def _init_transfer_queue(self) -> None:
        max_conc = normalize_transfer_max_concurrency(load_config().get("transfer_max_concurrency"))
        self.transfers = TransferQueue(
            cancel_cli=self.cli.cancel_transfer,
            max_concurrency=max_conc,
            on_started=lambda job, snap: GLib.idle_add(self._on_transfer_started, job, snap),
            on_progress=lambda progress, snap: GLib.idle_add(self._apply_transfer_progress, progress, snap),
            on_finished=lambda job, result, snap: GLib.idle_add(self._on_transfer_finished, job, result, snap),
            on_error=lambda job, exc, snap: GLib.idle_add(self._on_transfer_error, job, exc, snap),
            on_idle=lambda: GLib.idle_add(self._on_transfers_idle),
            on_changed=lambda snap: GLib.idle_add(self._on_transfer_queue_changed, snap),
        )

    def _build(self) -> None:
        self.toasts = Adw.ToastOverlay()
        self.set_content(self.toasts)

        split = Adw.NavigationSplitView(min_sidebar_width=240, max_sidebar_width=320)
        self.toasts.set_child(split)

        sidebar_page = Adw.NavigationPage(title=_("Proton Drive"))
        sidebar_toolbar = Adw.ToolbarView()
        sidebar_page.set_child(sidebar_toolbar)
        side_header = Adw.HeaderBar()
        title = Adw.WindowTitle(title=_("Proton Drive"), subtitle=_("Linux · official CLI"))
        side_header.set_title_widget(title)
        sidebar_toolbar.add_top_bar(side_header)

        side_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.side_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE, css_classes=["navigation-sidebar"])
        self.side_list.connect("row-activated", self._on_section)
        for label, path, icon in _sections():
            row = Gtk.ListBoxRow()
            row.path = path  # type: ignore[attr-defined]
            box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10, margin_start=12, margin_end=12, margin_top=10, margin_bottom=10)
            box.append(Gtk.Image.new_from_icon_name(icon))
            box.append(Gtk.Label(label=label, xalign=0, hexpand=True))
            row.set_child(box)
            self.side_list.append(row)
        section_paths = [p for _n, p, _i in _sections()]
        try:
            side_index = section_paths.index(self.section)
        except ValueError:
            side_index = 0
        self.side_list.select_row(self.side_list.get_row_at_index(side_index))
        side_box.append(self.side_list)
        side_box.append(Gtk.Separator())
        self.account_label = Gtk.Label(
            label=_("Checking session…"),
            xalign=0,
            wrap=True,
            margin_start=16,
            margin_end=16,
            margin_top=12,
            margin_bottom=4,
            css_classes=["dim-label"],
        )
        side_box.append(self.account_label)
        self.version_label = Gtk.Label(
            label="",
            xalign=0,
            wrap=True,
            margin_start=16,
            margin_end=16,
            margin_bottom=8,
            css_classes=["dim-label"],
        )
        side_box.append(self.version_label)
        self.sync_label = Gtk.Label(
            label=format_status_line(),
            xalign=0,
            wrap=True,
            margin_start=16,
            margin_end=16,
            margin_bottom=8,
            css_classes=["dim-label"],
        )
        side_box.append(self.sync_label)
        sidebar_toolbar.set_content(side_box)

        # Transfer progress lives at the bottom of the left sidebar (under Account /
        # CLI / always-on status) so the main file list is not covered by a strip.
        # Stack: short summary → filename+pct → ProgressBar → compact Cancel/Clear.
        self.transfer_bar = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=4,
            margin_start=8,
            margin_end=8,
            margin_top=4,
            margin_bottom=8,
            visible=False,
            css_classes=["transfer-strip", "sidebar-transfer"],
        )
        self.transfer_label = Gtk.Label(
            xalign=0,
            hexpand=True,
            ellipsize=Pango.EllipsizeMode.END,
            max_width_chars=28,
            visible=False,
            css_classes=["dim-label"],
        )
        self.transfer_file_label = Gtk.Label(
            xalign=0,
            hexpand=True,
            ellipsize=Pango.EllipsizeMode.END,
            max_width_chars=28,
            visible=False,
        )
        self.progress_bar = Gtk.ProgressBar(show_text=False, hexpand=True, visible=False)
        transfer_actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        self.cancel_transfer_btn = Gtk.Button(label=_("Cancel"), visible=False, hexpand=True)
        self.cancel_transfer_btn.set_tooltip_text(_("Cancel transfer"))
        self.cancel_transfer_btn.add_css_class("sidebar-transfer-btn")
        self.cancel_transfer_btn.connect("clicked", self._cancel_active_transfer)
        self.clear_queue_btn = Gtk.Button(label=_("Clear"), visible=False, hexpand=True)
        self.clear_queue_btn.set_tooltip_text(_("Clear queue"))
        self.clear_queue_btn.add_css_class("sidebar-transfer-btn")
        self.clear_queue_btn.connect("clicked", self._clear_transfer_queue)
        transfer_actions.append(self.cancel_transfer_btn)
        transfer_actions.append(self.clear_queue_btn)
        self.transfer_bar.append(self.transfer_label)
        self.transfer_bar.append(self.transfer_file_label)
        self.transfer_bar.append(self.progress_bar)
        self.transfer_bar.append(transfer_actions)
        sidebar_toolbar.add_bottom_bar(self.transfer_bar)
        split.set_sidebar(sidebar_page)

        content_page = Adw.NavigationPage(title=_("Files"))
        content_toolbar = Adw.ToolbarView()
        content_page.set_child(content_toolbar)
        header = Adw.HeaderBar()
        self.breadcrumb_box = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=2,
            halign=Gtk.Align.CENTER,
            valign=Gtk.Align.CENTER,
        )
        self.breadcrumb_box.set_tooltip_text("/my-files")
        header.set_title_widget(self.breadcrumb_box)
        self._rebuild_breadcrumbs()

        self.back_btn = Gtk.Button(
            icon_name="go-previous-symbolic",
            tooltip_text=_("Back (Alt+Left)"),
        )
        self.back_btn.connect("clicked", lambda *_: self._history_back())
        self.back_btn.set_sensitive(False)
        header.pack_start(self.back_btn)

        self.search_btn = Gtk.ToggleButton(
            icon_name="system-search-symbolic",
            tooltip_text=_("Search / filter (Ctrl+F)"),
        )
        header.pack_start(self.search_btn)

        self.view_btn = Gtk.Button()
        self.view_btn.connect("clicked", self._toggle_view_mode)
        header.pack_start(self.view_btn)

        menu_btn = Gtk.MenuButton(icon_name="open-menu-symbolic", tooltip_text=_("Menu"), primary=True)
        application = self.get_application()
        if isinstance(application, DriveApp):
            menu_btn.set_menu_model(application.app_menu)
        header.pack_end(menu_btn)

        # Essentials only — rename/copy/move/share/open/trash live on right-click.
        self.trash_btn: Gtk.Button | None = None
        self.delete_permanently_btn: Gtk.Button | None = None
        self.empty_trash_btn: Gtk.Button | None = None
        self.new_folder_btn: Gtk.Button | None = None
        self.copy_btn: Gtk.Button | None = None
        for icon, tip, handler, key in (
            ("folder-new-symbolic", _("New folder (Ctrl+Shift+N)"), self._new_folder, "new_folder_btn"),
            ("folder-upload-symbolic", _("Upload (Ctrl+U)"), self._upload, None),
            (
                "folder-download-symbolic",
                _("{tip} (Ctrl+Shift+S)").format(tip=download_action_tooltip()),
                self._download,
                None,
            ),
            ("edit-delete-symbolic", _("Delete permanently"), self._delete_permanently, "delete_permanently_btn"),
            ("user-trash-full-symbolic", _("Empty trash"), self._empty_trash, "empty_trash_btn"),
            ("view-refresh-symbolic", _("Refresh (F5)"), lambda *_: self.reload(), None),
        ):
            btn = Gtk.Button(icon_name=icon, tooltip_text=tip)
            btn.connect("clicked", handler)
            header.pack_end(btn)
            if key:
                setattr(self, key, btn)
        if self.delete_permanently_btn is not None:
            self.delete_permanently_btn.set_visible(False)
        if self.empty_trash_btn is not None:
            self.empty_trash_btn.set_visible(False)

        self.login_btn = Gtk.Button(label=_("Sign in"), css_classes=["suggested-action"], visible=False)
        self.login_btn.connect("clicked", self._login)
        header.pack_end(self.login_btn)

        content_toolbar.add_top_bar(header)

        search_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, hexpand=True)
        search_row.add_css_class("search-chrome")
        self.search_entry = Gtk.SearchEntry(
            placeholder_text=_("Filter this folder, or deep-search the tree…"),
            hexpand=True,
        )
        self.search_entry.connect("search-changed", self._on_search_changed)
        self.search_entry.connect("activate", self._on_search_activate)
        self.search_entry.connect("stop-search", self._on_stop_search)
        scope_labels = [
            _("This folder (filter)"),
            _("Deep: this folder"),
            _("Deep: My files"),
            _("Deep: Shared with me"),
        ]
        self._search_scope_ids = [
            DEEP_SEARCH_SCOPE_FILTER,
            DEEP_SEARCH_SCOPE_CURRENT,
            DEEP_SEARCH_SCOPE_MY_FILES,
            DEEP_SEARCH_SCOPE_SHARED,
        ]
        self.search_scope = Gtk.DropDown.new_from_strings(scope_labels)
        self.search_scope.set_tooltip_text(
            _(
                "Filter only lists the current folder. Deep search walks folders with "
                "official proton-drive filesystem list (name match only — slow; cancel anytime)."
            )
        )
        self.search_scope.set_selected(0)
        self.deep_search_btn = Gtk.Button(
            icon_name="edit-find-symbolic",
            tooltip_text=_("Run deep search (Enter)"),
        )
        self.deep_search_btn.connect("clicked", self._on_search_activate)
        self.deep_search_cancel_btn = Gtk.Button(
            icon_name="process-stop-symbolic",
            tooltip_text=_("Cancel deep search"),
            visible=False,
        )
        self.deep_search_cancel_btn.connect("clicked", self._cancel_deep_search)
        search_row.append(self.search_scope)
        search_row.append(self.search_entry)
        search_row.append(self.deep_search_btn)
        search_row.append(self.deep_search_cancel_btn)
        self.search_bar = Gtk.SearchBar(show_close_button=True)
        self.search_bar.set_child(search_row)
        self.search_bar.connect_entry(self.search_entry)
        self.search_bar.bind_property(
            "search-mode-enabled",
            self.search_btn,
            "active",
            GObject.BindingFlags.BIDIRECTIONAL,
        )
        content_toolbar.add_top_bar(self.search_bar)

        # Window footer: listing item count only (transfers use the sidebar strip).
        self.status = Gtk.Label(
            xalign=0,
            margin_start=16,
            margin_end=16,
            margin_top=6,
            margin_bottom=6,
            css_classes=["dim-label", "status-glass"],
        )
        content_toolbar.add_bottom_bar(self.status)

        self.stack = Gtk.Stack()
        self.spinner = Gtk.Spinner()
        loading = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, valign=Gtk.Align.CENTER, halign=Gtk.Align.CENTER, spacing=12)
        loading.append(self.spinner)
        self.busy_label = Gtk.Label(label=_("Loading Proton Drive…"))
        loading.append(self.busy_label)
        self.stack.add_named(loading, "loading")

        self.empty = Adw.StatusPage(
            icon_name="folder-symbolic",
            title=_("This folder is empty"),
            description=_("Upload files with the official Proton Drive CLI session on this machine."),
        )
        self.stack.add_named(self.empty, "empty")

        self.error_page = Adw.StatusPage(icon_name="dialog-error-symbolic", title=_("Could not load Drive"))
        signin = Gtk.Button(label=_("Sign in with Proton"), css_classes=["suggested-action", "pill"], halign=Gtk.Align.CENTER)
        signin.connect("clicked", self._login)
        self.error_page.set_child(signin)
        self.stack.add_named(self.error_page, "error")

        scrolled = Gtk.ScrolledWindow(hexpand=True, vexpand=True)
        self.files_scrolled = scrolled
        self.name_filter = Gtk.CustomFilter.new(self._filter_item)
        self.filtered_store = Gtk.FilterListModel(model=self.store, filter=self.name_filter)
        self.sorted_store = Gtk.SortListModel(model=self.filtered_store)
        self.selection = Gtk.MultiSelection.new(self.sorted_store)
        self.column = Gtk.ColumnView(show_column_separators=False, show_row_separators=True, enable_rubberband=True)
        self.column.connect("activate", self._on_activate)
        grid_factory = Gtk.SignalListItemFactory()
        grid_factory.connect("setup", self._grid_setup)
        grid_factory.connect("bind", self._grid_bind)
        self.grid = Gtk.GridView(
            factory=grid_factory,
            max_columns=12,
            min_columns=1,
            single_click_activate=False,
            enable_rubberband=True,
        )
        self.grid.connect("activate", self._on_activate)
        for view in (self.column, self.grid):
            keys = Gtk.EventControllerKey()
            keys.connect("key-pressed", self._on_key)
            view.add_controller(keys)
            right_click = Gtk.GestureClick(button=Gdk.BUTTON_SECONDARY)
            right_click.connect("pressed", self._on_item_context)
            view.add_controller(right_click)
            middle_click = Gtk.GestureClick(button=Gdk.BUTTON_MIDDLE)
            middle_click.connect("pressed", self._on_middle_click)
            view.add_controller(middle_click)
            back_click = Gtk.GestureClick(button=_GDK_BUTTON_BACK)
            back_click.connect("pressed", self._on_mouse_back)
            view.add_controller(back_click)
            forward_click = Gtk.GestureClick(button=_GDK_BUTTON_FORWARD)
            forward_click.connect("pressed", self._on_mouse_forward)
            view.add_controller(forward_click)
            # Nautilus-style: rubberband steals button1 from DragSource. Disable it
            # while pressing a row/cell so opt-in drag-out can claim the sequence.
            item_press = Gtk.GestureClick(button=Gdk.BUTTON_PRIMARY)
            item_press.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
            item_press.connect("pressed", self._on_files_item_pressed)
            item_press.connect("released", self._on_files_item_released)
            item_press.connect("cancel", self._on_files_item_gesture_cancel)
            view.add_controller(item_press)
            drag = Gtk.DragSource.new()
            drag.set_actions(Gdk.DragAction.COPY)
            drag.connect("prepare", self._on_drag_out_prepare)
            drag.connect("drag-begin", self._on_drag_out_begin)
            drag.connect("drag-end", self._on_drag_out_end)
            view.add_controller(drag)
        # Window-level Back/Forward mouse buttons when focus is outside the file list.
        win_back = Gtk.GestureClick(button=_GDK_BUTTON_BACK)
        win_back.connect("pressed", self._on_mouse_back)
        self.add_controller(win_back)
        win_forward = Gtk.GestureClick(button=_GDK_BUTTON_FORWARD)
        win_forward.connect("pressed", self._on_mouse_forward)
        self.add_controller(win_forward)
        self._item_popover: Gtk.Popover | None = None
        self._sort_columns: dict[str, Gtk.ColumnViewColumn] = {}
        self._list_sort_persist_source = 0
        self._add_sortable_column(
            "name",
            _("Name"),
            self._name_setup,
            self._name_bind,
            expand=True,
        )
        self._add_sortable_column(
            "modified",
            _("Modified"),
            self._label_setup,
            self._modified_bind,
            width=170,
        )
        self._add_sortable_column(
            "size",
            _("Size"),
            self._label_setup,
            self._size_bind,
            width=110,
        )
        self.sorted_store.set_sorter(self.column.get_sorter())
        self.column.get_sorter().connect("changed", self._on_list_sort_changed)
        self._restore_list_sort()
        self._apply_view_mode(self._view_mode, persist=False)
        self.stack.add_named(scrolled, "list")
        content_toolbar.set_content(self.stack)
        split.set_content(content_page)

        drop = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)
        drop.connect("drop", self._on_files_dropped)
        self.stack.add_controller(drop)

        self._install_window_shortcuts()

        self._bg(self.cli.version_info, self._on_version, self._on_version_error)

    def _install_window_shortcuts(self) -> None:
        """Bind Gio actions to existing window methods (file-manager style).

        Only maps real toolbar/context actions. Skips secrets/clipboard dumps.
        """
        actions: dict[str, object] = {
            "find": self._toggle_search,
            "refresh": lambda *_: self.reload(),
            "go-up": lambda *_: self._go_up(),
            "history-back": lambda *_: self._history_back(),
            "history-forward": lambda *_: self._history_forward(),
            "new-folder": self._new_folder,
            "upload": self._upload,
            "download": self._download,
            "view-list": lambda *_: self._apply_view_mode("list"),
            "view-grid": lambda *_: self._apply_view_mode("grid"),
            "cancel-transfer": self._cancel_active_transfer,
            "select-all": lambda *_: self.selection.select_all(),
        }
        for name, handler in actions.items():
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", handler)
            self.add_action(action)
        application = self.get_application()
        if application is None:
            return
        # Match common Linux file-manager / Drive client bindings; avoid fighting
        # GTK dialog Escape and system Ctrl+Q / Ctrl+, / F1 (app-level).
        # Nautilus-style: Alt+Left/Right = history; Alt+Up = parent (1.19.5 had
        # Alt+Left as go-up — documented as changed in 1.19.6).
        application.set_accels_for_action("win.find", ["<Primary>f"])
        application.set_accels_for_action("win.refresh", ["F5", "<Primary>r"])
        application.set_accels_for_action("win.history-back", ["<Alt>Left"])
        application.set_accels_for_action("win.history-forward", ["<Alt>Right"])
        application.set_accels_for_action("win.go-up", ["<Alt>Up"])
        application.set_accels_for_action("win.new-folder", ["<Primary><Shift>n"])
        application.set_accels_for_action("win.upload", ["<Primary>u"])
        application.set_accels_for_action("win.download", ["<Primary><Shift>s"])
        application.set_accels_for_action("win.view-list", ["<Primary>1"])
        application.set_accels_for_action("win.view-grid", ["<Primary>2"])
        application.set_accels_for_action("win.cancel-transfer", ["<Primary><Shift>Escape"])
        application.set_accels_for_action("win.select-all", ["<Primary>a"])

    def _add_column(self, title: str, setup, bind, expand: bool = False, width: int = 0) -> Gtk.ColumnViewColumn:
        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", setup)
        factory.connect("bind", bind)
        col = Gtk.ColumnViewColumn(title=title, factory=factory, expand=expand, resizable=True)
        if width:
            col.set_fixed_width(width)
        self.column.append_column(col)
        return col

    def _add_sortable_column(
        self,
        key: str,
        title: str,
        setup,
        bind,
        *,
        expand: bool = False,
        width: int = 0,
    ) -> Gtk.ColumnViewColumn:
        col = self._add_column(title, setup, bind, expand=expand, width=width)
        col.set_sorter(Gtk.CustomSorter.new(self._make_listing_sorter(key)))
        self._sort_columns[key] = col
        return col

    def _make_listing_sorter(self, column: str):
        def _compare(a: GObject.Object, b: GObject.Object, _data=None) -> int:
            if not isinstance(a, DriveItem) or not isinstance(b, DriveItem):
                return 0
            return compare_listing_items(
                a_kind=a.kind,
                a_name=a.name,
                a_modified=a.modified,
                a_size=a.size,
                b_kind=b.kind,
                b_name=b.name,
                b_modified=b.modified,
                b_size=b.size,
                column=column,
            )

        return _compare

    def _restore_list_sort(self) -> None:
        cfg = load_config()
        key = normalize_list_sort_column(cfg.get("list_sort_column"))
        direction = normalize_list_sort_direction(cfg.get("list_sort_direction"))
        col = self._sort_columns.get(key) or self._sort_columns.get("name")
        if col is None:
            return
        order = Gtk.SortType.DESCENDING if direction == "desc" else Gtk.SortType.ASCENDING
        self.column.sort_by_column(col, order)

    def _on_list_sort_changed(self, *_args) -> None:
        if self._list_sort_persist_source:
            GLib.source_remove(self._list_sort_persist_source)
        self._list_sort_persist_source = GLib.timeout_add(350, self._persist_list_sort)

    def _persist_list_sort(self) -> bool:
        self._list_sort_persist_source = 0
        sorter = self.column.get_sorter()
        if not isinstance(sorter, Gtk.ColumnViewSorter):
            return False
        primary = sorter.get_primary_sort_column()
        if primary is None:
            return False
        key = "name"
        for name, col in self._sort_columns.items():
            if col is primary:
                key = name
                break
        direction = (
            "desc"
            if sorter.get_primary_sort_order() == Gtk.SortType.DESCENDING
            else "asc"
        )
        cfg = load_config()
        if cfg.get("list_sort_column") == key and cfg.get("list_sort_direction") == direction:
            return False
        cfg["list_sort_column"] = key
        cfg["list_sort_direction"] = direction
        save_config(cfg)
        return False

    def _label_setup(self, _factory, list_item) -> None:
        list_item.set_child(Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END))

    def _name_setup(self, _factory, list_item) -> None:
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        box.append(Gtk.Image())
        box.append(Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END, hexpand=True))
        list_item.set_child(box)

    def _name_bind(self, _factory, list_item) -> None:
        item: DriveItem = list_item.get_item()
        box = list_item.get_child()
        image = box.get_first_child()
        label = image.get_next_sibling()
        image.set_pixel_size(18)
        image.set_from_icon_name(
            file_type_icon(
                kind=item.kind,
                name=item.name,
                media_type=str(item.node.get("mediaType") or ""),
            )
        )
        label.set_text(item.name)
        if item.kind == "uploading":
            label.add_css_class("dim-label")
            label.set_tooltip_text(_("Uploading…"))
        else:
            label.remove_css_class("dim-label")
            label.set_tooltip_text(item.path)
        box._drive_item = item

    def _grid_setup(self, _factory, list_item) -> None:
        box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=6,
            halign=Gtk.Align.CENTER,
            valign=Gtk.Align.CENTER,
            margin_top=8,
            margin_bottom=8,
            margin_start=8,
            margin_end=8,
            css_classes=["file-grid-item"],
        )
        box.set_size_request(104, 104)
        image = Gtk.Image(halign=Gtk.Align.CENTER)
        image.set_pixel_size(48)
        label = Gtk.Label(
            xalign=0.5,
            justify=Gtk.Justification.CENTER,
            ellipsize=Pango.EllipsizeMode.END,
            wrap=True,
            lines=2,
            max_width_chars=12,
            width_chars=10,
        )
        box.append(image)
        box.append(label)
        list_item.set_child(box)

    def _grid_bind(self, _factory, list_item) -> None:
        item: DriveItem = list_item.get_item()
        box = list_item.get_child()
        image = box.get_first_child()
        label = image.get_next_sibling()
        image.set_from_icon_name(
            file_type_icon(
                kind=item.kind,
                name=item.name,
                media_type=str(item.node.get("mediaType") or ""),
            )
        )
        label.set_text(item.name)
        if item.kind == "uploading":
            label.add_css_class("dim-label")
            label.set_tooltip_text(_("Uploading…"))
        else:
            label.remove_css_class("dim-label")
            label.set_tooltip_text(item.path)
        box._drive_item = item

    def _active_files_view(self) -> Gtk.Widget:
        return self.grid if self._view_mode == "grid" else self.column

    def _apply_view_mode(self, mode: str, *, persist: bool = True) -> None:
        mode = normalize_view_mode(mode)
        self._view_mode = mode
        if mode == "grid":
            self.column.set_model(None)
            self.grid.set_model(self.selection)
            self.files_scrolled.set_child(self.grid)
            self.view_btn.set_icon_name("view-list-symbolic")
            self.view_btn.set_tooltip_text(_("List view (Ctrl+1)"))
        else:
            self.grid.set_model(None)
            self.column.set_model(self.selection)
            self.files_scrolled.set_child(self.column)
            self.view_btn.set_icon_name("view-grid-symbolic")
            self.view_btn.set_tooltip_text(_("Grid view (Ctrl+2)"))
        if persist:
            cfg = load_config()
            cfg["view_mode"] = mode
            save_config(cfg)

    def _toggle_view_mode(self, *_args) -> None:
        self._apply_view_mode("list" if self._view_mode == "grid" else "grid")

    def _schedule_persist_window(self, *_args) -> None:
        if self._window_persist_source:
            GLib.source_remove(self._window_persist_source)
        self._window_persist_source = GLib.timeout_add(400, self._persist_window_state)

    def _persist_window_state(self) -> bool:
        if self._window_persist_source:
            GLib.source_remove(self._window_persist_source)
            self._window_persist_source = 0
        width, height = self.get_default_size()
        cfg = load_config()
        cfg["window_width"] = normalize_window_width(width if width > 0 else _DEFAULT_WINDOW_WIDTH)
        cfg["window_height"] = normalize_window_height(height if height > 0 else _DEFAULT_WINDOW_HEIGHT)
        cfg["window_maximized"] = bool(self.is_maximized())
        save_config(cfg)
        return False

    def _persist_last_path(self) -> None:
        path = normalize_last_path(self.current_path)
        cfg = load_config()
        if cfg.get("last_path") == path:
            return
        cfg["last_path"] = path
        save_config(cfg)

    def _fall_back_to_section_root(self) -> None:
        """Reset navigation to the current section root after a stale last path."""
        labels = {p: n for n, p, _ in _sections()}
        root = self.section if self.section in labels else "/my-files"
        self.section = root
        self.current_path = root
        self.crumbs = [(labels.get(root, root), root)]
        self._pending_path_restore = False
        self._persist_last_path()
        self.reload()

    def _on_nav_error(self, exc: BaseException) -> None:
        if self._pending_path_restore and self.current_path != self.section:
            self._fall_back_to_section_root()
            return
        self._pending_path_restore = False
        self._fail(exc)

    def _modified_bind(self, _factory, list_item) -> None:
        item: DriveItem = list_item.get_item()
        list_item.get_child().set_text(_format_when(item.modified))

    def _size_bind(self, _factory, list_item) -> None:
        item: DriveItem = list_item.get_item()
        if item.kind == "folder":
            text = _("Folder")
        elif item.kind == "uploading":
            text = _("Uploading…")
        elif item.kind == "invitation":
            text = member_role(item.node).title()
        elif item.kind == "day":
            count = int(item.node.get("count") or 0)
            text = _item_count(count)
        elif item.kind == "album":
            count = (item.node.get("album") or {}).get("photoCount")
            text = _item_count(count) if isinstance(count, int) else _("Album")
        else:
            text = format_size(item.size)
        list_item.get_child().set_text(text)

    def _set_busy(self, busy: bool, message: str = "") -> None:
        """Listing / mutation busy overlay only — transfers use ``transfer_bar`` instead."""
        self.busy = busy
        set_gui_busy(busy)
        self.spinner.set_spinning(busy)
        if busy:
            self.stack.set_visible_child_name("loading")
            text = message or _("Working…")
            self.status.set_text(text)
            self.busy_label.set_text(text)
        # When leaving listing busy, do not hide an in-flight transfer strip.

    def _transfer_status_message(self, _job: TransferJob | None, snap: QueueSnapshot) -> str:
        """Short sidebar summary only (e.g. ``2 running``); no filename/percent."""
        active_n = snap.active_count
        pending_n = snap.pending_count
        if active_n > 1:
            label = ngettext(
                "{count} running",
                "{count} running",
                active_n,
            ).format(count=active_n)
        elif active_n == 1 and pending_n:
            label = _("1 running")
        else:
            label = ""
        if pending_n:
            if label:
                return _("{label} · {count} queued").format(label=label, count=pending_n)
            return ngettext(
                "{count} queued",
                "{count} queued",
                pending_n,
            ).format(count=pending_n)
        return label

    def _set_transfer_summary(self, text: str) -> None:
        cleaned = (text or "").strip()
        self.transfer_label.set_text(cleaned)
        self.transfer_label.set_visible(bool(cleaned))

    def _set_transfer_file_line(self, text: str | None) -> None:
        cleaned = (text or "").strip()
        self.transfer_file_label.set_text(cleaned)
        self.transfer_file_label.set_visible(bool(cleaned))

    def _sync_transfer_action_buttons(self, snap: QueueSnapshot | None = None) -> None:
        state = snap if snap is not None else self.transfers.snapshot()
        transferring = state.total_count > 0
        self.transfer_bar.set_visible(transferring)
        self.cancel_transfer_btn.set_visible(transferring and state.active_count > 0)
        self.clear_queue_btn.set_visible(state.pending_count > 0)
        if not transferring:
            self.progress_bar.set_visible(False)
            self.progress_bar.set_fraction(0.0)
            self._set_transfer_summary("")
            self._set_transfer_file_line("")

    def _on_transfer_queue_changed(self, snap: QueueSnapshot) -> bool:
        if snap.total_count > 0:
            self._set_transfer_summary(
                transfer_strip_label(
                    self._transfer_status_message(snap.primary, snap),
                    active_count=snap.active_count,
                )
            )
        self._sync_transfer_action_buttons(snap)
        return False

    def _on_transfer_started(self, job: TransferJob, snap: QueueSnapshot) -> bool:
        self._set_transfer_summary(
            transfer_strip_label(
                self._transfer_status_message(job, snap),
                active_count=snap.active_count,
            )
        )
        # Show bar immediately so the strip is never text-only while waiting for CLI ticks.
        if snap.active_count <= 1:
            seed = (job.label or "").strip()
            self._set_transfer_file_line(seed or _("Starting…"))
        self.progress_bar.set_fraction(0.0)
        self.progress_bar.set_visible(True)
        self._sync_transfer_action_buttons(snap)
        return False

    def _apply_transfer_progress(self, progress: TransferProgress, snap: QueueSnapshot | None = None) -> bool:
        state = snap if snap is not None else self.transfers.snapshot()
        if state.total_count == 0:
            return False
        # Summary (queue) + file line (name/pct) + visual bar — no duplicated percent.
        self._set_transfer_summary(
            transfer_strip_label(
                self._transfer_status_message(state.primary, state),
                progress=progress,
                active_count=state.active_count,
            )
        )
        bar_text, fraction = transfer_progress_bar_caption(
            progress,
            active_count=state.active_count,
            pending_count=state.pending_count,
        )
        if bar_text:
            self._set_transfer_file_line(bar_text)
        if fraction is not None:
            self.progress_bar.set_visible(True)
            self.progress_bar.set_fraction(fraction)
        self._sync_transfer_action_buttons(state)
        return False

    def _on_transfer_finished(self, job: TransferJob, result: object, snap: QueueSnapshot) -> bool:
        if job.kind == "drag_out":
            self._on_drag_out_stage_finished(result)
            self._sync_transfer_action_buttons(snap)
            return False
        if job.kind in ("open", "photo_open") and isinstance(result, str):
            # Open = launch the file; do not treat as "save folder" for file-manager browse.
            self._launch_local_path(result)
            self._toast(_("Opened {name}").format(name=Path(result).name))
            self._sync_transfer_action_buttons(snap)
            return False
        if job.kind in ("download", "photo_download") and isinstance(result, str):
            self._last_download_folder = result
            self._toast(_("Saved to {folder}").format(folder=result))
        elif job.kind in ("upload", "photo_upload"):
            self._toast(_("Upload finished"))
            # Merge listing as soon as each upload job succeeds (do not wait for full queue drain).
            if not self.busy:
                self.reload(quiet=True)
        self._sync_transfer_action_buttons(snap)
        return False

    def _on_transfer_error(self, job: TransferJob, exc: BaseException, snap: QueueSnapshot) -> bool:
        self._sync_transfer_action_buttons(snap)
        if job.kind in ("upload", "photo_upload"):
            self._forget_upload_pending(job.target_path, job.item_names)
            self._sync_upload_placeholders_into_store()
        if job.kind == "drag_out":
            self._on_drag_out_stage_failed(exc)
        if isinstance(exc, TransferCancelled):
            self._toast(_("Transfer cancelled"))
            return False
        if isinstance(exc, NotLoggedIn):
            self._transfer_fatal = True
            self.transfers.clear_pending()
            self.transfers.cancel_active()
            self._upload_pending.clear()
            self._fail(exc)
            return False
        if job.kind != "drag_out":
            self._toast(str(exc)[:180])
        return False

    def _on_transfers_idle(self) -> bool:
        if self._transfer_fatal:
            self._transfer_fatal = False
            self._sync_transfer_action_buttons()
            return False
        folder = self._last_download_folder
        self._last_download_folder = None
        self._sync_transfer_action_buttons()
        # Quiet refresh — keep the file list interactive (transfer strip already drained).
        if not self.busy:
            self.reload(quiet=True)
        if folder:
            subprocess.Popen(["xdg-open", folder], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return False

    def _cancel_active_transfer(self, *_args) -> None:
        if not self.transfers.cancel_active():
            self._toast(_("No active transfer to cancel"))
            return
        self._toast(_("Cancelling transfers…"))

    def _clear_transfer_queue(self, *_args) -> None:
        cleared = self.transfers.clear_pending()
        if cleared:
            # Keep placeholders only for still-active upload jobs.
            snap = self.transfers.snapshot()
            active_names: dict[str, set[str]] = {}
            for job in snap.active:
                if job.kind in ("upload", "photo_upload") and job.target_path and job.item_names:
                    active_names.setdefault(job.target_path, set()).update(job.item_names)
            self._upload_pending = {path: set(names) for path, names in active_names.items() if names}
            self._sync_upload_placeholders_into_store()
            self._toast(
                ngettext("Cleared {count} queued transfer", "Cleared {count} queued transfers", cleared).format(
                    count=cleared
                )
            )
        self._sync_transfer_action_buttons()

    def _register_upload_pending(self, parent: str, names: list[str] | tuple[str, ...]) -> None:
        if not parent or not names:
            return
        bucket = self._upload_pending.setdefault(parent, set())
        bucket.update(str(n) for n in names if str(n))

    def _forget_upload_pending(self, parent: str, names: list[str] | tuple[str, ...] | set[str]) -> None:
        if not parent or parent not in self._upload_pending:
            return
        bucket = self._upload_pending[parent]
        for name in names:
            bucket.discard(str(name))
        if not bucket:
            del self._upload_pending[parent]

    def _sync_upload_placeholders_into_store(self) -> None:
        """Ensure in-flight upload basenames appear as dimmed rows in the current folder."""
        pending = set(self._upload_pending.get(self.current_path) or set())
        real_names: set[str] = set()
        kept_placeholders: set[str] = set()
        remove_idx: list[int] = []
        for i in range(self.store.get_n_items()):
            item = self.store.get_item(i)
            if not isinstance(item, DriveItem):
                continue
            if item.kind == "uploading":
                if item.name not in pending:
                    remove_idx.append(i)
                else:
                    kept_placeholders.add(item.name)
            else:
                real_names.add(item.name)
        for i in reversed(remove_idx):
            self.store.remove(i)
        # Names that landed as real listing rows leave the pending set.
        landed = pending & real_names
        if landed:
            self._forget_upload_pending(self.current_path, landed)
            pending = set(self._upload_pending.get(self.current_path) or set())
        missing = pending_upload_names_missing(real_names | kept_placeholders, pending)
        for name in missing:
            node = {"type": "uploading", "name": name}
            self.store.append(DriveItem(node, join_path(self.current_path, name)))
        if missing and self.store.get_n_items() > 0:
            self.stack.set_visible_child_name("list")
            self._refresh_listing_status()

    def _enqueue_transfer(
        self,
        kind: str,
        label: str,
        runner,
        *,
        target_path: str = "",
        item_names: list[str] | tuple[str, ...] = (),
    ) -> None:
        snap = self.transfers.snapshot()
        queued_behind = snap.total_count > 0
        self.transfers.enqueue(
            kind,
            label,
            runner,
            target_path=target_path,
            item_names=item_names,
        )
        if queued_behind:
            slots = self.transfers.max_concurrency
            if snap.active_count >= slots:
                self._toast(_("Queued: {label}").format(label=label))
            else:
                self._toast(_("Started in parallel: {label}").format(label=label))
        self.transfer_bar.set_visible(True)
        self.transfer_label.set_text(label)

    def _bg(self, fn, then, err=None):
        def work():
            try:
                result = fn()
                GLib.idle_add(then, result)
            except Exception as exc:  # noqa: BLE001 — surface any CLI failure in the UI
                GLib.idle_add(err or self._fail, exc)

        threading.Thread(target=work, daemon=True).start()

    def _fail(self, exc: BaseException) -> None:
        self._set_busy(False)
        if isinstance(exc, NotLoggedIn):
            self.error_page.set_title(_("Sign in required"))
            self.error_page.set_description(_("Use the same Proton browser login as the official CLI. Session is stored in the system keyring."))
            self.stack.set_visible_child_name("error")
            self.login_btn.set_visible(True)
            self.account_label.set_text(sidebar_account_text(signed_in=False))
            if load_config().get("sync_enabled"):
                notify_worker_failure(str(exc), auth_expired=True)
            return
        self.error_page.set_title(_("Proton Drive CLI error"))
        self.error_page.set_description(str(exc)[:500])
        self.stack.set_visible_child_name("error")
        self._toast(str(exc)[:180])

    def _toast(self, text: str) -> None:
        self.toasts.add_toast(Adw.Toast(title=text, timeout=4))

    def _on_version(self, info: CliVersionInfo) -> None:
        self.version_label.set_text(info.summary())
        self.version_label.set_tooltip_text(info.raw)

    def _on_version_error(self, exc: BaseException) -> None:
        self.version_label.set_text(str(exc)[:120])

    def _snapshot_location(self) -> BrowseLocation:
        return BrowseLocation(
            section=self.section,
            path=self.current_path,
            crumbs=tuple(self.crumbs),
        )

    def _sync_sidebar_selection(self, section: str) -> None:
        """Select the sidebar row for *section* without activating (no history push)."""
        index = 0
        row = self.side_list.get_row_at_index(0)
        while row is not None:
            if getattr(row, "path", None) == section:
                self.side_list.select_row(row)
                return
            index += 1
            row = self.side_list.get_row_at_index(index)

    def _update_nav_buttons(self) -> None:
        self.back_btn.set_sensitive(self._nav_history.can_go_back())

    def _apply_browse_location(self, location: BrowseLocation) -> None:
        """Restore a snapshot without recording history (used by back/forward)."""
        self.section = location.section
        self.current_path = location.path
        self.crumbs = location.crumb_list()
        self._pending_path_restore = False
        self._persist_last_path()
        self._sync_sidebar_selection(location.section)
        self.reload()

    def _navigate_user(
        self,
        *,
        section: str,
        path: str,
        crumbs: list[tuple[str, str]],
    ) -> None:
        """User-driven navigation: push previous onto back stack, clear forward."""
        destination = BrowseLocation(section=section, path=path, crumbs=tuple(crumbs))
        current = self._snapshot_location()
        if destination == current:
            return
        self._nav_history.record_navigation(current)
        self._apply_browse_location(destination)

    def _history_back(self) -> None:
        target = self._nav_history.go_back(self._snapshot_location())
        if target is None:
            return
        self._apply_browse_location(target)

    def _history_forward(self) -> None:
        target = self._nav_history.go_forward(self._snapshot_location())
        if target is None:
            return
        self._apply_browse_location(target)

    def _on_section(self, _list, row) -> None:
        path = getattr(row, "path", "/my-files")
        labels = {p: n for n, p, _ in _sections()}
        crumbs = [(labels.get(path, path), path)]
        self._navigate_user(section=path, path=path, crumbs=crumbs)

    def _go_up(self) -> None:
        if len(self.crumbs) < 2:
            return
        trimmed = list(self.crumbs[:-1])
        self._navigate_user(
            section=self.section,
            path=trimmed[-1][1],
            crumbs=trimmed,
        )

    def _go_breadcrumb(self, index: int) -> None:
        trimmed = crumbs_after_navigate(self.crumbs, index)
        if trimmed is None:
            return
        self._navigate_user(
            section=self.section,
            path=trimmed[-1][1],
            crumbs=trimmed,
        )

    def _clear_breadcrumb_box(self) -> None:
        child = self.breadcrumb_box.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            self.breadcrumb_box.remove(child)
            child = nxt

    def _rebuild_breadcrumbs(self) -> None:
        self._clear_breadcrumb_box()
        full_path = self.crumbs[-1][1] if self.crumbs else self.current_path
        self.breadcrumb_box.set_tooltip_text(full_path)
        last = len(self.crumbs) - 1
        for index, (label, path) in enumerate(self.crumbs):
            if index > 0:
                sep = Gtk.Label(label="›", css_classes=["dim-label"])
                sep.set_margin_start(2)
                sep.set_margin_end(2)
                self.breadcrumb_box.append(sep)
            if index == last:
                current = Gtk.Label(
                    label=label,
                    css_classes=["heading"],
                    ellipsize=Pango.EllipsizeMode.END,
                    max_width_chars=28,
                )
                current.set_tooltip_text(path)
                self.breadcrumb_box.append(current)
            else:
                btn = Gtk.Button(label=label, css_classes=["flat"])
                btn.set_tooltip_text(path)
                child = btn.get_child()
                if isinstance(child, Gtk.Label):
                    child.set_ellipsize(Pango.EllipsizeMode.END)
                    child.set_max_width_chars(22)
                btn.connect("clicked", lambda _b, idx=index: self._go_breadcrumb(idx))
                self.breadcrumb_box.append(btn)

    def open_section(self, path: str) -> None:
        index = 0
        row = self.side_list.get_row_at_index(0)
        while row is not None:
            if getattr(row, "path", None) == path:
                self.side_list.select_row(row)
                self._on_section(self.side_list, row)
                return
            index += 1
            row = self.side_list.get_row_at_index(index)

    def reload(self, *, quiet: bool = False) -> None:
        path = self.current_path
        self._cancel_deep_search()
        self._deep_search_hits = []
        self._clear_search_query()
        # During transfers (or quiet refresh after upload), keep the file list interactive —
        # the bottom transfer strip is the busy signal, not a full-page overlay.
        transferring = self.transfers.snapshot().total_count > 0
        if quiet or transferring:
            pass
        else:
            self._set_busy(True, _("Reading {path}").format(path=path))
        self._rebuild_breadcrumbs()
        self._update_nav_buttons()
        in_trash = self.section == "/trash"
        in_photos = self.section == "/photos"
        if self.delete_permanently_btn is not None:
            self.delete_permanently_btn.set_visible(in_trash)
        if self.empty_trash_btn is not None:
            self.empty_trash_btn.set_visible(in_trash)
        if self.new_folder_btn is not None:
            self.new_folder_btn.set_tooltip_text(_("New album") if in_photos else _("New folder"))
        if self.section == "/photos":
            cache = self._timeline_cache
            self._bg(lambda: self._load_photos(path, cache), self._on_photos, self._on_nav_error)
            return
        self._bg(lambda: self._load_files(path), self._on_list, self._on_nav_error)

    def _load_photos(self, path: str, cache: list | None):
        timeline = cache if cache is not None else self.cli.photo_timeline()
        if path == "/photos":
            return {"kind": "root", "timeline": timeline, "albums": self.cli.album_list()}
        album_path = _photos_album_path(path)
        if album_path is not None:
            return {"kind": "album", "timeline": timeline, "photos": self.cli.album_photos(album_path)}
        day = _photos_day(path)
        if day is None:
            return {"kind": "root", "timeline": timeline, "albums": self.cli.album_list()}
        day_items = [item for item in timeline if str(item.get("captureTime") or "").startswith(day)]
        nodes = []
        enrich = len(day_items) <= 40
        for item in day_items:
            uid = str(item.get("nodeUid") or "")
            node = None
            if enrich and uid:
                try:
                    node = self.cli.info(f"/photos/{uid}")
                except CliError:
                    node = None
            if node is None:
                node = {
                    "type": "photo",
                    "name": _format_when(str(item.get("captureTime") or "")),
                    "uid": uid,
                    "modificationTime": item.get("captureTime"),
                    "photo": item,
                }
            nodes.append((node, uid))
        return {"kind": "day", "timeline": timeline, "nodes": nodes}

    def _on_photos(self, payload: dict) -> None:
        self._pending_path_restore = False
        self._set_busy(False)
        self.login_btn.set_visible(False)
        self.store.remove_all()
        timeline = payload.get("timeline") or []
        self._timeline_cache = timeline
        kind = payload.get("kind")
        if kind == "root":
            albums = payload.get("albums") or []
            for album in albums:
                name = node_name(album) if album.get("name") else str(album.get("path") or album.get("uid") or _("Album"))
                try:
                    album_path = album_cli_path(album)
                except CliError:
                    album_path = join_path("/albums", name)
                node = dict(album)
                node["type"] = "album"
                node["name"] = name
                self.store.append(DriveItem(node, album_path))
            days: dict[str, list] = {}
            for item in timeline:
                day = str(item.get("captureTime") or "")[:10] or "unknown"
                days.setdefault(day, []).append(item)
            for day in sorted(days, reverse=True):
                group = days[day]
                latest = group[0].get("captureTime") or ""
                node = {
                    "type": "day",
                    "name": _format_day(day),
                    "count": len(group),
                    "modificationTime": latest,
                }
                self.store.append(DriveItem(node, f"/photos/{day}"))
        elif kind == "album":
            for raw in payload.get("photos") or []:
                node = dict(raw)
                uid = str(node.get("uid") or node.get("nodeUid") or "")
                try:
                    photo_path = photo_cli_path(node)
                except CliError:
                    photo_path = f"/photos/{uid}" if uid else self.current_path
                if not node.get("name"):
                    capture = str(node.get("captureTime") or (node.get("photo") or {}).get("captureTime") or "")
                    node["name"] = _format_when(capture) if capture else (uid or _("Photo"))
                if not node.get("modificationTime"):
                    node["modificationTime"] = node.get("captureTime") or (node.get("photo") or {}).get("captureTime")
                node["type"] = "photo"
                self.store.append(DriveItem(node, photo_path))
        else:
            for node, uid in payload.get("nodes") or []:
                if node.get("type") != "photo":
                    node = dict(node)
                    node["type"] = "photo"
                capture = (node.get("photo") or {}).get("captureTime")
                if capture and not node.get("modificationTime"):
                    node = dict(node)
                    node["modificationTime"] = capture
                self.store.append(DriveItem(node, f"/photos/{uid}"))
        email = self.email
        for i in range(self.store.get_n_items()):
            item = self.store.get_item(i)
            if isinstance(item, DriveItem):
                found = account_email([item.node])
                if found:
                    email = found
                    break
        if email:
            self.email = email
        self.account_label.set_text(
            sidebar_account_text(signed_in=bool(self.email), email=self.email)
        )
        self._listing_status_extra = (
            listing_status_extra(photos_timeline_count=len(timeline)) if kind == "root" else ""
        )
        self._sync_upload_placeholders_into_store()
        count = self.store.get_n_items()
        if count == 0:
            self.empty.set_title(_("No photos"))
            self.empty.set_description(_("Create an album from the toolbar, or photos appear from the official CLI timeline for this Proton account."))
            self.stack.set_visible_child_name("empty")
            self._listing_status_extra = ""
            self.status.set_text(_item_count(0))
            return
        self.empty.set_title(_("This folder is empty"))
        self.empty.set_description(_("Upload files with the official Proton Drive CLI session on this machine."))
        self.stack.set_visible_child_name("list")
        self._refresh_listing_status()

    def _load_files(self, path: str) -> tuple[list, list]:
        nodes = self.cli.list(path)
        invitations: list = []
        if path.rstrip("/") == "/shared-with-me":
            invitations = self.cli.invitation_list()
        return nodes, invitations

    def _on_list(self, payload) -> None:
        self._pending_path_restore = False
        self._set_busy(False)
        self.login_btn.set_visible(False)
        self.store.remove_all()
        if isinstance(payload, tuple):
            nodes, invitations = payload
        else:
            nodes, invitations = payload, []
        email = account_email(nodes)
        if email:
            self.email = email
        self.account_label.set_text(
            sidebar_account_text(signed_in=bool(self.email), email=self.email)
        )
        for invite in invitations:
            uid = invitation_uid(invite)
            node = dict(invite)
            node["type"] = "invitation"
            node["name"] = invitation_name(invite)
            node["modificationTime"] = invite.get("invitationTime") or invite.get("creationTime") or ""
            self.store.append(DriveItem(node, f"/invitations/{uid}" if uid else "/invitations"))
        folders = [n for n in nodes if n.get("type") == "folder"]
        files = [n for n in nodes if n.get("type") != "folder"]
        for node in folders + files:
            self.store.append(DriveItem(node, join_path(self.current_path, node_name(node))))
        self._listing_status_extra = listing_status_extra(invitation_count=len(invitations))
        self._sync_upload_placeholders_into_store()
        count = self.store.get_n_items()
        if count == 0:
            if self.section == "/shared-with-me":
                self.empty.set_title(_("Nothing shared with you"))
                self.empty.set_description(_("Pending invitations from proton-drive invitation list appear here. Share your own files from My files."))
            elif self.section == "/trash":
                self.empty.set_title(_("Trash is empty"))
                self.empty.set_description(_("Trashed files appear here. Delete permanently removes one selected item. Empty trash permanently deletes everything in /trash."))
            else:
                self.empty.set_title(_("This folder is empty"))
                self.empty.set_description(_("Upload files with the official Proton Drive CLI session on this machine."))
            self.stack.set_visible_child_name("empty")
            self.status.set_text(_item_count(0))
            return
        self.empty.set_title(_("This folder is empty"))
        self.empty.set_description(_("Upload files with the official Proton Drive CLI session on this machine."))
        self.stack.set_visible_child_name("list")
        self._refresh_listing_status()

    def _filter_item(self, item: GObject.Object) -> bool:
        if not isinstance(item, DriveItem):
            return False
        return listing_name_matches(item.name, self._search_query)

    def _refresh_listing_status(self) -> None:
        total = self.store.get_n_items()
        shown = self.filtered_store.get_n_items()
        if self._search_query.strip() and shown != total:
            count_text = _("{shown} of {total}").format(shown=_item_count(shown), total=_item_count(total))
        else:
            count_text = _item_count(total)
        extra = self._listing_status_extra
        if extra:
            self.status.set_text(_("{count} · {extra}").format(count=count_text, extra=extra))
        else:
            self.status.set_text(count_text)

    def _selected_search_scope(self) -> str:
        idx = int(self.search_scope.get_selected())
        if idx < 0 or idx >= len(self._search_scope_ids):
            return DEEP_SEARCH_SCOPE_FILTER
        return normalize_deep_search_scope(self._search_scope_ids[idx])

    def _on_search_changed(self, entry: Gtk.SearchEntry) -> None:
        scope = self._selected_search_scope()
        text = entry.get_text() or ""
        if scope != DEEP_SEARCH_SCOPE_FILTER:
            # Deep mode: typing alone does not walk; Enter / Find runs the walk.
            return
        self._search_query = text
        self.name_filter.changed(Gtk.FilterChange.DIFFERENT)
        if self.store.get_n_items() > 0:
            self.stack.set_visible_child_name("list")
            self._refresh_listing_status()

    def _on_search_activate(self, *_args) -> None:
        scope = self._selected_search_scope()
        query = (self.search_entry.get_text() or "").strip()
        if scope == DEEP_SEARCH_SCOPE_FILTER:
            self._search_query = query
            self.name_filter.changed(Gtk.FilterChange.DIFFERENT)
            self._refresh_listing_status()
            return
        if not query:
            self._toast(_("Enter a name to deep-search"))
            return
        if not deep_search_scope_allowed(scope, section=self.section) and scope == DEEP_SEARCH_SCOPE_CURRENT:
            self._toast(_("Deep: this folder is available in My files or Shared with me"))
            return
        root = deep_search_root(scope, current_path=self.current_path, section=self.section)
        if root is None:
            self._toast(_("Deep search is not available here"))
            return
        self._start_deep_search(root, query)

    def _start_deep_search(self, root: str, query: str) -> None:
        self._cancel_deep_search()
        cancel = threading.Event()
        self._deep_search_cancel = cancel
        self._deep_search_active = True
        self.deep_search_cancel_btn.set_visible(True)
        self.deep_search_btn.set_sensitive(False)
        self.status.set_text(_("Deep search… (official CLI list walk; cancel anytime)"))

        def work():
            def progress(folders: int, _path: str, hits: int) -> None:
                # Avoid logging remote paths; only counts for the status line.
                GLib.idle_add(
                    self._on_deep_search_progress,
                    folders,
                    hits,
                )

            return walk_name_matches(
                self.cli,
                root,
                query,
                cancel=cancel,
                on_progress=progress,
            )

        def done(hits: list[DeepSearchHit]) -> None:
            self._deep_search_active = False
            self._deep_search_cancel = None
            self.deep_search_cancel_btn.set_visible(False)
            self.deep_search_btn.set_sensitive(True)
            self._show_deep_search_hits(hits, query=query, root=root)

        def failed(exc: BaseException) -> None:
            self._deep_search_active = False
            self._deep_search_cancel = None
            self.deep_search_cancel_btn.set_visible(False)
            self.deep_search_btn.set_sensitive(True)
            if isinstance(exc, DeepSearchCancelled):
                self._toast(_("Deep search cancelled"))
                self._refresh_listing_status()
                return
            if isinstance(exc, NotLoggedIn):
                self._fail(exc)
                return
            self._toast(_("Deep search failed: {error}").format(error=str(exc)[:140]))

        self._bg(work, done, failed)

    def _on_deep_search_progress(self, folders: int, hits: int) -> bool:
        if not self._deep_search_active:
            return False
        self.status.set_text(
            _("Deep search… {folders} folders · {hits} matches").format(
                folders=folders,
                hits=hits,
            )
        )
        return False

    def _show_deep_search_hits(self, hits: list[DeepSearchHit], *, query: str, root: str) -> None:
        self._deep_search_hits = list(hits)
        self._search_query = ""
        if hasattr(self, "name_filter"):
            self.name_filter.changed(Gtk.FilterChange.DIFFERENT)
        self.store.remove_all()
        for hit in hits:
            node = dict(hit.node)
            if not node.get("type"):
                node["type"] = hit.kind
            if not node.get("name"):
                node["name"] = hit.name
            self.store.append(DriveItem(node, hit.path))
        count = len(hits)
        self._listing_status_extra = _(
            "Deep search “{query}” under {root} · name match only · not indexed"
        ).format(query=query, root=root)
        if count == 0:
            self.empty.set_title(_("No matches"))
            self.empty.set_description(
                _(
                    "Deep search walks folders with proton-drive filesystem list. "
                    "Large trees are slow; try a narrower scope or a longer name fragment."
                )
            )
            self.stack.set_visible_child_name("empty")
        else:
            self.stack.set_visible_child_name("list")
        self._refresh_listing_status()
        self._toast(
            ngettext("{count} match", "{count} matches", count).format(count=count)
        )

    def _cancel_deep_search(self, *_args) -> None:
        if self._deep_search_cancel is not None:
            self._deep_search_cancel.set()
        self._deep_search_active = False
        if hasattr(self, "deep_search_cancel_btn"):
            self.deep_search_cancel_btn.set_visible(False)
        if hasattr(self, "deep_search_btn"):
            self.deep_search_btn.set_sensitive(True)

    def _on_stop_search(self, *_args) -> None:
        self._cancel_deep_search()
        self.search_bar.set_search_mode(False)
        if self.search_entry.get_text():
            self.search_entry.set_text("")
        if self._deep_search_hits:
            self._deep_search_hits = []
            self.reload()

    def _toggle_search(self, *_args) -> None:
        enabled = not self.search_bar.get_search_mode()
        self.search_bar.set_search_mode(enabled)
        if enabled:
            self.search_entry.grab_focus()

    def _clear_search_query(self) -> None:
        if self._search_query or (hasattr(self, "search_entry") and self.search_entry.get_text()):
            self._search_query = ""
            if hasattr(self, "search_entry"):
                self.search_entry.set_text("")
            if hasattr(self, "name_filter"):
                self.name_filter.changed(Gtk.FilterChange.DIFFERENT)

    def _selected_items(self) -> list[DriveItem]:
        items: list[DriveItem] = []
        for i in range(self.selection.get_n_items()):
            if not self.selection.is_selected(i):
                continue
            item = self.selection.get_item(i)
            if isinstance(item, DriveItem):
                items.append(item)
        return items

    def _selected(self) -> DriveItem | None:
        items = self._selected_items()
        return items[0] if items else None

    def _selected_position(self, item: DriveItem) -> int:
        for i in range(self.selection.get_n_items()):
            if self.selection.get_item(i) is item:
                return i
        return -1

    def _launch_local_path(self, path: str) -> None:
        """Open a local file/folder with the desktop default handler."""
        target = Path(path).expanduser()
        if not target.exists():
            self._toast(_("Local file missing: {name}").format(name=target.name))
            return
        uri = target.resolve().as_uri()
        try:
            Gio.AppInfo.launch_default_for_uri(uri, None)
            return
        except GLib.Error:
            pass
        subprocess.Popen(
            ["xdg-open", str(target)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    def _navigate_into(self, item: DriveItem) -> None:
        crumbs = list(self.crumbs)
        crumbs.append((item.name, item.path))
        self._navigate_user(section=self.section, path=item.path, crumbs=crumbs)

    def _open_file_locally(self, item: DriveItem) -> None:
        """Download if needed into the download folder, then launch the local file."""
        dest = download_folder()
        dest.mkdir(parents=True, exist_ok=True)
        existing = dest / item.name
        if existing.is_file():
            self._launch_local_path(str(existing))
            self._toast(_("Opened {name}").format(name=item.name))
            return
        before = snapshot_dir_names(dest)
        dest_str = str(dest)
        remote = item.path
        name = item.name
        photo = item.kind == "photo" or self.section == "/photos"
        label = _("Opening {name}").format(name=name)

        def runner(on_progress):
            if photo:
                self.cli.photo_download(remote, dest_str, on_progress=on_progress)
            else:
                self.cli.download(
                    remote,
                    dest_str,
                    file_conflict="rename",
                    folder_conflict="rename",
                    on_progress=on_progress,
                )
            local = resolve_downloaded_path(Path(dest_str), name, before_names=before)
            if local is None:
                raise CliError(_("Download finished but {name} was not found locally").format(name=name))
            return str(local)

        self._enqueue_transfer("photo_open" if photo else "open", label, runner)

    def _open_item(self, item: DriveItem) -> None:
        """Open semantics: navigate containers; launch files; never identical to Download."""
        intent = open_intent_for_kind(item.kind)
        if intent == OPEN_INTENT_NAVIGATE:
            self._navigate_into(item)
            return
        if intent == OPEN_INTENT_INVITATION:
            InvitationDialog(self, item).present()
            return
        if intent == OPEN_INTENT_LAUNCH:
            if not is_downloadable_kind(item.kind):
                self._toast(_("Cannot open this item"))
                return
            self._open_file_locally(item)
            return
        self._toast(_("Cannot open this item"))

    def _open_selected(self, *_args) -> None:
        items = self._selected_items()
        if not items:
            return
        if len(items) > 1:
            self._toast(_("Open one item at a time"))
            return
        self._open_item(items[0])

    def _on_key(self, _controller, keyval, _keycode, state) -> bool:
        ctrl = bool(state & Gdk.ModifierType.CONTROL_MASK)
        if ctrl and keyval in (Gdk.KEY_a, Gdk.KEY_A):
            self.selection.select_all()
            return True
        if keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            self._open_selected()
            return True
        if keyval == Gdk.KEY_F2:
            self._rename()
            return True
        if key_requests_trash(keyval):
            self._trash()
            return True
        if keyval == Gdk.KEY_Escape:
            if self._deep_search_active:
                self._cancel_deep_search()
                self._toast(_("Cancelling deep search…"))
                return True
            if self.search_bar.get_search_mode():
                self._on_stop_search()
                return True
            if self.transfers.snapshot().active_count > 0:
                self._cancel_active_transfer()
                return True
        return False

    def _on_mouse_back(self, *_args) -> None:
        """X11/Wayland mouse Back (button 8) → history back, like Alt+Left."""
        if mouse_button_action(_GDK_BUTTON_BACK) != "history-back":
            return
        self._history_back()

    def _on_mouse_forward(self, *_args) -> None:
        """X11/Wayland mouse Forward (button 9) → history forward, like Alt+Right."""
        if mouse_button_action(_GDK_BUTTON_FORWARD) != "history-forward":
            return
        self._history_forward()

    def _on_middle_click(self, gesture, _n_press, x, y) -> None:
        """Middle-click opens the item under the pointer (same as Enter / Open)."""
        if mouse_button_action(Gdk.BUTTON_MIDDLE) != "open":
            return
        view = gesture.get_widget() or self._active_files_view()
        self._select_files_at_pointer(view, x, y, additive=False)
        self._open_selected()

    def _context_action_button(
        self,
        label: str,
        icon: str,
        handler,
        popover: Gtk.Popover,
        *,
        tooltip: str | None = None,
    ) -> Gtk.Button:
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        row.append(Gtk.Image.new_from_icon_name(icon))
        lab = Gtk.Label(label=label, xalign=0, hexpand=True)
        row.append(lab)
        btn = Gtk.Button(has_frame=False)
        btn.set_child(row)
        btn.add_css_class("context-action")
        btn.set_tooltip_text(tooltip or label)
        btn.connect("clicked", lambda _b, h=handler, p=popover: (p.popdown(), h()))
        return btn

    def _on_item_context(self, gesture, _n_press, x, y) -> None:
        """Right-click menu: item actions moved off the header for a cleaner toolbar."""
        view = gesture.get_widget() or self._active_files_view()
        ctrl = bool(gesture.get_current_event_state() & Gdk.ModifierType.CONTROL_MASK)
        self._select_files_at_pointer(view, x, y, additive=ctrl)
        items = self._selected_items()
        if not items:
            self._toast(_("Select an item first"))
            return
        if self._item_popover is not None:
            self._item_popover.popdown()
            self._item_popover.unparent()
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        # (label, symbolic icon, handler, tooltip)
        actions: list[tuple[str, str, object, str | None]] = []
        dl_tip = download_action_tooltip()
        if len(items) > 1:
            if self.section == "/trash":
                actions = [(_("Restore"), "edit-undo-symbolic", self._trash, None)]
            elif self.section == "/photos":
                if _photos_album_path(self.current_path) and all(i.kind == "photo" for i in items):
                    actions = [
                        (_("Remove from album"), "list-remove-symbolic", self._trash, None),
                        (_("Download"), "folder-download-symbolic", self._download, dl_tip),
                    ]
                else:
                    actions = [(_("Download"), "folder-download-symbolic", self._download, dl_tip)]
            else:
                actions = [
                    (_("Download"), "folder-download-symbolic", self._download, dl_tip),
                    (_("Move"), "send-to-symbolic", self._move, None),
                    (_("Move to trash"), "user-trash-symbolic", self._trash, None),
                ]
        elif self.section == "/trash":
            actions = [
                (_("Restore"), "edit-undo-symbolic", self._trash, None),
                (_("Delete permanently"), "edit-delete-symbolic", self._delete_permanently, None),
                (_("Empty trash"), "user-trash-full-symbolic", self._empty_trash, None),
            ]
        elif self.section == "/photos":
            item = items[0]
            open_tip = open_action_tooltip(item.kind)
            if item.kind == "album":
                actions = [
                    (_("Open"), "document-open-symbolic", self._open_selected, open_tip),
                    (_("Rename"), "document-edit-symbolic", self._rename, None),
                    (_("Delete album"), "user-trash-symbolic", self._delete_album, None),
                ]
            elif item.kind == "photo" and _photos_album_path(self.current_path):
                actions = [
                    (_("Open"), "document-open-symbolic", self._open_selected, open_tip),
                    (_("Download"), "folder-download-symbolic", self._download, dl_tip),
                    (_("Add to album"), "emblem-photos-symbolic", self._add_to_album, None),
                    (_("Remove from album"), "list-remove-symbolic", self._remove_from_album, None),
                ]
            elif item.kind == "photo":
                actions = [
                    (_("Open"), "document-open-symbolic", self._open_selected, open_tip),
                    (_("Download"), "folder-download-symbolic", self._download, dl_tip),
                    (_("Add to album"), "emblem-photos-symbolic", self._add_to_album, None),
                ]
            else:
                actions = [(_("Open"), "document-open-symbolic", self._open_selected, open_tip)]
        else:
            item = items[0]
            open_tip = open_action_tooltip(item.kind)
            actions = [
                (_("Open"), "document-open-symbolic", self._open_selected, open_tip),
                (_("Download"), "folder-download-symbolic", self._download, dl_tip),
                (_("Share…"), "emblem-shared-symbolic", self._share, None),
                (_("Rename"), "document-edit-symbolic", self._rename, None),
                (_("Copy"), "edit-copy-symbolic", self._copy, None),
                (_("Move"), "send-to-symbolic", self._move, None),
                (_("Move to trash"), "user-trash-symbolic", self._trash, None),
            ]
        if len(items) == 1:
            actions = list(actions) + [
                (_("Properties"), "dialog-information-symbolic", self._properties, None)
            ]
        popover = Gtk.Popover()
        for label, icon, handler, tip in actions:
            box.append(
                self._context_action_button(label, icon, handler, popover, tooltip=tip)
            )
        popover.set_child(box)
        popover.set_parent(self._active_files_view())
        rect = Gdk.Rectangle()
        rect.x = int(x)
        rect.y = int(y)
        rect.width = 1
        rect.height = 1
        popover.set_pointing_to(rect)
        self._item_popover = popover
        popover.popup()

    def _on_activate(self, _view, position: int) -> None:
        item = self.selection.get_item(position) if position >= 0 else None
        if not isinstance(item, DriveItem):
            return
        # Double-click / Enter uses Open semantics (navigate or download+launch), not Download.
        self._open_item(item)

    def _login(self, *_args) -> None:
        self._toast(_("Complete Proton sign-in in the browser, then this window will refresh."))
        self._bg(self.cli.login, lambda *_: self.reload(), self._fail)

    def _new_folder(self, *_args) -> None:
        if self.section == "/photos":
            dialog = Adw.MessageDialog(transient_for=self, heading=_("New album"), body=_("Album name. Uses proton-drive album create."))
            entry = Gtk.Entry(placeholder_text=_("Name"))
            dialog.set_extra_child(entry)
            dialog.add_response("cancel", _("Cancel"))
            dialog.add_response("create", _("Create"))
            dialog.set_response_appearance("create", Adw.ResponseAppearance.SUGGESTED)
            dialog.connect("response", self._on_new_album, entry)
            dialog.present()
            return
        dialog = Adw.MessageDialog(transient_for=self, heading=_("New folder"), body=_("Folder name"))
        entry = Gtk.Entry(placeholder_text=_("Name"))
        dialog.set_extra_child(entry)
        dialog.add_response("cancel", _("Cancel"))
        dialog.add_response("create", _("Create"))
        dialog.set_response_appearance("create", Adw.ResponseAppearance.SUGGESTED)
        dialog.connect("response", self._on_new_folder, entry)
        dialog.present()

    def _on_new_folder(self, dialog, response: str, entry: Gtk.Entry) -> None:
        if response != "create":
            return
        name = entry.get_text().strip()
        if not name:
            return
        parent = self.current_path
        self._bg(lambda: self.cli.mkdir(parent, name), lambda *_: self.reload())

    def _on_new_album(self, _dialog, response: str, entry: Gtk.Entry) -> None:
        if response != "create":
            return
        name = entry.get_text().strip()
        if not name:
            self._toast(_("Enter a name"))
            return
        self._bg(lambda: self.cli.album_create(name), lambda *_: (self._toast(_("Created album {name}").format(name=name)), self.reload()), self._mutate_error)

    def _upload(self, *_args) -> None:
        dialog = Gtk.FileDialog(title=_("Upload to Proton Drive"))
        dialog.open_multiple(self, None, self._on_upload_chosen)

    def _on_upload_chosen(self, dialog, result) -> None:
        try:
            files = dialog.open_multiple_finish(result)
        except GLib.Error:
            return
        if files is None:
            return
        paths = []
        for i in range(files.get_n_items()):
            file = files.get_item(i)
            if isinstance(file, Gio.File) and file.get_path():
                paths.append(file.get_path())
        self._start_upload(paths)

    def _on_files_dropped(self, _target, value, _x, _y) -> bool:
        if not self._drag_in_enabled():
            self._toast(_("Drag-in upload is disabled in Settings"))
            return False
        if self.section != "/my-files":
            self._toast(_("Drag and drop uploads only in My files"))
            return False
        if not isinstance(value, Gdk.FileList):
            return False
        paths = []
        for file in value.get_files():
            path = file.get_path() if isinstance(file, Gio.File) else None
            if path:
                paths.append(path)
        if not paths:
            return False
        self._start_upload(paths)
        return True

    def _drag_in_enabled(self) -> bool:
        return bool(load_config().get("drag_in_enabled", True))

    def _drag_out_enabled(self) -> bool:
        return bool(load_config().get("drag_out_enabled"))

    def _set_files_rubberband(self, enabled: bool) -> None:
        """Toggle rubberband on list + grid (Nautilus workaround vs DragSource)."""
        self.column.set_enable_rubberband(enabled)
        self.grid.set_enable_rubberband(enabled)

    def _pointer_on_files_item(self, view: Gtk.Widget, x: float, y: float) -> bool:
        """True when (x, y) hits a row/cell child rather than empty view chrome."""
        return self._files_position_at(view, x, y) >= 0

    def _clear_drag_out_staging(self, *, restore_rubberband: bool = False) -> None:
        staging = self._drag_out_staging
        self._drag_out_staging = None
        self._drag_out_ready_key = None
        self._drag_out_pending_key = None
        if restore_rubberband and not self._drag_out_gesture_active:
            self._set_files_rubberband(True)
        if staging is None:
            return

        def cleanup() -> bool:
            shutil.rmtree(staging, ignore_errors=True)
            return False

        GLib.idle_add(cleanup)

    def _on_files_item_pressed(self, gesture, _n_press, x, y) -> None:
        if not self._drag_out_enabled():
            return
        view = gesture.get_widget()
        if view is not None and self._pointer_on_files_item(view, x, y):
            self._drag_out_gesture_active = True
            self._set_files_rubberband(False)

    def _on_files_item_released(self, _gesture, _n_press, _x, _y) -> None:
        self._drag_out_gesture_active = False
        if self._drag_out_pending_key is None:
            self._set_files_rubberband(True)

    def _on_files_item_gesture_cancel(self, _gesture, *_args) -> None:
        self._drag_out_gesture_active = False
        if self._drag_out_pending_key is None:
            self._set_files_rubberband(True)

    def _start_drag_out_stage(self, items: list, key: tuple[str, ...]) -> None:
        """Queue a real filesystem download into a staging dir (never blocks the UI)."""
        if self._drag_out_pending_key == key:
            return
        if self._drag_out_staging is not None:
            old = self._drag_out_staging
            self._drag_out_staging = None
            self._drag_out_ready_key = None

            def cleanup_old() -> bool:
                shutil.rmtree(old, ignore_errors=True)
                return False

            GLib.idle_add(cleanup_old)
        staging = Path(tempfile.mkdtemp(prefix="proton-drive-desktop-drag-"))
        try:
            (staging / ".proton-drive-desktop-drag-key").write_text(
                "\n".join(key) + "\n", encoding="utf-8"
            )
        except OSError:
            pass
        self._drag_out_staging = staging
        self._drag_out_pending_key = key
        self._drag_out_ready_key = None
        remotes = [str(item.path) for item in items]
        dest = str(staging)
        label = ngettext(
            "Preparing drag-out download ({count} item)",
            "Preparing drag-out download ({count} items)",
            len(remotes),
        ).format(count=len(remotes))

        def runner(on_progress):
            for remote in remotes:
                self.cli.download(
                    remote,
                    dest,
                    file_conflict="rename",
                    folder_conflict="rename",
                    on_progress=on_progress,
                )
            return dest

        self._enqueue_transfer("drag_out", label, runner)

    def _read_drag_out_stage_key(self, staging: Path) -> tuple[str, ...] | None:
        marker = staging / ".proton-drive-desktop-drag-key"
        try:
            raw = marker.read_text(encoding="utf-8").splitlines()
        except OSError:
            return None
        stored = tuple(line.strip() for line in raw if line.strip())
        return stored or None

    def _on_drag_out_stage_finished(self, result: object) -> None:
        pending = self._drag_out_pending_key
        self._drag_out_pending_key = None
        staging = self._drag_out_staging
        if not isinstance(result, str) or staging is None or Path(result) != staging:
            self._toast(_("Drag-out download finished with unexpected path"))
            self._clear_drag_out_staging(restore_rubberband=True)
            return
        local_files = [
            p
            for p in collect_staged_paths(staging)
            if p.name != ".proton-drive-desktop-drag-key"
        ]
        if not local_files:
            self._toast(_("Drag-out download produced no local files"))
            self._clear_drag_out_staging(restore_rubberband=True)
            return
        self._drag_out_ready_key = self._read_drag_out_stage_key(staging) or pending
        self._toast(_("Drag-out ready — drag the selection onto a folder again"))

    def _on_drag_out_stage_failed(self, exc: BaseException) -> None:
        self._drag_out_pending_key = None
        self._toast(str(exc)[:180])
        self._clear_drag_out_staging(restore_rubberband=True)

    def _on_drag_out_prepare(self, _source, _x, _y) -> Gdk.ContentProvider | None:
        """Offer staged local files as ``Gdk.FileList`` — never block or pump GDK here.

        GTK4 ``DragSource::prepare`` must return a content provider synchronously.
        Downloads run on the transfer queue after the first gesture; when staging is
        ready, a second drag returns ``FileList`` immediately. Opt-in via Settings.
        """
        if not self._drag_out_enabled():
            return None
        items = filter_drag_out_items(self.section, self._selected_items())
        if not items:
            return None
        self._set_files_rubberband(False)
        key = drag_out_selection_key(items)
        staging = self._drag_out_staging
        if (
            self._drag_out_ready_key == key
            and staging is not None
            and self._drag_out_pending_key is None
        ):
            local_files = [
                p
                for p in collect_staged_paths(staging)
                if p.name != ".proton-drive-desktop-drag-key"
            ]
            if local_files:
                gfiles = [Gio.File.new_for_path(str(path)) for path in local_files]
                return Gdk.ContentProvider.new_for_value(Gdk.FileList.new_from_list(gfiles))
        if self._drag_out_pending_key == key:
            self._toast(_("Still downloading for drag-out…"))
            return None
        self._start_drag_out_stage(items, key)
        self._toast(
            _("Downloading for drag-out… When the transfer finishes, drag again onto a folder.")
        )
        return None

    def _on_drag_out_begin(self, _source, _drag) -> None:
        self._set_files_rubberband(False)

    def _on_drag_out_end(self, _source, _drag, _delete_data) -> None:
        self._drag_out_gesture_active = False
        self._set_files_rubberband(True)
        staging = self._drag_out_staging
        self._drag_out_staging = None
        self._drag_out_ready_key = None
        if staging is None:
            return

        def cleanup() -> bool:
            shutil.rmtree(staging, ignore_errors=True)
            return False

        # Give the file manager time to copy before removing the staging tree.
        # Residual risk: some compositors/FMs mishandle FileList and leave files only
        # under the staging path — prefer toolbar Download if that happens (toggle off by default).
        GLib.timeout_add_seconds(90, cleanup)

    def _files_position_at(self, view: Gtk.Widget, x: float, y: float) -> int:
        """Return MultiSelection index for the list/grid item under (x, y), or -1."""
        target = view.pick(x, y, Gtk.PickFlags.DEFAULT)
        if target is None or target is view:
            return -1
        widget: Gtk.Widget | None = target
        while widget is not None and widget is not view:
            if isinstance(widget, (Gtk.ColumnViewRow, Gtk.ColumnViewCell)):
                pos = int(widget.get_position())
                if pos >= 0:
                    return pos
            item = getattr(widget, "_drive_item", None)
            if isinstance(item, DriveItem):
                return self._selected_position(item)
            widget = widget.get_parent()
        return -1

    def _select_files_at_pointer(self, view: Gtk.Widget, x: float, y: float, *, additive: bool) -> None:
        """Update selection for a secondary click before building the context menu."""
        pos = self._files_position_at(view, x, y)
        if pos < 0:
            return
        action = context_click_selection_action(
            already_selected=bool(self.selection.is_selected(pos)),
            ctrl_held=additive,
        )
        if action == "keep":
            return
        if action == "additive":
            self.selection.select_item(pos, False)
            return
        self.selection.select_item(pos, True)

    def _start_upload(self, paths: list[str]) -> None:
        if not paths:
            return
        parent = self.current_path
        names = [Path(p).name for p in paths if Path(p).name]
        # Job label is for multi-job strip only; single-file strip stays empty (bar owns %).
        label = names[0] if len(names) == 1 else ngettext(
            "Uploading {count} file",
            "Uploading {count} files",
            len(paths),
        ).format(count=len(paths))
        photos = self.section == "/photos"

        def runner(on_progress):
            prepared = prepare_upload_paths(paths)
            try:
                if prepared.skipped_count > 0:
                    skipped = prepared.skipped_count

                    def _toast_skipped(count: int = skipped) -> bool:
                        self._toast(
                            ngettext(
                                "Skipping {count} ignored path",
                                "Skipping {count} ignored paths",
                                count,
                            ).format(count=count)
                        )
                        return False

                    GLib.idle_add(_toast_skipped)
                if prepared.empty:
                    def _toast_empty() -> bool:
                        self._toast(_("Nothing to upload (all paths ignored)"))
                        return False

                    GLib.idle_add(_toast_empty)
                    return None
                if photos:
                    self.cli.photo_upload(prepared.upload_paths, on_progress=on_progress)
                else:
                    self.cli.upload(prepared.upload_paths, parent, on_progress=on_progress)
                return None
            finally:
                prepared.cleanup()

        self._register_upload_pending(parent, names)
        self._sync_upload_placeholders_into_store()
        self._enqueue_transfer(
            "photo_upload" if photos else "upload",
            label,
            runner,
            target_path=parent,
            item_names=names,
        )

    def _download(self, *_args) -> None:
        items = self._selected_items()
        if not items:
            self._toast(_("Select a file or folder first"))
            return
        downloadable = [item for item in items if is_downloadable_kind(item.kind)]
        if not downloadable:
            if len(items) == 1:
                self._download_item(items[0])
                return
            self._toast(_("Select files or folders to download"))
            return
        if len(downloadable) == 1:
            self._download_item(downloadable[0])
            return
        dest = str(download_folder())
        label = ngettext(
            "Downloading {count} file",
            "Downloading {count} files",
            len(downloadable),
        ).format(count=len(downloadable))
        photo = self.section == "/photos" or all(item.kind == "photo" for item in downloadable)
        remotes = [item.path for item in downloadable]

        def runner(on_progress):
            for remote in remotes:
                if photo:
                    self.cli.photo_download(remote, dest, on_progress=on_progress)
                else:
                    self.cli.download(remote, dest, on_progress=on_progress)
            return dest

        self._enqueue_transfer("photo_download" if photo else "download", label, runner)

    def _download_item(self, item: DriveItem) -> None:
        if item.kind in ("day", "album"):
            self._toast(_("Open a day or album, then select a photo"))
            return
        if item.kind == "invitation":
            InvitationDialog(self, item).present()
            return
        if item.kind == "uploading":
            self._toast(_("This file is still uploading"))
            return
        dest = str(download_folder())
        label = item.name
        photo = item.kind == "photo" or self.section == "/photos"
        remote = item.path

        def runner(on_progress):
            if photo:
                self.cli.photo_download(remote, dest, on_progress=on_progress)
            else:
                self.cli.download(remote, dest, on_progress=on_progress)
            return dest

        self._enqueue_transfer("photo_download" if photo else "download", label, runner)

    def _trash(self, *_args) -> None:
        items = self._selected_items()
        if not items:
            self._toast(_("Select an item first"))
            return
        if len(items) == 1:
            self._trash_one(items[0])
            return
        self._trash_many(items)

    def _trash_one(self, item: DriveItem) -> None:
        if item.kind == "invitation":
            InvitationDialog(self, item).present()
            return
        if self.section == "/trash":
            self._bg(lambda: self.cli.restore(item.path), lambda *_: (self._toast(_("Restored")), self.reload()))
            return
        if self.section == "/photos":
            if item.kind == "album":
                self._delete_album()
                return
            if item.kind == "photo" and _photos_album_path(self.current_path):
                self._remove_from_album()
                return
            self._toast(_("Photos stay in the timeline. Delete an album, or open an album to remove a photo from it."))
            return
        self._bg(lambda: self.cli.trash(item.path), lambda *_: (self._toast(_("Moved to trash")), self.reload()))

    def _trash_many(self, items: list[DriveItem]) -> None:
        if self.section == "/trash":
            paths = [item.path for item in items if item.kind != "invitation"]
            if not paths:
                self._toast(_("Select items in Trash first"))
                return
            count = len(paths)

            def work():
                for path in paths:
                    self.cli.restore(path)

            self._set_busy(True, ngettext("Restoring {count} item", "Restoring {count} items", count).format(count=count))
            self._bg(
                work,
                lambda *_: (
                    self._toast(ngettext("Restored {count} item", "Restored {count} items", count).format(count=count)),
                    self.reload(),
                ),
                self._mutate_error,
            )
            return
        if self.section == "/photos":
            album_path = _photos_album_path(self.current_path)
            photos = [item for item in items if item.kind == "photo"]
            if album_path and photos and len(photos) == len(items):
                photo_paths = [item.path for item in photos]
                count = len(photo_paths)
                self._set_busy(
                    True,
                    ngettext("Removing {count} photo", "Removing {count} photos", count).format(count=count),
                )
                self._bg(
                    lambda: self.cli.album_remove_photo(album_path, photo_paths),
                    lambda *_: (
                        self._toast(
                            ngettext("Removed {count} photo from album", "Removed {count} photos from album", count).format(
                                count=count
                            )
                        ),
                        self.reload(),
                    ),
                    self._mutate_error,
                )
                return
            downloadable = [item for item in items if is_downloadable_kind(item.kind)]
            if downloadable:
                self._toast(_("Photos stay in the timeline. Open an album to remove photos, or download the selection."))
                return
            self._toast(_("Photos stay in the timeline. Delete an album, or open an album to remove a photo from it."))
            return
        paths = [item.path for item in items if item.kind != "invitation"]
        if not paths:
            self._toast(_("Select an item first"))
            return
        count = len(paths)

        def work():
            for path in paths:
                self.cli.trash(path)

        self._set_busy(True, ngettext("Moving {count} item to trash", "Moving {count} items to trash", count).format(count=count))
        self._bg(
            work,
            lambda *_: (
                self._toast(ngettext("Moved {count} item to trash", "Moved {count} items to trash", count).format(count=count)),
                self.reload(),
            ),
            self._mutate_error,
        )

    def _mutate_error(self, exc: BaseException) -> None:
        self._set_busy(False)
        self._toast(str(exc)[:180])

    def _file_op_items(self) -> list[DriveItem]:
        items = self._selected_items()
        if not items:
            self._toast(_("Select a file or folder first"))
            return []
        usable = [item for item in items if is_movable_item(item.kind, item.path, self.section)]
        if not usable:
            if any(item.path.startswith("/trash") or self.section == "/trash" for item in items):
                self._toast(_("Restore the item from Trash first"))
            else:
                self._toast(_("Select a file or folder first"))
            return []
        return usable

    def _file_op_item(self) -> DriveItem | None:
        items = self._selected_items()
        if not items:
            self._toast(_("Select a file or folder first"))
            return None
        if len(items) > 1:
            self._toast(_("Select a single file or folder"))
            return None
        item = items[0]
        if item.kind in ("invitation", "day", "album"):
            self._toast(_("Select a file or folder first"))
            return None
        if self.section == "/trash" or item.path.startswith("/trash"):
            self._toast(_("Restore the item from Trash first"))
            return None
        if item.path in _UNSHAREABLE_ROOTS:
            self._toast(_("Select a file or folder first"))
            return None
        return item

    def _properties(self, *_args) -> None:
        items = self._selected_items()
        if not items:
            self._toast(_("Select an item first"))
            return
        if len(items) > 1:
            self._toast(_("Select a single item"))
            return
        PropertiesDialog(self, items[0]).present(self)

    def _default_dest(self) -> str:
        if self.section in ("/trash", "/photos") or self.current_path in _UNSHAREABLE_ROOTS:
            return "/my-files"
        if self.current_path.startswith("/photos"):
            return "/my-files"
        return self.current_path

    def _rename(self, *_args) -> None:
        item = self._selected()
        if item is not None and item.kind == "album":
            dialog = Adw.MessageDialog(transient_for=self, heading=_("Rename album"), body=item.path)
            entry = Gtk.Entry()
            entry.set_text(item.name)
            entry.set_placeholder_text(_("New name"))
            dialog.set_extra_child(entry)
            dialog.add_response("cancel", _("Cancel"))
            dialog.add_response("rename", _("Rename"))
            dialog.set_default_response("rename")
            dialog.set_response_appearance("rename", Adw.ResponseAppearance.SUGGESTED)
            dialog.connect("response", self._on_rename_album, item, entry)
            dialog.present()
            return
        item = self._file_op_item()
        if item is None:
            return
        dialog = Adw.MessageDialog(transient_for=self, heading=_("Rename"), body=item.path)
        entry = Gtk.Entry()
        entry.set_text(item.name)
        entry.set_placeholder_text(_("New name"))
        dialog.set_extra_child(entry)
        dialog.add_response("cancel", _("Cancel"))
        dialog.add_response("rename", _("Rename"))
        dialog.set_default_response("rename")
        dialog.set_response_appearance("rename", Adw.ResponseAppearance.SUGGESTED)
        dialog.connect("response", self._on_rename, item, entry)
        dialog.present()

    def _on_rename(self, _dialog, response: str, item: DriveItem, entry: Gtk.Entry) -> None:
        if response != "rename":
            return
        name = entry.get_text().strip()
        if not name:
            self._toast(_("Enter a name"))
            return
        if name == item.name:
            return
        path = item.path
        self._bg(lambda: self.cli.rename(path, name), lambda *_: (self._toast(_("Renamed to {name}").format(name=name)), self.reload()), self._mutate_error)

    def _on_rename_album(self, _dialog, response: str, item: DriveItem, entry: Gtk.Entry) -> None:
        if response != "rename":
            return
        name = entry.get_text().strip()
        if not name:
            self._toast(_("Enter a name"))
            return
        if name == item.name:
            return
        path = item.path

        def done(_result) -> None:
            new_path = join_path("/albums", name)
            if self.current_path == path:
                self.current_path = new_path
                self.crumbs[-1] = (name, new_path)
                self._persist_last_path()
            self._toast(_("Renamed to {name}").format(name=name))
            self.reload()

        self._bg(lambda: self.cli.album_update(path, name=name), done, self._mutate_error)

    def _add_to_album(self, *_args) -> None:
        item = self._selected()
        if item is None or item.kind != "photo":
            self._toast(_("Select a photo to add to an album"))
            return
        AlbumPickerDialog(self, item).present(self)

    def _remove_from_album(self, *_args) -> None:
        item = self._selected()
        album_path = _photos_album_path(self.current_path)
        if item is None or item.kind != "photo" or album_path is None:
            self._toast(_("Open an album, then select a photo to remove"))
            return
        photo_path = item.path
        self._bg(
            lambda: self.cli.album_remove_photo(album_path, [photo_path]),
            lambda *_: (self._toast(_("Removed from album")), self.reload()),
            self._mutate_error,
        )

    def _delete_album(self, *_args) -> None:
        item = self._selected()
        if item is None or item.kind != "album":
            self._toast(_("Select an album first"))
            return
        dialog = Adw.MessageDialog(
            transient_for=self,
            heading=_("Delete album?"),
            body=_("Deletes “{name}”. Photos stay in your Photos timeline. This cannot be undone.").format(name=item.name),
        )
        dialog.add_response("cancel", _("Cancel"))
        dialog.add_response("delete", _("Delete album"))
        dialog.set_default_response("cancel")
        dialog.set_response_appearance("delete", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.connect("response", self._on_delete_album, item)
        dialog.present()

    def _on_delete_album(self, _dialog, response: str, item: DriveItem) -> None:
        if response != "delete":
            return
        path = item.path

        def done(_result) -> None:
            self._toast(_("Album deleted"))
            if self.current_path == path:
                self._go_up()
                return
            self.reload()

        self._bg(lambda: self.cli.album_delete(path, save=True), done, self._mutate_error)

    def _copy(self, *_args) -> None:
        if self.section == "/photos":
            self._add_to_album()
            return
        item = self._file_op_item()
        if item is None:
            return
        DestinationDialog(self, item, "copy").present(self)

    def _move(self, *_args) -> None:
        if self.section == "/photos":
            self._toast(_("Move is for files in My files. Add a photo to an album instead."))
            return
        items = self._file_op_items()
        if not items:
            return
        DestinationDialog(self, items, "move").present(self)

    def _delete_permanently(self, *_args) -> None:
        if self.section != "/trash":
            self._toast(_("Open Trash to delete an item permanently"))
            return
        item = self._selected()
        if item is None:
            self._toast(_("Select an item in Trash first"))
            return
        if item.kind == "invitation":
            self._toast(_("Select a file or folder in Trash"))
            return
        dialog = Adw.MessageDialog(
            transient_for=self,
            heading=_("Delete permanently?"),
            body=_("Permanently deletes “{name}” from Trash. Other items stay in Trash. This cannot be undone.").format(name=item.name),
        )
        dialog.add_response("cancel", _("Cancel"))
        dialog.add_response("delete", _("Delete permanently"))
        dialog.set_default_response("cancel")
        dialog.set_response_appearance("delete", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.connect("response", self._on_delete_permanently, item)
        dialog.present()

    def _on_delete_permanently(self, _dialog, response: str, item: DriveItem) -> None:
        if response != "delete":
            return
        path = item.path
        name = item.name
        self._set_busy(True, _("Deleting {name}").format(name=name))
        self._bg(
            lambda: self.cli.delete(path),
            lambda *_: (self._toast(_("Permanently deleted {name}").format(name=name)), self.reload()),
            self._mutate_error,
        )

    def _empty_trash(self, *_args) -> None:
        if self.section != "/trash":
            self._toast(_("Open Trash to empty it"))
            return
        dialog = Adw.MessageDialog(
            transient_for=self,
            heading=_("Empty trash?"),
            body=_("Permanently deletes every item in Trash. Photos trash is not affected. This cannot be undone."),
        )
        dialog.add_response("cancel", _("Cancel"))
        dialog.add_response("empty", _("Empty trash"))
        dialog.set_default_response("cancel")
        dialog.set_response_appearance("empty", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.connect("response", self._on_empty_trash)
        dialog.present()

    def _on_empty_trash(self, _dialog, response: str) -> None:
        if response != "empty":
            return
        self._set_busy(True, _("Emptying trash"))
        self._bg(self.cli.empty_trash, lambda *_: (self._toast(_("Trash emptied")), self.reload()), self._mutate_error)

    def _share(self, *_args) -> None:
        item = self._selected()
        if item is not None and item.kind == "invitation":
            InvitationDialog(self, item).present()
            return
        if item is None:
            if self.current_path in _UNSHAREABLE_ROOTS or _photos_day(self.current_path):
                if self.section == "/shared-with-me":
                    self._toast(_("Select a shared item, or open Shared with me to see pending invitations"))
                else:
                    self._toast(_("Select a file or folder to share"))
                return
            item = DriveItem({"type": "folder", "name": self.crumbs[-1][0]}, self.current_path)
        if item.kind in ("day", "album"):
            self._toast(_("Open a day or album, then share a photo"))
            return
        if item.path in _UNSHAREABLE_ROOTS or item.path.startswith("/trash"):
            self._toast(_("Select a file or folder inside My files to share"))
            return
        ShareDialog(self, item).present(self)

    def _share_error(self, exc: BaseException) -> None:
        self._toast(str(exc)[:180])


class DestinationDialog(Adw.Dialog):
    def __init__(self, window: DriveWindow, item_or_items: DriveItem | list[DriveItem], action: str) -> None:
        super().__init__()
        self.window = window
        if isinstance(item_or_items, DriveItem):
            self.items = [item_or_items]
        else:
            self.items = list(item_or_items)
        self.item = self.items[0]
        self.action = action
        self.dest_path = window._default_dest()
        verb = _("Copy") if action == "copy" else _("Move")
        if len(self.items) == 1:
            self.set_title(_("{verb} {name}").format(verb=verb, name=self.item.name))
            summary = _("{verb} \"{name}\" into a folder. Click a folder to open it.").format(verb=verb, name=self.item.name)
        else:
            count = len(self.items)
            self.set_title(ngettext("{verb} {count} item", "{verb} {count} items", count).format(verb=verb, count=count))
            summary = ngettext(
                "{verb} {count} item into a folder. Click a folder to open it.",
                "{verb} {count} items into a folder. Click a folder to open it.",
                count,
            ).format(verb=verb, count=count)
        self.set_content_width(480)
        self.set_content_height(520)

        toolbar = Adw.ToolbarView()
        header = Adw.HeaderBar()
        self.path_title = Adw.WindowTitle(title=verb, subtitle=self.dest_path)
        header.set_title_widget(self.path_title)
        self.back_btn = Gtk.Button(icon_name="go-previous-symbolic", tooltip_text=_("Back"))
        self.back_btn.connect("clicked", lambda *_: self._go_up())
        header.pack_start(self.back_btn)
        toolbar.add_top_bar(header)

        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_start=16, margin_end=16, margin_top=8, margin_bottom=16)
        page.append(Gtk.Label(label=summary, xalign=0, wrap=True, css_classes=["dim-label"]))
        roots = Gtk.DropDown.new_from_strings([_("My files"), _("Shared with me")])
        roots.set_selected(0)
        roots.connect("notify::selected", self._on_root)
        page.append(roots)
        self.root_drop = roots
        if action == "copy" and len(self.items) == 1:
            self.name_entry = Gtk.Entry(text=self.item.name, placeholder_text=_("Name of the copy"))
            page.append(self.name_entry)
        else:
            self.name_entry = None
        scrolled = Gtk.ScrolledWindow(hexpand=True, vexpand=True)
        self.folders = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE, css_classes=["boxed-list"])
        self.folders.connect("row-activated", self._on_folder)
        scrolled.set_child(self.folders)
        page.append(scrolled)
        empty_text = _("No folders here. Use the button to copy into this location.") if action == "copy" else _("No folders here. Use the button to move into this location.")
        self.empty = Gtk.Label(label=empty_text, xalign=0, wrap=True, css_classes=["dim-label"])
        page.append(self.empty)
        confirm = Gtk.Button(label=_("{verb} here").format(verb=verb), css_classes=["suggested-action"], halign=Gtk.Align.START)
        confirm.connect("clicked", self._confirm)
        page.append(confirm)
        toolbar.set_content(page)
        self.set_child(toolbar)
        self._load(self.dest_path)

    def _on_root(self, drop, _pspec) -> None:
        selected = int(drop.get_selected())
        path = "/shared-with-me" if selected == 1 else "/my-files"
        self._load(path)

    def _go_up(self) -> None:
        if self.dest_path in ("/my-files", "/shared-with-me"):
            return
        parent = self.dest_path.rsplit("/", 1)[0] or "/my-files"
        if not parent.startswith("/"):
            parent = "/my-files"
        self._load(parent)

    def _load(self, path: str) -> None:
        self.dest_path = path
        self.path_title.set_subtitle(path)
        self.back_btn.set_sensitive(path not in ("/my-files", "/shared-with-me"))
        self.window._bg(lambda: self.window.cli.list(path), self._on_list, self.window._mutate_error)

    def _on_list(self, nodes) -> None:
        child = self.folders.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            self.folders.remove(child)
            child = nxt
        folders = [n for n in (nodes or []) if isinstance(n, dict) and n.get("type") == "folder"]
        self.empty.set_visible(not folders)
        selected_paths = {item.path for item in self.items}
        for node in folders:
            name = node_name(node)
            path = join_path(self.dest_path, name)
            if path in selected_paths:
                continue
            row = Gtk.ListBoxRow()
            row.dest_path = path  # type: ignore[attr-defined]
            box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, margin_start=12, margin_end=12, margin_top=8, margin_bottom=8)
            box.append(Gtk.Image.new_from_icon_name("folder-symbolic"))
            box.append(Gtk.Label(label=name, xalign=0, hexpand=True, ellipsize=Pango.EllipsizeMode.END))
            row.set_child(box)
            self.folders.append(row)

    def _on_folder(self, _list, row) -> None:
        path = getattr(row, "dest_path", None)
        if path:
            self._load(path)

    def _confirm(self, *_args) -> None:
        dest = self.dest_path
        sources = [item for item in self.items if not dest_is_inside_source(dest, item.path)]
        if not sources:
            self.window._toast(_("Choose a different folder"))
            return
        name = None
        if self.name_entry is not None:
            name = self.name_entry.get_text().strip() or None
            if name == self.item.name:
                name = None
        window = self.window
        action = self.action
        count = len(sources)
        self.close()

        def work():
            for item in sources:
                if action == "copy":
                    window.cli.copy(item.path, dest, name=name if count == 1 else None)
                else:
                    window.cli.move(item.path, dest)

        def done(_result) -> None:
            if action == "copy":
                verb = _("Copied")
                toast = (
                    _("{verb} to {dest}").format(verb=verb, dest=dest)
                    if count == 1
                    else ngettext("Copied {count} item to {dest}", "Copied {count} items to {dest}", count).format(
                        count=count, dest=dest
                    )
                )
            else:
                toast = (
                    _("Moved to {dest}").format(dest=dest)
                    if count == 1
                    else ngettext("Moved {count} item to {dest}", "Moved {count} items to {dest}", count).format(
                        count=count, dest=dest
                    )
                )
            window._toast(toast)
            window.reload()

        if action == "copy":
            busy = (
                _("Copying {name}").format(name=self.item.name)
                if count == 1
                else ngettext("Copying {count} item", "Copying {count} items", count).format(count=count)
            )
        else:
            busy = (
                _("Moving {name}").format(name=self.item.name)
                if count == 1
                else ngettext("Moving {count} item", "Moving {count} items", count).format(count=count)
            )
        window._set_busy(True, busy)
        window._bg(work, done, window._mutate_error)


class AlbumPickerDialog(Adw.Dialog):
    def __init__(self, window: DriveWindow, photo: DriveItem) -> None:
        super().__init__()
        self.window = window
        self.photo = photo
        self.set_title(_("Add to album"))
        self.set_content_width(420)
        self.set_content_height(420)

        toolbar = Adw.ToolbarView()
        header = Adw.HeaderBar()
        header.set_title_widget(Adw.WindowTitle(title=_("Add to album"), subtitle=photo.name))
        toolbar.add_top_bar(header)

        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_start=16, margin_end=16, margin_top=8, margin_bottom=16)
        page.append(Gtk.Label(label=_("Choose an album. Uses proton-drive album add-photo with the live photo UID."), xalign=0, wrap=True, css_classes=["dim-label"]))
        scrolled = Gtk.ScrolledWindow(hexpand=True, vexpand=True)
        self.albums = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE, css_classes=["boxed-list"])
        self.albums.connect("row-activated", self._on_album)
        scrolled.set_child(self.albums)
        page.append(scrolled)
        self.empty = Gtk.Label(label=_("No albums yet. Create one from Photos with New album."), xalign=0, wrap=True, css_classes=["dim-label"])
        page.append(self.empty)
        toolbar.set_content(page)
        self.set_child(toolbar)
        window._bg(window.cli.album_list, self._on_list, window._mutate_error)

    def _on_list(self, nodes) -> None:
        child = self.albums.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            self.albums.remove(child)
            child = nxt
        albums = [n for n in (nodes or []) if isinstance(n, dict)]
        self.empty.set_visible(not albums)
        for node in albums:
            name = node_name(node) if node.get("name") else str(node.get("uid") or _("Album"))
            try:
                path = album_cli_path(node)
            except CliError:
                path = join_path("/albums", name)
            row = Gtk.ListBoxRow()
            row.album_path = path  # type: ignore[attr-defined]
            row.album_name = name  # type: ignore[attr-defined]
            box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, margin_start=12, margin_end=12, margin_top=8, margin_bottom=8)
            box.append(Gtk.Image.new_from_icon_name("folder-pictures-symbolic"))
            box.append(Gtk.Label(label=name, xalign=0, hexpand=True, ellipsize=Pango.EllipsizeMode.END))
            row.set_child(box)
            self.albums.append(row)

    def _on_album(self, _list, row) -> None:
        album_path = getattr(row, "album_path", None)
        album_name = getattr(row, "album_name", "album")
        if not album_path:
            return
        photo_path = self.photo.path
        window = self.window
        self.close()

        def work():
            return window.cli.album_add_photo(album_path, [photo_path])

        def done(_result) -> None:
            window._toast(_("Added to {album}").format(album=album_name))
            window.reload()

        window._bg(work, done, window._mutate_error)


class PropertiesDialog(Adw.Dialog):
    """Read-only listing metadata: name, type, size, modified, share status, path."""

    def __init__(self, window: DriveWindow, item: DriveItem) -> None:
        super().__init__()
        self._window = window
        self._size_row: Adw.ActionRow | None = None
        self.set_title(_("Properties"))
        self.set_content_width(460)
        toolbar = Adw.ToolbarView()
        header = Adw.HeaderBar()
        header.set_title_widget(Adw.WindowTitle(title=_("Properties"), subtitle=item.name))
        toolbar.add_top_bar(header)

        group = Adw.PreferencesGroup()
        rows = item_property_rows(
            name=item.name,
            kind=item.kind,
            size=item.size,
            modified=item.modified,
            path=item.path,
            is_shared=bool(item.node.get("isShared")),
            is_shared_by_url=bool(item.node.get("isSharedByUrl")),
        )
        size_title = _("Size")
        for title, value in rows:
            row = Adw.ActionRow(title=title, subtitle=value)
            row.add_css_class("property")
            row.set_subtitle_selectable(True)
            if title == size_title:
                self._size_row = row
            group.add(row)

        page = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            margin_start=16,
            margin_end=16,
            margin_top=8,
            margin_bottom=16,
        )
        page.append(group)
        toolbar.set_content(page)
        self.set_child(toolbar)

        # CLI 0.9.0+ ``filesystem size`` for folders (listing has no folder byte size).
        if item.kind == "folder" and self._size_row is not None:
            self._size_row.set_subtitle(_("Calculating…"))
            path = item.path

            def work():
                return window.cli.filesystem_size(path)

            window._bg(work, self._on_folder_size, self._on_folder_size_error)

    def _on_folder_size(self, data: object) -> None:
        size, descendants = parse_filesystem_size_payload(data)
        text = format_size(size)
        if descendants is not None:
            text = _("{size} · {count} items").format(size=text, count=descendants)
        if self._size_row is not None:
            self._size_row.set_subtitle(text)

    def _on_folder_size_error(self, exc: BaseException) -> None:
        if self._size_row is not None:
            self._size_row.set_subtitle("—")
        message = str(exc)[:120]
        if message:
            self._window._toast(message)


class InvitationDialog(Adw.MessageDialog):
    def __init__(self, window: DriveWindow, item: DriveItem) -> None:
        uid = invitation_uid(item.node)
        inviter = added_by_email(item.node) or _("Someone")
        role = member_role(item.node)
        super().__init__(
            transient_for=window,
            heading=item.name,
            body=_("{inviter} invited you as {role}. Accept or reject uses the official CLI invitation UID.").format(inviter=inviter, role=role),
        )
        self.window = window
        self.uid = uid
        self.add_response("cancel", _("Cancel"))
        self.add_response("reject", _("Reject"))
        self.add_response("accept", _("Accept"))
        self.set_response_appearance("reject", Adw.ResponseAppearance.DESTRUCTIVE)
        self.set_response_appearance("accept", Adw.ResponseAppearance.SUGGESTED)
        self.connect("response", self._on_response)

    def _on_response(self, _dialog, response: str) -> None:
        if response not in ("accept", "reject") or not self.uid:
            if response in ("accept", "reject") and not self.uid:
                self.window._toast(_("Invitation has no UID from proton-drive invitation list"))
            return
        cli = self.window.cli
        uid = self.uid

        def work():
            if response == "accept":
                cli.invitation_accept(uid)
            else:
                cli.invitation_reject(uid)
            return response

        def done(action: str) -> None:
            self.window._toast(_("Invitation accepted") if action == "accept" else _("Invitation rejected"))
            self.window.reload()

        self.window._bg(work, done, self.window._share_error)


class ShareDialog(Adw.Dialog):
    def __init__(self, window: DriveWindow, item: DriveItem) -> None:
        super().__init__()
        self.window = window
        self.item = item
        self.status: dict = {}
        self.set_title(_("Share {name}").format(name=item.name))
        self.set_content_width(520)
        self.set_content_height(620)

        toolbar = Adw.ToolbarView()
        header = Adw.HeaderBar()
        header.set_title_widget(Adw.WindowTitle(title=_("Share"), subtitle=item.path))
        toolbar.add_top_bar(header)

        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16, margin_start=16, margin_end=16, margin_top=8, margin_bottom=16)
        scrolled = Gtk.ScrolledWindow(hexpand=True, vexpand=True, propagate_natural_height=True)
        scrolled.set_child(page)
        toolbar.set_content(scrolled)
        self.set_child(toolbar)

        invite = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        invite.append(Gtk.Label(label=_("Invite people"), xalign=0, css_classes=["heading"]))
        self.email = Gtk.Entry(placeholder_text=_("Email address"))
        self.email.connect("activate", self._invite)
        invite.append(self.email)
        self.role = Gtk.DropDown.new_from_strings(list(_INVITE_ROLES))
        self.role.set_selected(0)
        invite.append(self.role)
        self.message = Gtk.Entry(placeholder_text=_("Optional message in the invitation email"))
        invite.append(self.message)
        self.include_name = Gtk.CheckButton(label=_("Include the file name in the email (clear text)"))
        invite.append(self.include_name)
        send = Gtk.Button(label=_("Send invitation"), css_classes=["suggested-action"], halign=Gtk.Align.START)
        send.connect("clicked", self._invite)
        invite.append(send)
        page.append(invite)

        people = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        people.append(Gtk.Label(label=_("People with access"), xalign=0, css_classes=["heading"]))
        self.people = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=["boxed-list"])
        people.append(self.people)
        self.people_empty = Gtk.Label(label=_("Not shared yet"), xalign=0, css_classes=["dim-label"])
        people.append(self.people_empty)
        page.append(people)

        link = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        link.append(Gtk.Label(label=_("Public link"), xalign=0, css_classes=["heading"]))
        self.link_label = Gtk.Label(label=_("No public link"), xalign=0, wrap=True, selectable=True)
        link.append(self.link_label)
        self.link_role = Gtk.DropDown.new_from_strings(list(_LINK_ROLES))
        self.link_role.set_selected(0)
        link.append(self.link_role)
        self.link_password = Gtk.PasswordEntry(placeholder_text=_("Optional link password"), show_peek_icon=True)
        link.append(self.link_password)
        self.link_expiration = Gtk.Entry(placeholder_text=_("Optional expiration (YYYY-MM-DD)"))
        link.append(self.link_expiration)
        buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.link_create = Gtk.Button(label=_("Create or update link"))
        self.link_create.connect("clicked", self._set_url)
        self.link_copy = Gtk.Button(label=_("Copy link"))
        self.link_copy.connect("clicked", self._copy_url)
        self.link_remove = Gtk.Button(label=_("Remove link"), css_classes=["destructive-action"])
        self.link_remove.connect("clicked", self._remove_url)
        buttons.append(self.link_create)
        buttons.append(self.link_copy)
        buttons.append(self.link_remove)
        link.append(buttons)
        page.append(link)

        danger = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        if window.section == "/shared-with-me":
            leave = Gtk.Button(label=_("Leave share"), css_classes=["destructive-action"])
            leave.connect("clicked", self._leave)
            danger.append(leave)
        else:
            stop = Gtk.Button(label=_("Stop sharing"), css_classes=["destructive-action"])
            stop.connect("clicked", self._stop)
            danger.append(stop)
        page.append(danger)

        window._bg(lambda: window.cli.sharing_status(item.path), self._on_status, window._share_error)

    def _on_status(self, status) -> None:
        self.status = status if isinstance(status, dict) else {}
        self._render_people()
        self._render_link()

    def _people_rows(self) -> list[tuple[dict, str]]:
        rows: list[tuple[dict, str]] = []
        for item in self.status.get("protonInvitations") or []:
            if isinstance(item, dict):
                rows.append((item, _("Pending invitation")))
        for item in self.status.get("nonProtonInvitations") or []:
            if isinstance(item, dict):
                state = str(item.get("state") or "pending")
                rows.append((item, _("External · {state}").format(state=state)))
        for item in self.status.get("members") or []:
            if isinstance(item, dict):
                rows.append((item, _("Member")))
        return rows

    def _render_people(self) -> None:
        child = self.people.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            self.people.remove(child)
            child = nxt
        rows = self._people_rows()
        self.people_empty.set_visible(not rows)
        self.people.set_visible(bool(rows))
        for person, kind in rows:
            email = member_email(person)
            role = member_role(person)
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, margin_start=12, margin_end=8, margin_top=8, margin_bottom=8)
            label = Gtk.Label(label=_("{email} · {role} · {kind}").format(email=email or _("Unknown"), role=role, kind=kind), xalign=0, hexpand=True, ellipsize=Pango.EllipsizeMode.END)
            row.append(label)
            if email and self.window.section != "/shared-with-me":
                remove = Gtk.Button(label=_("Remove"), valign=Gtk.Align.CENTER)
                remove.connect("clicked", self._remove_email, email)
                row.append(remove)
            self.people.append(row)

    def _render_link(self) -> None:
        access = self.status.get("urlAccess")
        url = ""
        if isinstance(access, dict):
            url = str(access.get("url") or "")
        if url:
            role = str(access.get("role") or "viewer")
            self.link_label.set_text(_("{url}\nRole: {role}").format(url=url, role=role))
            self.link_copy.set_sensitive(True)
            self.link_remove.set_sensitive(True)
        else:
            self.link_label.set_text(_("No public link"))
            self.link_copy.set_sensitive(False)
            self.link_remove.set_sensitive(False)

    def _invite_role(self) -> str:
        index = int(self.role.get_selected())
        if 0 <= index < len(_INVITE_ROLES):
            return _INVITE_ROLES[index]
        return "viewer"

    def _url_role(self) -> str:
        index = int(self.link_role.get_selected())
        if 0 <= index < len(_LINK_ROLES):
            return _LINK_ROLES[index]
        return "viewer"

    def _invite(self, *_args) -> None:
        emails = [part.strip() for part in self.email.get_text().replace(";", ",").split(",") if part.strip()]
        if not emails:
            self.window._toast(_("Enter an email to invite"))
            return
        if any("@" not in email for email in emails):
            self.window._toast(_("Enter a valid email address"))
            return
        path = self.item.path
        role = self._invite_role()
        message = self.message.get_text().strip() or None
        include = bool(self.include_name.get_active())

        def work():
            return self.window.cli.sharing_invite(path, emails, role=role, message=message, include_node_name=include)

        def done(result) -> None:
            self.email.set_text("")
            self.window._toast(_("Invitation sent"))
            self._on_status(result)

        self.window._bg(work, done, self.window._share_error)

    def _remove_email(self, _button, email: str) -> None:
        path = self.item.path

        def work():
            self.window.cli.sharing_remove(path, emails=[email])
            return self.window.cli.sharing_status(path)

        def done(status) -> None:
            self.window._toast(_("Removed {email}").format(email=email))
            self._on_status(status)

        self.window._bg(work, done, self.window._share_error)

    def _set_url(self, *_args) -> None:
        path = self.item.path
        role = self._url_role()
        password = self.link_password.get_text().strip() or None
        expiration = self.link_expiration.get_text().strip() or None

        def work():
            return self.window.cli.sharing_set_url(path, role=role, password=password, expiration=expiration)

        def done(result) -> None:
            self.window._toast(_("Public link updated"))
            self._on_status(result)

        self.window._bg(work, done, self.window._share_error)

    def _copy_url(self, *_args) -> None:
        access = self.status.get("urlAccess")
        url = str(access.get("url") or "") if isinstance(access, dict) else ""
        if not url:
            self.window._toast(_("No public link"))
            return
        display = Gdk.Display.get_default()
        if display is None:
            return
        display.get_clipboard().set(url)
        self.window._toast(_("Link copied"))

    def _remove_url(self, *_args) -> None:
        path = self.item.path

        def work():
            self.window.cli.sharing_remove_url(path)
            return self.window.cli.sharing_status(path)

        def done(status) -> None:
            self.window._toast(_("Public link removed"))
            self._on_status(status)

        self.window._bg(work, done, self.window._share_error)

    def _leave(self, *_args) -> None:
        path = self.item.path

        def work():
            self.window.cli.sharing_leave(path)
            return True

        def done(_ok) -> None:
            self.window._toast(_("Left share"))
            self.close()
            self.window.reload()

        self.window._bg(work, done, self.window._share_error)

    def _stop(self, *_args) -> None:
        path = self.item.path

        def work():
            self.window.cli.sharing_remove(path, everyone=True)
            try:
                self.window.cli.sharing_remove_url(path)
            except CliError:
                pass
            return True

        def done(_ok) -> None:
            self.window._toast(_("Stopped sharing"))
            self.close()
            self.window.reload()

        self.window._bg(work, done, self.window._share_error)


# Shown on About → Legal. CUSTOM license_type avoids Adw's "See the The MIT License" bug.
_GUI_LICENSE_TEXT = """\
MIT License

Copyright (c) 2026 VoxHash Technologies

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.

Proton, Proton Drive, Proton Mail, Proton Pass, and Proton VPN are trademarks
of Proton AG. This unofficial GUI is not affiliated with Proton AG. It wraps
the separate official proton-drive CLI and is not Proton’s own Linux Drive
client. Report security issues to contact@voxhash.dev (see SECURITY.md).
"""


class DriveApp(Adw.Application):
    def __init__(self) -> None:
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.FLAGS_NONE)
        self._window: DriveWindow | None = None
        self._tray: StatusNotifierTray | None = None
        self._allow_quit = False
        self._sync_proc: subprocess.Popen | None = None
        self._path_monitor: GioTreeMonitor | MultiGioTreeMonitor | None = None
        self._path_debounce_source = 0
        self.app_menu = self._build_app_menu()
        self._install_actions()
        self.connect("activate", self._on_activate)
        self.connect("shutdown", self._on_shutdown)

    def _build_app_menu(self) -> Gio.Menu:
        menu = Gio.Menu()
        settings = Gio.Menu()
        settings.append(_("Settings"), "app.preferences")
        settings.append(_("Guided setup"), "app.guided-setup")
        settings.append(_("Open Drive in browser"), "app.open-browser")
        settings.append(_("Open always-on folder"), "app.open-sync")
        menu.append_section(None, settings)
        help_section = Gio.Menu()
        help_section.append(_("Proton Drive Help"), "app.help")
        help_section.append(_("Drive CLI Help"), "app.cli-help")
        help_section.append(_("Guided setup"), "app.guided-setup")
        help_section.append(_("Account takeout…"), "app.takeout")
        help_section.append(_("Check for GUI updates"), "app.check-gui-updates")
        help_section.append(_("Open CLI logs"), "app.logs")
        menu.append_section(None, help_section)
        about = Gio.Menu()
        about.append(_("About Proton Drive Desktop"), "app.about")
        menu.append_section(None, about)
        quit_section = Gio.Menu()
        quit_section.append(_("Quit"), "app.quit")
        menu.append_section(None, quit_section)
        return menu

    def _install_actions(self) -> None:
        actions = {
            "preferences": self._on_preferences,
            "guided-setup": self._on_guided_setup,
            "takeout": self._on_takeout,
            "open-browser": lambda *_: self._open_url(DRIVE_WEB_URL),
            "open-sync": self._on_open_sync,
            "help": lambda *_: self._open_url(HELP_URL),
            "cli-help": lambda *_: self._open_url(CLI_HELP_URL),
            "logs": self._on_open_logs,
            "check-gui-updates": self._on_check_gui_updates,
            "about": self._on_about,
            "quit": lambda *_: self.quit_from_tray(),
        }
        for name, handler in actions.items():
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", handler)
            self.add_action(action)
        self.set_accels_for_action("app.preferences", ["<primary>comma"])
        self.set_accels_for_action("app.help", ["F1"])
        self.set_accels_for_action("app.quit", ["<primary>q"])

    def _on_activate(self, _app) -> None:
        _register_icon_theme()
        Gtk.Window.set_default_icon_name(APP_ICON_NAME)
        provider = Gtk.CssProvider()
        css = _css_path()
        if Path(css).is_file():
            provider.load_from_path(css)
            Gtk.StyleContext.add_provider_for_display(
                Gdk.Display.get_default(),
                provider,
                Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
            )
        if self._window is None:
            self._window = DriveWindow(self)
            self._window.connect("close-request", self._on_window_close)
            cfg = load_config()
            self._tray = StatusNotifierTray(
                app_id=APP_ID,
                title=_("Proton Drive"),
                icon_name=APP_ICON_NAME,
                icon_theme_path=str(hicolor_dir()),
                icon_png=icon_png(32),
                on_show=self.show_window,
                on_hide=self.hide_window,
                on_open_files=self.open_my_files,
                on_open_sync=self._on_open_sync,
                on_open_browser=lambda: self._open_url(DRIVE_WEB_URL),
                on_settings=self._on_preferences,
                on_help=lambda: self._open_url(HELP_URL),
                on_quit=self.quit_from_tray,
                on_toggle_sync_pause=self._on_tray_toggle_pause,
            )
            self._tray.start()
            self._tray.set_sync_paused(
                bool(cfg.get("sync_paused")),
                enabled=bool(cfg.get("sync_enabled")),
            )
            GLib.timeout_add_seconds(20, self._on_sync_tick)
            if cfg.get("sync_enabled") and not cfg.get("sync_paused"):
                self._sync_proc = spawn_worker(force=False)
            self.refresh_path_trigger_watch()
            if not cfg.get("setup_completed"):
                GLib.idle_add(self._present_guided_setup)
        self._window.present()

    def _on_tray_toggle_pause(self) -> None:
        cfg = load_config()
        self.set_sync_paused(not bool(cfg.get("sync_paused")))

    def _on_guided_setup(self, *_args) -> None:
        self._present_guided_setup()

    def _on_takeout(self, *_args) -> None:
        self._present_takeout()

    def _present_guided_setup(self) -> bool:
        if self._window is None:
            return False
        GuidedSetupDialog(self._window).present()
        return False

    def _present_takeout(self) -> bool:
        if self._window is None:
            return False
        TakeoutWizardDialog(self._window).present()
        return False

    def set_sync_paused(self, paused: bool) -> None:
        cfg = load_config()
        cfg["sync_paused"] = bool(paused)
        save_config(cfg)
        if paused:
            self._stop_sync_worker()
            mark_worker_paused()
        else:
            mark_worker_idle()
            if cfg.get("sync_enabled"):
                self.start_sync_now()
        self._refresh_sync_label()
        if self._tray is not None:
            self._tray.set_sync_paused(
                bool(paused),
                enabled=bool(cfg.get("sync_enabled")),
            )
        self.refresh_path_trigger_watch()

    def _on_window_close(self, *_args) -> bool:
        if self._window is not None:
            self._window._persist_window_state()
            self._window._persist_last_path()
        if self._allow_quit or self._tray is None or not self._tray.started:
            return False
        self.hide_window()
        return True

    def show_window(self) -> None:
        if self._window is not None:
            self._window.set_visible(True)
            self._window.present()

    def hide_window(self) -> None:
        if self._window is not None:
            self._window.set_visible(False)

    def open_my_files(self) -> None:
        self.show_window()
        if self._window is not None:
            self._window.open_section("/my-files")

    def relaunch(self) -> None:
        """Replace this Gio process so gettext and GTK pick up the saved language."""
        self._allow_quit = True
        self._stop_sync_worker()
        if self._tray is not None:
            self._tray.stop()
            self._tray = None
        restore_session_locale_env()
        os.execv(sys.executable, [sys.executable, *sys.argv])

    def quit_from_tray(self) -> None:
        self._allow_quit = True
        self._stop_path_trigger_watch()
        self._stop_sync_worker()
        if self._tray is not None:
            self._tray.stop()
            self._tray = None
        self.quit()

    def _on_shutdown(self, *_args) -> None:
        if self._window is not None:
            self._window._persist_window_state()
            self._window._persist_last_path()
        self._stop_path_trigger_watch()
        self._stop_sync_worker()
        set_gui_busy(False)

    def _refresh_sync_label(self) -> None:
        if self._window is not None:
            self._window.sync_label.set_text(format_status_line())

    def _on_sync_tick(self) -> bool:
        self._refresh_sync_label()
        cfg = load_config()
        if not cfg.get("sync_enabled"):
            return True
        if sync_is_paused(cfg):
            return True
        if self._sync_proc is not None and self._sync_proc.poll() is None:
            return True
        idle = self._window is None or not self._window.busy
        if not idle:
            return True
        if not due_for_pass(cfg=cfg):
            return True
        self._sync_proc = spawn_worker(force=False)
        return True

    def start_sync_now(self) -> None:
        cfg = load_config()
        if cfg.get("sync_paused"):
            self.set_sync_paused(False)
            return
        if self._sync_proc is not None and self._sync_proc.poll() is None:
            self._refresh_sync_label()
            return
        self._sync_proc = spawn_worker(force=True)
        self._refresh_sync_label()

    def _stop_sync_worker(self) -> None:
        running = self._sync_proc is not None and self._sync_proc.poll() is None
        if running:
            self._sync_proc.terminate()
            mark_worker_idle()
        self._sync_proc = None

    def _cancel_path_debounce(self) -> None:
        if self._path_debounce_source:
            GLib.source_remove(self._path_debounce_source)
            self._path_debounce_source = 0

    def _stop_path_trigger_watch(self) -> None:
        self._cancel_path_debounce()
        if self._path_monitor is not None:
            self._path_monitor.stop()
            self._path_monitor = None

    def refresh_path_trigger_watch(self) -> None:
        """Start or stop the Gio/inotify tree watch from current Settings."""
        cfg = load_config()
        want = bool(cfg.get("sync_enabled") and cfg.get("sync_path_trigger") and not cfg.get("sync_paused"))
        folders = sync_pair_local_paths(cfg, enabled_only=True)
        if not want or not local_watch_available() or not folders:
            self._stop_path_trigger_watch()
            return
        resolved: list[Path] = []
        for folder in folders:
            path = Path(folder).expanduser()
            try:
                resolved.append(path.resolve())
            except OSError:
                resolved.append(path)
        if self._path_monitor is not None:
            current = getattr(self._path_monitor, "roots", None)
            if current is None and hasattr(self._path_monitor, "root"):
                current = [self._path_monitor.root]
            if current is not None and list(current) == resolved:
                return
            self._stop_path_trigger_watch()
        if len(resolved) == 1:
            monitor: GioTreeMonitor | MultiGioTreeMonitor = GioTreeMonitor(
                resolved[0], self._on_path_trigger_fs_change
            )
        else:
            monitor = MultiGioTreeMonitor(resolved, self._on_path_trigger_fs_change)
        if not monitor.start():
            self._path_monitor = None
            return
        self._path_monitor = monitor

    def _on_path_trigger_fs_change(self) -> None:
        self._cancel_path_debounce()
        self._path_debounce_source = GLib.timeout_add_seconds(
            PATH_TRIGGER_DEBOUNCE_SECONDS,
            self._on_path_trigger_debounce_fire,
        )

    def _on_path_trigger_debounce_fire(self) -> bool:
        self._path_debounce_source = 0
        cfg = load_config()
        if (
            not cfg.get("sync_enabled")
            or not cfg.get("sync_path_trigger")
            or cfg.get("sync_paused")
        ):
            return False
        request_pass_soon()
        if self._sync_proc is not None and self._sync_proc.poll() is None:
            self._refresh_sync_label()
            return False
        idle = self._window is None or not self._window.busy
        if idle:
            self._sync_proc = spawn_worker(force=False)
        self._refresh_sync_label()
        return False

    def _on_open_sync(self, *_args) -> None:
        folders = sync_pair_local_paths(enabled_only=False)
        folder = Path(folders[0]).expanduser() if folders else configured_sync_folder()
        folder.mkdir(parents=True, exist_ok=True)
        subprocess.Popen(["xdg-open", str(folder)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def _open_url(self, url: str, *_args) -> None:
        parent = self._window
        try:
            Gtk.UriLauncher.new(url).launch(parent, None, None)
        except Exception:
            subprocess.Popen(["xdg-open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def _on_open_logs(self, *_args) -> None:
        folder = cli_data_dir()
        folder.mkdir(parents=True, exist_ok=True)
        subprocess.Popen(["xdg-open", str(folder)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def _on_about(self, *_args) -> None:
        about = Adw.AboutDialog(
            application_name="Proton Drive Desktop",
            application_icon=APP_ICON_NAME,
            developer_name="VoxHash Technologies",
            version=__version__,
            comments=_(
                "Unofficial GTK4 GUI for Proton’s official Drive CLI. "
                "Not affiliated with Proton AG. This GUI is separate from the official CLI."
            ),
            website=WEBSITE_URL,
            issue_url=ISSUE_URL,
            copyright=_("GUI © 2026 VoxHash Technologies. Proton Drive mark © Proton AG."),
            # CUSTOM avoids Adw's "See the The MIT License" double-the from MIT_X11 naming.
            license_type=Gtk.License.CUSTOM,
        )
        about.set_license(_GUI_LICENSE_TEXT)
        about.add_link(_("Proton Drive Help"), HELP_URL)
        about.add_link(_("Terms of Service"), TERMS_URL)
        about.add_link(_("Privacy Policy"), PRIVACY_URL)
        about.add_link(_("GUI releases"), GITHUB_RELEASES_URL)
        if self._window is not None:
            try:
                info = self._window.cli.version_info()
                about.set_debug_info(info.raw)
                about.set_comments(
                    _(
                        "Unofficial GTK4 GUI for Proton’s official Drive CLI. "
                        "Not affiliated with Proton AG. This GUI is separate from the official CLI. "
                        "Official CLI {version}: {status}"
                    ).format(
                        version=info.cli_version or info.app_version,
                        status=info.status_line,
                    )
                )
                if info.update_available:
                    about.add_link(_("Download Proton Drive CLI"), info.download_url or CLI_DOWNLOAD_URL)
                    about.add_link(_("Drive CLI Help"), CLI_HELP_URL)
            except Exception as exc:  # noqa: BLE001
                about.set_debug_info(str(exc))
            about.present(self._window)
        else:
            about.present()

    def _on_check_gui_updates(self, *_args) -> None:
        self.show_window()
        parent = self._window

        def work() -> tuple[GuiReleaseInfo, InstallLayout]:
            return check_latest_gui_release(), detect_install_layout()

        def done(payload: tuple[GuiReleaseInfo, InstallLayout]) -> None:
            info, layout = payload
            if parent is not None:
                parent._toast(info.status_line)
            if info.update_available:
                body = _(
                    "{status}\n\n"
                    "Apply update & restart replaces this GUI only after SHA-256 verify "
                    "(never the official proton-drive CLI). "
                    "Download / Open release stay available as fallbacks."
                ).format(status=info.status_line)
                if not layout.can_apply:
                    body = _(
                        "{status}\n\n"
                        "{reason}\n\n"
                        "Use Open release or Download source instead."
                    ).format(status=info.status_line, reason=layout.reason)
                dialog = Adw.MessageDialog(
                    transient_for=parent,
                    heading=_("GUI update available"),
                    body=body,
                )
                dialog.add_response("close", _("Close"))
                dialog.add_response("open", _("Open release"))
                if info.tarball_url and info.sha256sums_url:
                    dialog.add_response("tarball", _("Download source"))
                if layout.can_apply and info.sha256sums_url and (
                    (layout.kind == "appimage" and info.appimage_url)
                    or (layout.kind in ("user", "source") and info.tarball_url)
                ):
                    dialog.add_response("apply", _("Apply & restart"))
                    dialog.set_response_appearance("apply", Adw.ResponseAppearance.SUGGESTED)
                else:
                    dialog.set_response_appearance("open", Adw.ResponseAppearance.SUGGESTED)
                dialog.connect("response", self._on_gui_update_dialog, info)
                dialog.present()

        def failed(exc: BaseException) -> None:
            if parent is not None:
                parent._toast(str(exc)[:160])
            else:
                dialog = Adw.MessageDialog(
                    heading=_("GUI update check failed"),
                    body=str(exc)[:300],
                )
                dialog.add_response("ok", _("OK"))
                dialog.present()

        if parent is not None:
            parent._bg(work, done, failed)
        else:
            try:
                done(work())
            except Exception as exc:  # noqa: BLE001
                failed(exc)

    def _relaunch_after_apply(self, result: ApplyResult) -> None:
        try:
            spawn_relaunch(result.relaunch_cmd)
        except Exception as exc:  # noqa: BLE001
            if self._window is not None:
                self._window._toast(str(exc)[:160])
            return
        self.quit()

    def _on_gui_update_dialog(self, _dialog, response: str, info: GuiReleaseInfo) -> None:
        if response == "open":
            self._open_url(info.html_url or GITHUB_RELEASES_URL)
            return
        if response == "apply":
            self._apply_gui_update_and_restart(info)
            return
        if response != "tarball":
            return
        dest = download_folder()
        parent = self._window

        def work() -> Path:
            return download_release_tarball(info, dest)

        def done(path: Path) -> None:
            if parent is not None:
                parent._toast(_("Verified download saved to {path}").format(path=path))
                subprocess.Popen(["xdg-open", str(path.parent)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        def failed(exc: BaseException) -> None:
            if parent is not None:
                parent._toast(str(exc)[:160])

        if parent is not None:
            parent._bg(work, done, failed)
        else:
            try:
                done(work())
            except Exception as exc:  # noqa: BLE001
                failed(exc)

    def _apply_gui_update_and_restart(self, info: GuiReleaseInfo) -> None:
        parent = self._window
        if parent is not None:
            parent._toast(_("Applying GUI update…"))

        def work() -> ApplyResult:
            return apply_gui_update(info)

        def done(result: ApplyResult) -> None:
            if parent is not None:
                parent._toast(
                    _("Updated to {version}. Restarting…").format(version=result.version)
                )

            def _relaunch() -> bool:
                self._relaunch_after_apply(result)
                return False

            GLib.idle_add(_relaunch)

        def failed(exc: BaseException) -> None:
            if parent is not None:
                parent._toast(str(exc)[:200])

        if parent is not None:
            parent._bg(work, done, failed)
        else:
            try:
                done(work())
            except Exception as exc:  # noqa: BLE001
                failed(exc)

    def _on_preferences(self, *_args) -> None:
        self.show_window()
        if self._window is None:
            return
        SettingsDialog(self._window).present(self._window)


def _register_icon_theme() -> None:
    display = Gdk.Display.get_default()
    if display is None:
        return
    theme = Gtk.IconTheme.get_for_display(display)
    search = str(icon_theme_search_path())
    if search not in theme.get_search_path():
        theme.add_search_path(search)


def _set_autostart(enabled: bool) -> None:
    path = xdg_autostart_path()
    if not enabled:
        if path.is_file():
            path.unlink()
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    command = shutil.which("proton-drive-desktop") or str(repo_root() / "scripts" / "proton-drive-desktop")
    path.write_text(
        "\n".join(
            [
                "[Desktop Entry]",
                "Type=Application",
                "Name=Proton Drive",
                f"Exec={command}",
                f"Icon={APP_ICON_NAME}",
                "X-GNOME-Autostart-enabled=true",
                "StartupNotify=false",
                "",
            ]
        ),
        encoding="utf-8",
    )


class TakeoutWizardDialog(Adw.MessageDialog):
    """Settings / Help wizard wrapping official ``proton-drive takeout run`` (CLI 0.9.0+).

    Real offline export only — no fake progress. Does not change the Proton account.
    Call ``present()`` with no parent (same as GuidedSetupDialog).
    """

    def __init__(self, window: DriveWindow) -> None:
        super().__init__(
            transient_for=window,
            heading=_("Account takeout"),
            body=_(
                "Export an offline copy of your account with the official CLI "
                "(takeout run). Nothing in your Drive account is changed. "
                "Proton Docs/Sheets are not supported yet. Pick at least one "
                "section and a local folder, then Export."
            ),
        )
        self.window = window
        self._folder = str(Path.home() / "ProtonDriveTakeout")
        self._checks: dict[str, Gtk.CheckButton] = {}

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.set_margin_top(8)
        sections = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        labels = {
            "my-files": _("My files"),
            "devices": _("Devices"),
            "photos": _("Photos"),
            "revisions": _("File revisions (all versions)"),
        }
        for key in TAKEOUT_INCLUDE_CHOICES:
            check = Gtk.CheckButton(label=labels.get(key, key))
            if key == "my-files":
                check.set_active(True)
            self._checks[key] = check
            sections.append(check)
        box.append(sections)

        folder_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self._folder_label = Gtk.Label(
            label=self._folder,
            xalign=0,
            hexpand=True,
            ellipsize=Pango.EllipsizeMode.MIDDLE,
        )
        choose = Gtk.Button(label=_("Choose folder"))
        choose.connect("clicked", self._choose_folder)
        folder_row.append(self._folder_label)
        folder_row.append(choose)
        box.append(folder_row)
        self.set_extra_child(box)

        self.add_response("cancel", _("Cancel"))
        self.add_response("run", _("Export"))
        self.set_default_response("run")
        self.set_response_appearance("run", Adw.ResponseAppearance.SUGGESTED)
        self.connect("response", self._on_response)

    def _selected_includes(self) -> list[str]:
        chosen = [key for key, check in self._checks.items() if check.get_active()]
        return normalize_takeout_includes(chosen)

    def _choose_folder(self, *_args) -> None:
        dialog = Gtk.FileDialog(title=_("Takeout destination folder"))
        dialog.select_folder(self.window, None, self._on_folder_chosen)

    def _on_folder_chosen(self, dialog, result) -> None:
        try:
            folder = dialog.select_folder_finish(result)
        except GLib.Error:
            return
        if folder is None:
            return
        path = folder.get_path()
        if not path:
            return
        self._folder = path
        self._folder_label.set_text(path)

    def _on_response(self, _dialog, response: str) -> None:
        if response != "run":
            return
        includes = self._selected_includes()
        if not includes:
            self.window._toast(_("Select at least one takeout section"))
            TakeoutWizardDialog(self.window).present()
            return
        dest = Path(self._folder).expanduser()
        try:
            dest.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            self.window._toast(_("Could not create folder: {error}").format(error=str(exc)[:120]))
            return
        dest_str = str(dest)
        include_copy = list(includes)
        self.window._toast(
            _("Starting account takeout ({sections})…").format(sections=", ".join(include_copy))
        )

        def work():
            return self.window.cli.takeout_run(dest_str, include=include_copy)

        def done(_result) -> None:
            self.window._toast(_("Takeout finished: {folder}").format(folder=dest_str))
            subprocess.Popen(
                ["xdg-open", dest_str],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )

        def failed(exc: BaseException) -> None:
            if isinstance(exc, NotLoggedIn):
                self.window._toast(_("Sign in required for account takeout"))
            else:
                self.window._toast(_("Takeout failed: {error}").format(error=str(exc)[:160]))

        self.window._bg(work, done, failed)


class GuidedSetupDialog(Adw.MessageDialog):
    """Short first-run / Help flow: CLI verify, preview, seed, enable always-on."""

    def __init__(self, window: DriveWindow) -> None:
        super().__init__(
            transient_for=window,
            heading=_("Welcome to Proton Drive Desktop"),
            body=_(
                "This GTK app uses the official proton-drive CLI (not FUSE). "
                "This short setup verifies the CLI checksum, previews always-on sync, "
                "optionally assumes both sides already match, then enables the worker.\n\n"
                "Choose a step below. You can reopen this from Help or Settings anytime."
            ),
        )
        self.window = window
        self.add_response("skip", _("Skip"))
        self.add_response("verify", _("Verify CLI"))
        self.add_response("preview", _("Preview sync"))
        self.add_response("seed", _("Assume synced"))
        self.add_response("enable", _("Enable always-on"))
        self.set_default_response("verify")
        self.set_response_appearance("enable", Adw.ResponseAppearance.SUGGESTED)
        self.connect("response", self._on_response)

    def _mark_completed(self) -> None:
        cfg = load_config()
        cfg["setup_completed"] = True
        save_config(cfg)

    def _on_response(self, _dialog, response: str) -> None:
        if response in {"skip", "verify", "preview", "seed", "enable"}:
            self._mark_completed()
        if response == "skip":
            return
        if response == "verify":
            self.window._bg(
                lambda: verify_proton_drive_binary(force=True),
                self._on_verify_done,
                lambda exc: self.window._toast(str(exc)[:160]),
            )
            return
        if response == "preview":
            cfg = load_config()
            Path(str(cfg.get("sync_folder") or configured_sync_folder())).expanduser().mkdir(
                parents=True, exist_ok=True
            )

            def work():
                return preview_pass(cfg=cfg, cli=self.window.cli)

            def done(preview: dict) -> None:
                dialog = Adw.MessageDialog(
                    transient_for=self.window,
                    heading=_("Always-on folder preview"),
                    body=format_preview_message(preview, offer_seed=True),
                )
                dialog.add_response("ok", _("OK"))
                dialog.add_response("seed", _("Assume already synced"))
                dialog.set_default_response("ok")
                dialog.connect(
                    "response",
                    lambda _d, resp: self._seed_from_guided() if resp == "seed" else None,
                )
                dialog.present()

            def failed(exc: BaseException) -> None:
                if isinstance(exc, NotLoggedIn):
                    self.window._toast(_("Sign in required for always-on preview"))
                else:
                    self.window._toast(
                        _("Always-on preview failed: {error}").format(error=str(exc)[:120])
                    )

            self.window._bg(work, done, failed)
            return
        if response == "seed":
            self._seed_from_guided()
            return
        if response == "enable":
            settings = SettingsDialog(self.window)
            settings.present(self.window)
            settings.sync_switch.set_active(True)

    def _seed_from_guided(self) -> None:
        cfg = load_config()
        Path(str(cfg.get("sync_folder") or configured_sync_folder())).expanduser().mkdir(
            parents=True, exist_ok=True
        )

        def work():
            return seed_sync_delta(cfg=cfg, cli=self.window.cli)

        def done(result: dict) -> None:
            self.window._toast(format_seed_message(result))

        def failed(exc: BaseException) -> None:
            if isinstance(exc, NotLoggedIn):
                self.window._toast(_("Sign in required to assume already synced"))
            else:
                self.window._toast(
                    _("Assume already synced failed: {error}").format(error=str(exc)[:120])
                )

        self.window._bg(work, done, failed)

    def _on_verify_done(self, result) -> None:
        if getattr(result, "should_warn", False):
            self.window._toast(_("CLI checksum warning — see Settings for details"))
        elif getattr(result, "matched", None) is False:
            self.window._toast(_("CLI checksum did not match Proton’s published SHA-512"))
        else:
            self.window._toast(_("CLI checksum checked"))
        GuidedSetupDialog(self.window).present()


class SettingsDialog(Adw.PreferencesDialog):
    """Settings mapped to live CLI session + local GUI config that actually exists."""

    def __init__(self, window: DriveWindow) -> None:
        super().__init__(title=_("Settings"))
        self.window = window
        self.cfg = load_config()
        self.set_content_width(560)

        account = Adw.PreferencesPage(title=_("Account"), icon_name="avatar-default-symbolic")
        app_page = Adw.PreferencesPage(title=_("Application"), icon_name="applications-system-symbolic")
        self.add(account)
        self.add(app_page)

        who = Adw.PreferencesGroup(
            title=_("Proton account"),
            description=_("Taken from the official CLI session in the system keyring."),
        )
        self.email_row = Adw.ActionRow(title=_("Signed in as"), subtitle=window.email or _("Reading live session…"))
        account_btn = Gtk.Button(label=_("Proton Account"), valign=Gtk.Align.CENTER)
        account_btn.connect("clicked", lambda *_: window.get_application()._open_url(ACCOUNT_URL))
        self.email_row.add_suffix(account_btn)
        who.add(self.email_row)
        self.quota_row = Adw.ActionRow(
            title=_("Storage quota"),
            subtitle=_("Probing official CLI…"),
        )
        who.add(self.quota_row)
        self.cli_version_row = Adw.ActionRow(title=_("CLI version"), subtitle=_("Reading proton-drive version…"))
        who.add(self.cli_version_row)
        self.cli_update_row = Adw.ActionRow(title=_("CLI updates"), subtitle=_("Checking proton-drive version…"))
        self._cli_download_url = CLI_DOWNLOAD_URL
        self.cli_download_btn = Gtk.Button(label=_("Download"), valign=Gtk.Align.CENTER)
        self.cli_download_btn.connect("clicked", lambda *_: window.get_application()._open_url(self._cli_download_url))
        self.cli_help_btn = Gtk.Button(label=_("CLI Help"), valign=Gtk.Align.CENTER)
        self.cli_help_btn.connect("clicked", lambda *_: window.get_application()._open_url(CLI_HELP_URL))
        self.cli_download_btn.set_visible(False)
        self.cli_help_btn.set_visible(False)
        self.cli_update_row.add_suffix(self.cli_help_btn)
        self.cli_update_row.add_suffix(self.cli_download_btn)
        who.add(self.cli_update_row)
        signout = Adw.ButtonRow(title=_("Sign out"))
        signout.add_css_class("destructive-action")
        signout.connect("activated", self._sign_out)
        who.add(signout)
        account.add(who)

        cli_group = Adw.PreferencesGroup(
            title=_("Official CLI"),
            description=_("This GUI only runs the proton-drive binary already installed on this machine. proton-drive version reports the installed CLI and whether Proton has a newer one. This app does not download Proton binaries."),
        )
        self.cli_row = Adw.ActionRow(title=_("CLI path"), subtitle=self._cli_path_text())
        choose_cli = Gtk.Button(label=_("Choose"), valign=Gtk.Align.CENTER)
        choose_cli.connect("clicked", self._choose_cli)
        self.cli_row.add_suffix(choose_cli)
        cli_group.add(self.cli_row)
        account.add(cli_group)

        takeout_group = Adw.PreferencesGroup(
            title=_("Account takeout"),
            description=_(
                "Official CLI takeout run exports an offline copy (my-files / devices / "
                "photos / revisions) into a local folder. Does not change your account. "
                "Also available from Help → Account takeout."
            ),
        )
        takeout_row = Adw.ActionRow(
            title=_("Export account…"),
            subtitle=_("Guided wizard: choose sections, destination folder, then run takeout."),
        )
        takeout_btn = Gtk.Button(label=_("Open"), valign=Gtk.Align.CENTER)
        takeout_btn.connect(
            "clicked",
            lambda *_: window.get_application()._on_takeout()
            if window.get_application() is not None
            else None,
        )
        takeout_row.add_suffix(takeout_btn)
        takeout_group.add(takeout_row)
        account.add(takeout_group)

        appearance = Adw.PreferencesGroup(title=_("Appearance"))
        themes = Gtk.StringList.new([_("Dark"), _("Light"), _("System")])
        self.theme_row = Adw.ComboRow(title=_("Theme"), model=themes)
        current = str(self.cfg.get("theme") or "dark").lower()
        self.theme_row.set_selected({"dark": 0, "light": 1, "system": 2}.get(current, 0))
        self.theme_row.connect("notify::selected", self._on_theme)
        appearance.add(self.theme_row)
        choices = language_choices()
        languages = Gtk.StringList.new([label for _code, label in choices])
        self.language_row = Adw.ComboRow(
            title=_("Language"),
            subtitle=_("Same as Proton Drive on Windows: System default follows the OS locale. English, Russian, Simplified Chinese, Arabic, Italian, Portuguese, Spanish, Korean, and Japanese load this app’s catalogs. Changing language restarts the app. Arabic uses a right-to-left layout."),
            model=languages,
        )
        current_lang = normalize_language(self.cfg.get("language"))
        codes = [code for code, _label in choices]
        self.language_row.set_selected(codes.index(current_lang) if current_lang in codes else 0)
        self.language_row.connect("notify::selected", self._on_language)
        appearance.add(self.language_row)
        app_page.add(appearance)

        gui_updates = Adw.PreferencesGroup(
            title=_("This GUI"),
            description=_(
                "Checks GitHub Releases for a newer Proton Drive Desktop build over HTTPS "
                "(api.github.com / github.com only; no telemetry). "
                "Apply update & restart replaces this GUI only after SHA-256 verify "
                "(user-install or AppImage); Download / Open release stay as fallbacks. "
                "System/.deb installs cannot elevate silently. "
                "Separate from Account → CLI updates (official proton-drive)."
            ),
        )
        self.gui_version_row = Adw.ActionRow(title=_("GUI version"), subtitle=__version__)
        gui_updates.add(self.gui_version_row)
        self.gui_update_row = Adw.ActionRow(
            title=_("GUI updates"),
            subtitle=_("Checking GitHub Releases…"),
        )
        self._gui_release_info: GuiReleaseInfo | None = None
        self._gui_install_layout: InstallLayout = detect_install_layout()
        self.gui_check_btn = Gtk.Button(label=_("Check"), valign=Gtk.Align.CENTER)
        self.gui_check_btn.connect("clicked", self._check_gui_updates)
        self.gui_apply_btn = Gtk.Button(label=_("Apply & restart"), valign=Gtk.Align.CENTER)
        self.gui_apply_btn.add_css_class("suggested-action")
        self.gui_apply_btn.connect("clicked", self._apply_gui_update_clicked)
        self.gui_apply_btn.set_visible(False)
        self.gui_open_btn = Gtk.Button(label=_("Open release"), valign=Gtk.Align.CENTER)
        self.gui_open_btn.connect("clicked", self._open_gui_release)
        self.gui_open_btn.set_visible(False)
        self.gui_tarball_btn = Gtk.Button(label=_("Download source"), valign=Gtk.Align.CENTER)
        self.gui_tarball_btn.connect("clicked", self._download_gui_tarball)
        self.gui_tarball_btn.set_visible(False)
        self.gui_update_row.add_suffix(self.gui_tarball_btn)
        self.gui_update_row.add_suffix(self.gui_open_btn)
        self.gui_update_row.add_suffix(self.gui_apply_btn)
        self.gui_update_row.add_suffix(self.gui_check_btn)
        gui_updates.add(self.gui_update_row)
        app_page.add(gui_updates)

        folders = Adw.PreferencesGroup(
            title=_("Downloads"),
            description=_("One-off downloads from the toolbar. This is not the always-on folder."),
        )
        self.download_row = Adw.ActionRow(title=_("Download folder"), subtitle=str(download_folder()))
        choose_dl = Gtk.Button(label=_("Choose"), valign=Gtk.Align.CENTER)
        choose_dl.connect("clicked", self._choose_download)
        self.download_row.add_suffix(choose_dl)
        folders.add(self.download_row)
        self._transfer_concurrency_guard = False
        current_conc = normalize_transfer_max_concurrency(self.cfg.get("transfer_max_concurrency"))
        self.transfer_concurrency_row = Adw.SpinRow.new_with_range(
            float(TRANSFER_MAX_CONCURRENCY_MIN),
            float(TRANSFER_MAX_CONCURRENCY_MAX),
            1.0,
        )
        self.transfer_concurrency_row.set_title(_("Parallel transfers"))
        self.transfer_concurrency_row.set_subtitle(
            _(
                "How many toolbar upload/download CLI processes may run at once "
                "(different remote paths / local destinations). Default 2; range {min}–{max}. "
                "Official CLI shares a per-user SQLite cache — use 1 if you see lock errors. "
                "Browsing My files stays available while transfers run."
            ).format(min=TRANSFER_MAX_CONCURRENCY_MIN, max=TRANSFER_MAX_CONCURRENCY_MAX)
        )
        self.transfer_concurrency_row.set_digits(0)
        self.transfer_concurrency_row.set_value(float(current_conc))
        self.transfer_concurrency_row.connect("notify::value", self._on_transfer_concurrency)
        folders.add(self.transfer_concurrency_row)
        self._drag_in_guard = False
        self.drag_in_row = Adw.SwitchRow(
            title=_("Enable drag files in (upload)"),
            subtitle=_(
                "Drop local files/folders onto My files to upload (independent of drag-out). "
                "On by default."
            ),
        )
        self.drag_in_row.set_active(bool(self.cfg.get("drag_in_enabled", True)))
        self.drag_in_row.connect("notify::active", self._on_drag_in_enabled)
        folders.add(self.drag_in_row)
        self._drag_out_guard = False
        self.drag_out_row = Adw.SwitchRow(
            title=_("Enable drag files out (to file manager)"),
            subtitle=_(
                "Opt-in and off by default — independent of drag-in. In My files, the first "
                "drag downloads via the transfer queue into staging; drag again when ready "
                "for Gdk.FileList. prepare never blocks or pumps GDK. Still risky on some "
                "compositors (files may stay under /tmp staging) — use toolbar Download if "
                "that happens."
            ),
        )
        self.drag_out_row.set_active(bool(self.cfg.get("drag_out_enabled")))
        self.drag_out_row.connect("notify::active", self._on_drag_out_enabled)
        folders.add(self.drag_out_row)
        app_page.add(folders)

        sync = Adw.PreferencesGroup(
            title=_("Always-on folder"),
            description=_(
                "Official CLI 0.9.0 cannot FUSE-mount Drive and has no Activity log. "
                "Enable keeps one or more local directories in sync with chosen /my-files "
                "paths (or subtrees) via a niced filesystem download/upload worker, starts "
                "that worker now, and turns on session autostart so it stays on after login. "
                "Add extra pairs below when you need more than one folder. Default direction "
                "is bidirectional; upload-only or download-only run one half of the pass. "
                "Default conflict policy is skip files / merge folders; rename keeps both "
                "file copies with a unique suffix. Existing files are never replaced or "
                "removed. Worker, last pass, history, and errors below come from this app's "
                "worker lock and ~/.config/proton-drive-desktop/sync-status.json."
            ),
        )
        self.sync_switch = Adw.SwitchRow(
            title=_("Enable always-on folder"),
            subtitle=_("Shows a dry-run preview, then starts the CLI worker now and with this session. Not a kernel mount."),
        )
        self._sync_switch_guard = False
        self._sync_preview_busy = False
        self.sync_switch.set_active(bool(self.cfg.get("sync_enabled")))
        self.sync_switch.connect("notify::active", self._on_sync_enabled)
        sync.add(self.sync_switch)
        self._sync_pause_guard = False
        self.sync_pause_row = Adw.SwitchRow(
            title=_("Pause sync"),
            subtitle=_("Keep always-on enabled but skip worker passes until you resume (Settings or tray)."),
        )
        self.sync_pause_row.set_active(bool(self.cfg.get("sync_paused")))
        self.sync_pause_row.set_sensitive(bool(self.cfg.get("sync_enabled")))
        self.sync_pause_row.connect("notify::active", self._on_sync_paused)
        sync.add(self.sync_pause_row)
        self.sync_seed_row = Adw.ActionRow(
            title=_("Assume already synced"),
            subtitle=_(
                "Record current local and remote fingerprints into delta state so the "
                "next pass skips bulk transfer when both sides already match. Uses a "
                "real Drive list — does not upload or download."
            ),
        )
        seed_btn = Gtk.Button(label=_("Seed"), valign=Gtk.Align.CENTER)
        seed_btn.connect("clicked", self._on_sync_seed)
        self.sync_seed_row.add_suffix(seed_btn)
        sync.add(self.sync_seed_row)
        guided_row = Adw.ActionRow(
            title=_("Guided setup"),
            subtitle=_("Short Adw flow: CLI checksum, preview, seed/assume-synced, enable always-on."),
        )
        guided_btn = Gtk.Button(label=_("Open"), valign=Gtk.Align.CENTER)
        guided_btn.connect("clicked", lambda *_: window.get_application()._on_guided_setup())
        guided_row.add_suffix(guided_btn)
        sync.add(guided_row)
        self.sync_folder_row = Adw.ActionRow(title=_("Folder"), subtitle=str(self.cfg.get("sync_folder") or configured_sync_folder()))
        choose_sync = Gtk.Button(label=_("Choose"), valign=Gtk.Align.CENTER)
        choose_sync.connect("clicked", self._choose_sync)
        self.sync_folder_row.add_suffix(choose_sync)
        open_sync = Gtk.Button(label=_("Open"), valign=Gtk.Align.CENTER)
        open_sync.connect("clicked", lambda *_: window.get_application()._on_open_sync())
        self.sync_folder_row.add_suffix(open_sync)
        sync.add(self.sync_folder_row)
        self.sync_exclude_row = Adw.EntryRow(title=_("Exclude patterns"))
        self.sync_exclude_row.set_text(str(self.cfg.get("sync_exclude") or ""))
        self.sync_exclude_row.set_show_apply_button(True)
        self.sync_exclude_row.set_tooltip_text(
            _(
                "gitignore-style globs for top-level always-on names. "
                "Separate with commas or newlines. # comments and !negation are supported. "
                "Example: *.tmp, node_modules, !keep.tmp"
            )
        )
        self.sync_exclude_row.connect("apply", self._on_sync_exclude_apply)
        sync.add(self.sync_exclude_row)
        self.sync_remote_row = Adw.EntryRow(title=_("Remote root"))
        self.sync_remote_row.set_text(str(self.cfg.get("sync_remote_root") or "/my-files"))
        self.sync_remote_row.set_show_apply_button(True)
        self.sync_remote_row.set_tooltip_text(
            _(
                "Drive path to sync with the local always-on folder. "
                "Must be /my-files or a folder under it, for example /my-files/Work."
            )
        )
        self.sync_remote_row.connect("apply", self._on_sync_remote_apply)
        sync.add(self.sync_remote_row)
        conflict_labels = Gtk.StringList.new(
            [
                _("Skip existing files (merge folders)"),
                _("Rename conflicting files (merge folders)"),
            ]
        )
        self.sync_conflict_row = Adw.ComboRow(
            title=_("Conflict policy"),
            subtitle=_(
                "Official CLI filesystem -f / -d. Skip leaves existing files unchanged "
                "(default). Rename adds a unique suffix so both copies are kept. Folders "
                "always merge. replace/remove are not offered."
            ),
            model=conflict_labels,
        )
        current_conflict = normalize_sync_conflict_policy(self.cfg.get("sync_conflict_policy"))
        self.sync_conflict_row.set_selected(1 if current_conflict == "rename" else 0)
        self.sync_conflict_row.connect("notify::selected", self._on_sync_conflict_policy)
        sync.add(self.sync_conflict_row)
        direction_labels = Gtk.StringList.new(
            [
                _("Bidirectional (download then upload)"),
                _("Upload only (local → Drive)"),
                _("Download only (Drive → local)"),
            ]
        )
        self.sync_direction_row = Adw.ComboRow(
            title=_("Sync direction"),
            subtitle=_(
                "Bidirectional is the desktop default. Upload only is one-way local → Drive "
                "(what TrueNAS-style backup scripts need). Download only pulls remote "
                "children and never uploads."
            ),
            model=direction_labels,
        )
        current_direction = normalize_sync_direction(self.cfg.get("sync_direction"))
        direction_index = {"bidirectional": 0, "upload-only": 1, "download-only": 2}.get(
            current_direction, 0
        )
        self.sync_direction_row.set_selected(direction_index)
        self.sync_direction_row.connect("notify::selected", self._on_sync_direction)
        sync.add(self.sync_direction_row)
        self._sync_interval_guard = False
        current_interval = normalize_sync_interval_seconds(self.cfg.get("sync_interval_seconds"))
        self.sync_interval_row = Adw.SpinRow.new_with_range(
            float(SYNC_INTERVAL_SECONDS_MIN),
            float(SYNC_INTERVAL_SECONDS_MAX),
            30.0,
        )
        self.sync_interval_row.set_title(_("Sync interval (seconds)"))
        self.sync_interval_row.set_subtitle(
            _(
                "How often the always-on worker runs a pass when idle. "
                "Also updates the optional systemd user timer. Range {min}–{max}; default 300."
            ).format(min=SYNC_INTERVAL_SECONDS_MIN, max=SYNC_INTERVAL_SECONDS_MAX)
        )
        self.sync_interval_row.set_digits(0)
        self.sync_interval_row.set_value(float(current_interval))
        self.sync_interval_row.connect("notify::value", self._on_sync_interval)
        sync.add(self.sync_interval_row)
        self._sync_pass_timeout_guard = False
        current_pass_timeout = normalize_sync_pass_timeout_seconds(
            self.cfg.get("sync_pass_timeout_seconds")
        )
        self.sync_pass_timeout_switch = Adw.SwitchRow(
            title=_("Per-pass timeout"),
            subtitle=_(
                "Optional watchdog for each always-on pass (TrueNAS-style). "
                "When the budget is exceeded, the worker cancels the owned CLI "
                "transfer process tree so a hung upload/download cannot block forever. "
                "Off by default."
            ),
        )
        self.sync_pass_timeout_switch.set_active(current_pass_timeout > 0)
        self.sync_pass_timeout_switch.connect("notify::active", self._on_sync_pass_timeout_enabled)
        sync.add(self.sync_pass_timeout_switch)
        self.sync_pass_timeout_row = Adw.SpinRow.new_with_range(
            float(SYNC_PASS_TIMEOUT_SECONDS_MIN),
            float(SYNC_PASS_TIMEOUT_SECONDS_MAX),
            60.0,
        )
        self.sync_pass_timeout_row.set_title(_("Pass timeout (seconds)"))
        self.sync_pass_timeout_row.set_subtitle(
            _(
                "Maximum duration of one sync pass before the watchdog fires. "
                "Range {min}–{max}; suggested {suggested} when enabling."
            ).format(
                min=SYNC_PASS_TIMEOUT_SECONDS_MIN,
                max=SYNC_PASS_TIMEOUT_SECONDS_MAX,
                suggested=SYNC_PASS_TIMEOUT_SECONDS_SUGGESTED,
            )
        )
        self.sync_pass_timeout_row.set_digits(0)
        self.sync_pass_timeout_row.set_value(
            float(current_pass_timeout or SYNC_PASS_TIMEOUT_SECONDS_SUGGESTED)
        )
        self.sync_pass_timeout_row.set_sensitive(current_pass_timeout > 0)
        self.sync_pass_timeout_row.connect("notify::value", self._on_sync_pass_timeout)
        sync.add(self.sync_pass_timeout_row)
        self._path_trigger_guard = False
        watch_ok = local_watch_available()
        systemd_ok_for_path = systemd_user_available()
        self.path_trigger_row = Adw.SwitchRow(
            title=_("Sync soon after local edits"),
            subtitle="",
        )
        self._apply_path_trigger_subtitle(
            watch_ok=watch_ok,
            systemd_ok=systemd_ok_for_path,
        )
        if not watch_ok and not systemd_ok_for_path:
            self.path_trigger_row.set_sensitive(False)
        self.path_trigger_row.set_active(
            bool(self.cfg.get("sync_path_trigger")) and (watch_ok or systemd_ok_for_path)
        )
        self.path_trigger_row.connect("notify::active", self._on_path_trigger)
        sync.add(self.path_trigger_row)
        self.sync_worker_row = Adw.ActionRow(title=_("Worker"), subtitle=_("Stopped"))
        sync_now = Gtk.Button(label=_("Sync now"), valign=Gtk.Align.CENTER)
        sync_now.connect("clicked", self._sync_now)
        self.sync_worker_row.add_suffix(sync_now)
        sync.add(self.sync_worker_row)
        self.sync_last_pass_row = Adw.ActionRow(title=_("Last successful pass"), subtitle=_("Never"))
        sync.add(self.sync_last_pass_row)
        self.sync_files_row = Adw.ActionRow(title=_("Files last pass"), subtitle=_("No completed pass yet"))
        sync.add(self.sync_files_row)
        self.sync_error_row = Adw.ActionRow(title=_("Last error"), subtitle=_("None"))
        sync.add(self.sync_error_row)
        self.sync_history_row = Adw.ActionRow(
            title=_("Recent passes"),
            subtitle=_("No history yet"),
        )
        self.sync_history_row.set_subtitle_lines(6)
        sync.add(self.sync_history_row)
        app_page.add(sync)

        pairs_group = Adw.PreferencesGroup(
            title=_("Sync pairs"),
            description=_(
                "Each pair maps one local folder to a /my-files path. The first pair is "
                "edited by Folder / Remote root / Exclude / Conflict / Direction above. "
                "Extra pairs are listed here; the worker runs enabled pairs in order under "
                "one lock."
            ),
        )
        self._sync_pairs_group = pairs_group
        self._sync_pair_rows: list[Adw.ActionRow] = []
        add_pair_row = Adw.ActionRow(title=_("Add sync pair"))
        add_pair_btn = Gtk.Button(label=_("Add"), valign=Gtk.Align.CENTER)
        add_pair_btn.connect("clicked", self._on_add_sync_pair)
        add_pair_row.add_suffix(add_pair_btn)
        pairs_group.add(add_pair_row)
        app_page.add(pairs_group)
        self._rebuild_sync_pair_rows()

        self._activity_alive = True
        self._activity_source = GLib.timeout_add_seconds(2, self._on_activity_tick)
        self.connect("closed", self._on_settings_closed)
        self._apply_activity()

        startup = Adw.PreferencesGroup(
            title=_("Startup"),
            description=_(
                "XDG autostart launches this GUI with the session so the always-on worker "
                "comes back after login. An optional systemd user timer runs one sync pass "
                "on a fixed interval without needing the window open. Both can be on together."
            ),
        )
        self.autostart_row = Adw.SwitchRow(title=_("Start with this session"))
        self.autostart_row.set_active(xdg_autostart_path().is_file())
        self.autostart_row.connect("notify::active", self._on_autostart)
        startup.add(self.autostart_row)
        self._systemd_switch_guard = False
        systemd_ok = systemd_user_available()
        self.systemd_row = Adw.SwitchRow(
            title=_("systemd user timer"),
            subtitle="",
        )
        self._apply_systemd_interval_subtitle(available=systemd_ok)
        if not systemd_ok:
            self.systemd_row.set_sensitive(False)
        self.systemd_row.set_active(bool(systemd_ok and sync_timer_is_enabled()))
        self.systemd_row.connect("notify::active", self._on_systemd_sync)
        startup.add(self.systemd_row)
        app_page.add(startup)

        window._bg(self._load_live, self._on_live, self._on_live_error)
        window._bg(self._verify_cli_checksum, self._on_cli_checksum, lambda *_: None)

        def _initial_gui_check() -> tuple[GuiReleaseInfo, InstallLayout]:
            return check_latest_gui_release(), detect_install_layout()

        def _initial_gui_done(payload: tuple[GuiReleaseInfo, InstallLayout]) -> None:
            info, layout = payload
            self._gui_install_layout = layout
            self._apply_gui_release(info)

        window._bg(_initial_gui_check, _initial_gui_done, self._on_gui_release_error)

    def _check_gui_updates(self, *_args) -> None:
        self.gui_update_row.set_subtitle(_("Checking GitHub Releases…"))

        def work() -> tuple[GuiReleaseInfo, InstallLayout]:
            return check_latest_gui_release(), detect_install_layout()

        def done(payload: tuple[GuiReleaseInfo, InstallLayout]) -> None:
            info, layout = payload
            self._gui_install_layout = layout
            self._apply_gui_release(info)

        self.window._bg(work, done, self._on_gui_release_error)

    def _apply_gui_release(self, info: GuiReleaseInfo) -> None:
        self._gui_release_info = info
        layout = self._gui_install_layout
        self.gui_version_row.set_subtitle(__version__)
        subtitle = info.status_line
        if info.update_available and not layout.can_apply and layout.reason:
            subtitle = f"{info.status_line} — {layout.reason}"
        self.gui_update_row.set_subtitle(subtitle)
        self.gui_update_row.set_tooltip_text(info.raw)
        self.gui_open_btn.set_visible(True)
        self.gui_tarball_btn.set_visible(
            bool(info.update_available and info.tarball_url and info.sha256sums_url)
        )
        can_apply = bool(
            info.update_available
            and layout.can_apply
            and info.sha256sums_url
            and (
                (layout.kind == "appimage" and info.appimage_url)
                or (layout.kind in ("user", "source") and info.tarball_url)
            )
        )
        self.gui_apply_btn.set_visible(can_apply)

    def _on_gui_release_error(self, exc: BaseException) -> None:
        self._gui_release_info = None
        self.gui_update_row.set_subtitle(str(exc)[:160])
        self.gui_open_btn.set_visible(True)
        self.gui_tarball_btn.set_visible(False)
        self.gui_apply_btn.set_visible(False)

    def _open_gui_release(self, *_args) -> None:
        info = self._gui_release_info
        url = (info.html_url if info is not None else "") or GITHUB_RELEASES_URL
        self.window.get_application()._open_url(url)

    def _download_gui_tarball(self, *_args) -> None:
        info = self._gui_release_info
        if info is None or not info.tarball_url:
            self.window._toast(_("No release tarball available"))
            return
        dest = download_folder()

        def work() -> Path:
            return download_release_tarball(info, dest)

        def done(path: Path) -> None:
            self.window._toast(_("Verified download saved to {path}").format(path=path))
            subprocess.Popen(
                ["xdg-open", str(path.parent)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )

        def failed(exc: BaseException) -> None:
            self.window._toast(str(exc)[:160])

        self.window._bg(work, done, failed)

    def _apply_gui_update_clicked(self, *_args) -> None:
        info = self._gui_release_info
        if info is None:
            self.window._toast(_("Check for GUI updates first"))
            return
        app = self.window.get_application()
        if app is not None:
            app._apply_gui_update_and_restart(info)

    def _verify_cli_checksum(self):
        return verify_proton_drive_binary()

    def _on_cli_checksum(self, result) -> None:
        if not getattr(result, "should_warn", False):
            return
        body = _(
            "The proton-drive binary at {path} does not match any SHA-512 published by Proton "
            "for Linux (digest {digest}…). This app will not replace it. Download a fresh CLI "
            "from proton.me if you did not build it yourself."
        ).format(
            path=result.path,
            digest=(result.digest[:16] if result.digest else "?"),
        )
        dialog = Adw.MessageDialog(
            transient_for=self.window,
            heading=_("CLI checksum warning"),
            body=body,
        )
        dialog.add_response("ok", _("OK"))
        dialog.add_response("download", _("Download"))
        dialog.set_response_appearance("download", Adw.ResponseAppearance.SUGGESTED)
        dialog.connect("response", self._on_checksum_dialog)
        dialog.present()

    def _on_checksum_dialog(self, dialog, response: str) -> None:
        if response == "download":
            self.window.get_application()._open_url(CLI_DOWNLOAD_URL)

    def _cli_path_text(self) -> str:
        try:
            return find_binary()
        except CliError as exc:
            return str(exc)

    def _load_live(self) -> dict:
        cli = self.window.cli
        email = self.window.email
        try:
            nodes = cli.list("/my-files")
            found = account_email(nodes)
            if found:
                email = found
        except NotLoggedIn:
            email = ""
        help_text = cli.help_text()
        return {
            "email": email,
            "version": cli.version_info(),
            "path": find_binary(),
            "quota_available": cli_help_exposes_storage_quota(help_text),
        }

    def _apply_quota_probe(self, available: bool) -> None:
        """Show real CLI probe result only — never invent used/total storage numbers."""
        if available:
            self.quota_row.set_subtitle(
                _(
                    "Official CLI help lists a quota-related command; "
                    "this app does not display values until a stable JSON API exists"
                )
            )
        else:
            self.quota_row.set_subtitle(
                _("Unavailable — official CLI has no account/storage quota command (probed 0.9.0)")
            )

    def _apply_cli_version(self, info: CliVersionInfo) -> None:
        current = info.cli_version or info.app_version or _("Unknown")
        if info.app_version and info.cli_version and info.app_version != info.cli_version:
            current = f"{info.cli_version} ({info.app_version})"
        self.cli_version_row.set_subtitle(current)
        self.cli_update_row.set_subtitle(info.status_line)
        self.cli_update_row.set_tooltip_text(info.raw)
        self._cli_download_url = info.download_url or CLI_DOWNLOAD_URL
        self.cli_download_btn.set_visible(info.update_available)
        self.cli_help_btn.set_visible(info.update_available)
        self.window.version_label.set_text(info.summary())
        self.window.version_label.set_tooltip_text(info.raw)

    def _on_live(self, payload: dict) -> None:
        email = payload.get("email") or ""
        if email:
            self.window.email = email
            self.window.account_label.set_text(
                sidebar_account_text(signed_in=True, email=email)
            )
        self.email_row.set_subtitle(email or _("Not signed in"))
        self._apply_quota_probe(bool(payload.get("quota_available")))
        info = payload.get("version")
        if isinstance(info, CliVersionInfo):
            self._apply_cli_version(info)
        else:
            parsed = parse_version_output(str(info or ""))
            self._apply_cli_version(parsed)
        self.cli_row.set_subtitle(str(payload.get("path") or self._cli_path_text()))

    def _on_live_error(self, exc: BaseException) -> None:
        if isinstance(exc, NotLoggedIn):
            self.email_row.set_subtitle(_("Not signed in"))
            self._apply_quota_probe(False)
            return
        self.quota_row.set_subtitle(str(exc)[:160])
        self.cli_version_row.set_subtitle(str(exc)[:160])
        self.cli_update_row.set_subtitle(str(exc)[:160])

    def _persist(self, **updates) -> None:
        self.cfg.update(updates)
        save_config(self.cfg)

    def _on_transfer_concurrency(self, row, _pspec) -> None:
        if self._transfer_concurrency_guard:
            return
        value = normalize_transfer_max_concurrency(row.get_value())
        if int(row.get_value()) != value:
            self._transfer_concurrency_guard = True
            row.set_value(float(value))
            self._transfer_concurrency_guard = False
        if value == normalize_transfer_max_concurrency(self.cfg.get("transfer_max_concurrency")):
            return
        self._persist(transfer_max_concurrency=value)
        self.window.transfers.set_max_concurrency(value)
        self.window._toast(
            ngettext(
                "Parallel transfers: {count} slot",
                "Parallel transfers: {count} slots",
                value,
            ).format(count=value)
        )

    def _on_drag_in_enabled(self, row, _pspec) -> None:
        if self._drag_in_guard:
            return
        enabled = bool(row.get_active())
        if enabled == bool(self.cfg.get("drag_in_enabled", True)):
            return
        self._persist(drag_in_enabled=enabled)
        self.window._toast(
            _("Drag-in upload enabled") if enabled else _("Drag-in upload disabled")
        )

    def _on_drag_out_enabled(self, row, _pspec) -> None:
        if self._drag_out_guard:
            return
        enabled = bool(row.get_active())
        if enabled == bool(self.cfg.get("drag_out_enabled")):
            return
        self._persist(drag_out_enabled=enabled)
        if enabled:
            self.window._toast(_("Drag-out enabled — My files only; drag twice (stage, then drop)"))
        else:
            self.window._clear_drag_out_staging(restore_rubberband=True)
            self.window._toast(_("Drag-out disabled"))

    def _on_theme(self, row, _pspec) -> None:
        name = ["dark", "light", "system"][int(row.get_selected())]
        self._persist(theme=name)
        apply_theme(name)

    def _on_language(self, row, _pspec) -> None:
        codes = [code for code, _label in language_choices()]
        index = int(row.get_selected())
        if index < 0 or index >= len(codes):
            return
        code = codes[index]
        if normalize_language(self.cfg.get("language")) == code:
            return
        self._persist(language=code)
        application = self.window.get_application()
        if isinstance(application, DriveApp):
            application.relaunch()

    def _on_autostart(self, row, _pspec) -> None:
        enabled = bool(row.get_active())
        _set_autostart(enabled)
        self._persist(autostart=enabled)

    def _set_systemd_row_active(self, active: bool) -> None:
        self._systemd_switch_guard = True
        self.systemd_row.set_active(active)
        self._systemd_switch_guard = False

    def _apply_systemd_interval_subtitle(self, *, available: bool | None = None) -> None:
        ok = systemd_user_available() if available is None else bool(available)
        if not ok:
            self.systemd_row.set_subtitle(_("systemd --user is not available on this session"))
            return
        seconds = normalize_sync_interval_seconds(self.cfg.get("sync_interval_seconds"))
        self.systemd_row.set_subtitle(
            _(
                "Optional. Runs one always-on pass every {seconds} seconds via systemctl --user, "
                "alongside XDG autostart. Requires a systemd user session. Interval comes from "
                "Always-on folder → Sync interval."
            ).format(seconds=seconds)
        )

    def _on_sync_interval(self, row, _pspec) -> None:
        if self._sync_interval_guard:
            return
        seconds = normalize_sync_interval_seconds(row.get_value())
        if int(row.get_value()) != seconds:
            self._sync_interval_guard = True
            row.set_value(float(seconds))
            self._sync_interval_guard = False
        if seconds == normalize_sync_interval_seconds(self.cfg.get("sync_interval_seconds")):
            return
        self._persist(sync_interval_seconds=seconds)
        self._apply_systemd_interval_subtitle()
        if bool(self.cfg.get("sync_systemd")) and self.systemd_row.get_active():
            result = set_sync_systemd(True, interval_seconds=seconds)
            if not result.get("ok") and result.get("available"):
                detail = str(result.get("message") or _("Could not update systemd timer"))
                self.window._toast(_("systemd timer failed: {error}").format(error=detail[:120]))
            elif result.get("ok"):
                self.window._toast(
                    _("systemd timer interval set to {seconds}s").format(seconds=seconds)
                )

    def _on_sync_pass_timeout_enabled(self, row, _pspec) -> None:
        if self._sync_pass_timeout_guard:
            return
        enabled = bool(row.get_active())
        current = normalize_sync_pass_timeout_seconds(self.cfg.get("sync_pass_timeout_seconds"))
        if enabled:
            seconds = current if current > 0 else SYNC_PASS_TIMEOUT_SECONDS_SUGGESTED
            self._sync_pass_timeout_guard = True
            self.sync_pass_timeout_row.set_sensitive(True)
            self.sync_pass_timeout_row.set_value(float(seconds))
            self._sync_pass_timeout_guard = False
            if seconds != current:
                self._persist(sync_pass_timeout_seconds=seconds)
            return
        self._sync_pass_timeout_guard = True
        self.sync_pass_timeout_row.set_sensitive(False)
        self._sync_pass_timeout_guard = False
        if current != 0:
            self._persist(sync_pass_timeout_seconds=0)

    def _on_sync_pass_timeout(self, row, _pspec) -> None:
        if self._sync_pass_timeout_guard:
            return
        if not self.sync_pass_timeout_switch.get_active():
            return
        seconds = normalize_sync_pass_timeout_seconds(row.get_value())
        if seconds <= 0:
            seconds = SYNC_PASS_TIMEOUT_SECONDS_SUGGESTED
        if int(row.get_value()) != seconds:
            self._sync_pass_timeout_guard = True
            row.set_value(float(seconds))
            self._sync_pass_timeout_guard = False
        if seconds == normalize_sync_pass_timeout_seconds(self.cfg.get("sync_pass_timeout_seconds")):
            return
        self._persist(sync_pass_timeout_seconds=seconds)

    def _on_systemd_sync(self, row, _pspec) -> None:
        if self._systemd_switch_guard:
            return
        enabled = bool(row.get_active())
        if enabled and not systemd_user_available():
            self._set_systemd_row_active(False)
            self.window._toast(_("systemd --user is not available on this session"))
            return
        interval = normalize_sync_interval_seconds(self.cfg.get("sync_interval_seconds"))
        result = set_sync_systemd(enabled, interval_seconds=interval)
        if enabled and not result.get("ok"):
            self._set_systemd_row_active(False)
            self._persist(sync_systemd=False)
            detail = str(result.get("message") or _("Could not enable systemd timer"))
            self.window._toast(_("systemd timer failed: {error}").format(error=detail[:120]))
            return
        self._persist(sync_systemd=bool(enabled and result.get("ok")))
        self._apply_systemd_interval_subtitle()
        if enabled:
            self.window._toast(_("systemd user timer enabled"))
        else:
            self.window._toast(_("systemd user timer disabled"))

    def _set_path_trigger_row_active(self, active: bool) -> None:
        self._path_trigger_guard = True
        self.path_trigger_row.set_active(active)
        self._path_trigger_guard = False

    def _apply_path_trigger_subtitle(
        self,
        *,
        watch_ok: bool | None = None,
        systemd_ok: bool | None = None,
    ) -> None:
        gio_ok = local_watch_available() if watch_ok is None else bool(watch_ok)
        sys_ok = systemd_user_available() if systemd_ok is None else bool(systemd_ok)
        if not gio_ok and not sys_ok:
            self.path_trigger_row.set_subtitle(
                _("Local path watching is not available on this session")
            )
            return
        parts = [
            _(
                "Optional. After edits under the always-on folder, wait {seconds}s then "
                "run a sync pass without waiting for the fixed interval."
            ).format(seconds=PATH_TRIGGER_DEBOUNCE_SECONDS)
        ]
        if gio_ok:
            parts.append(_("Uses recursive inotify while this app is running."))
        if sys_ok:
            parts.append(
                _(
                    "Also installs a systemd --user path unit for the folder root and "
                    "immediate subfolders only (systemd cannot watch deeply nested paths). "
                    "Keep this app open for deep trees, or wait for the sync interval. "
                    "The path unit is rewritten when the always-on folder changes."
                )
            )
        elif not gio_ok:
            parts.append(_("systemd --user is not available; path unit skipped."))
        self.path_trigger_row.set_subtitle(" ".join(parts))

    def _on_path_trigger(self, row, _pspec) -> None:
        if self._path_trigger_guard:
            return
        enabled = bool(row.get_active())
        watch_ok = local_watch_available()
        systemd_ok = systemd_user_available()
        if enabled and not watch_ok and not systemd_ok:
            self._set_path_trigger_row_active(False)
            self.window._toast(_("Local path watching is not available on this session"))
            return
        folder = str(self.cfg.get("sync_folder") or configured_sync_folder())
        Path(folder).expanduser().mkdir(parents=True, exist_ok=True)
        folders = sync_pair_local_paths(self.cfg, enabled_only=True)
        systemd_result: dict | None = None
        if enabled:
            if systemd_ok:
                systemd_result = set_sync_path_trigger(True, folders=folders)
                if not systemd_result.get("ok") and not watch_ok:
                    self._set_path_trigger_row_active(False)
                    self._persist(sync_path_trigger=False)
                    detail = str(
                        systemd_result.get("message") or _("Could not enable path trigger")
                    )
                    self.window._toast(
                        _("Path trigger failed: {error}").format(error=detail[:120])
                    )
                    return
            self._persist(sync_path_trigger=True)
            application = self.window.get_application()
            if isinstance(application, DriveApp):
                application.refresh_path_trigger_watch()
            self._apply_path_trigger_subtitle(watch_ok=watch_ok, systemd_ok=systemd_ok)
            if systemd_result and not systemd_result.get("ok") and watch_ok:
                self.window._toast(
                    _("Path trigger on (inotify only; systemd path unit unavailable)")
                )
            else:
                self.window._toast(_("Sync soon after local edits enabled"))
            return
        if systemd_ok or sync_path_unit_is_enabled() or sync_systemd_path_unit_path().is_file():
            set_sync_path_trigger(False)
        self._persist(sync_path_trigger=False)
        application = self.window.get_application()
        if isinstance(application, DriveApp):
            application.refresh_path_trigger_watch()
        self._apply_path_trigger_subtitle(watch_ok=watch_ok, systemd_ok=systemd_ok)
        self.window._toast(_("Sync soon after local edits disabled"))

    def _choose_download(self, *_args) -> None:
        dialog = Gtk.FileDialog(title=_("Download folder"))
        dialog.select_folder(self.window, None, self._on_download_chosen)

    def _on_download_chosen(self, dialog, result) -> None:
        try:
            folder = dialog.select_folder_finish(result)
        except GLib.Error:
            return
        if folder is None or not folder.get_path():
            return
        path = folder.get_path()
        self._persist(download_folder=path)
        self.download_row.set_subtitle(path)

    def _choose_sync(self, *_args) -> None:
        dialog = Gtk.FileDialog(title=_("Always-on folder"))
        dialog.select_folder(self.window, None, self._on_sync_chosen)

    def _on_sync_chosen(self, dialog, result) -> None:
        try:
            folder = dialog.select_folder_finish(result)
        except GLib.Error:
            return
        if folder is None or not folder.get_path():
            return
        path = folder.get_path()
        self._persist(sync_folder=path)
        self.sync_folder_row.set_subtitle(path)
        Path(path).mkdir(parents=True, exist_ok=True)
        if bool(self.cfg.get("sync_path_trigger")):
            if systemd_user_available():
                set_sync_path_trigger(True, folders=sync_pair_local_paths(self.cfg, enabled_only=True))
            application = self.window.get_application()
            if isinstance(application, DriveApp):
                application.refresh_path_trigger_watch()
        if bool(self.cfg.get("sync_enabled")):
            self._run_sync_preview(
                confirm_label=_("Sync now"),
                on_confirm=self._start_sync_after_preview,
            )
        self._rebuild_sync_pair_rows()

    def _on_sync_exclude_apply(self, row: Adw.EntryRow) -> None:
        text = str(row.get_text() or "").strip()
        if text == str(self.cfg.get("sync_exclude") or "").strip():
            return
        self._persist(sync_exclude=text)
        if bool(self.cfg.get("sync_enabled")):
            application = self.window.get_application()
            if isinstance(application, DriveApp):
                application.start_sync_now()
                self._apply_activity()

    def _on_sync_remote_apply(self, row: Adw.EntryRow) -> None:
        from .config import normalize_sync_remote_root

        normalized = normalize_sync_remote_root(row.get_text())
        row.set_text(normalized)
        if normalized == str(self.cfg.get("sync_remote_root") or "/my-files"):
            return
        self._persist(sync_remote_root=normalized)
        if bool(self.cfg.get("sync_enabled")):
            self._run_sync_preview(
                confirm_label=_("Sync now"),
                on_confirm=self._start_sync_after_preview,
            )

    def _on_sync_conflict_policy(self, row, _pspec) -> None:
        policy = "rename" if int(row.get_selected()) == 1 else "skip"
        if policy == normalize_sync_conflict_policy(self.cfg.get("sync_conflict_policy")):
            return
        self._persist(sync_conflict_policy=policy)
        if bool(self.cfg.get("sync_enabled")):
            application = self.window.get_application()
            if isinstance(application, DriveApp):
                application.start_sync_now()
                self._apply_activity()

    def _on_sync_direction(self, row, _pspec) -> None:
        index = int(row.get_selected())
        direction = ("bidirectional", "upload-only", "download-only")[index] if 0 <= index <= 2 else "bidirectional"
        if direction == normalize_sync_direction(self.cfg.get("sync_direction")):
            return
        self._persist(sync_direction=direction)
        if bool(self.cfg.get("sync_enabled")):
            application = self.window.get_application()
            if isinstance(application, DriveApp):
                application.start_sync_now()
                self._apply_activity()

    def _set_sync_switch_active(self, active: bool) -> None:
        self._sync_switch_guard = True
        self.sync_switch.set_active(active)
        self._sync_switch_guard = False

    def _run_sync_preview(
        self,
        *,
        confirm_label: str,
        on_confirm,
        offer_seed: bool = False,
    ) -> None:
        """List remote + local children and show counts before enable or path-change sync."""
        if self._sync_preview_busy:
            return
        self._sync_preview_busy = True
        Path(str(self.cfg.get("sync_folder") or configured_sync_folder())).expanduser().mkdir(parents=True, exist_ok=True)
        self.sync_worker_row.set_subtitle(_("Previewing…"))
        cfg = dict(self.cfg)

        def work():
            return preview_pass(cfg=cfg, cli=self.window.cli)

        def done(preview: dict) -> None:
            self._sync_preview_busy = False
            self._apply_activity()
            downloads = int(preview.get("download_count") or 0)
            uploads = int(preview.get("upload_count") or 0)
            self.sync_files_row.set_subtitle(
                _("Preview: {pull} remote, {push} local").format(pull=downloads, push=uploads)
            )
            dialog = Adw.MessageDialog(
                transient_for=self.window,
                heading=_("Always-on folder preview"),
                body=format_preview_message(preview, offer_seed=offer_seed),
            )
            dialog.add_response("cancel", _("Cancel"))
            if offer_seed:
                dialog.add_response("seed", _("Assume already synced"))
            dialog.add_response("confirm", confirm_label)
            dialog.set_default_response("confirm")
            dialog.set_response_appearance("confirm", Adw.ResponseAppearance.SUGGESTED)
            dialog.connect(
                "response",
                self._on_sync_preview_response,
                on_confirm,
                offer_seed,
            )
            dialog.present()

        def failed(exc: BaseException) -> None:
            self._sync_preview_busy = False
            self._apply_activity()
            if isinstance(exc, NotLoggedIn):
                self.window._toast(_("Sign in required for always-on preview"))
            else:
                self.window._toast(_("Always-on preview failed: {error}").format(error=str(exc)[:120]))

        self.window._bg(work, done, failed)

    def _on_sync_preview_response(
        self,
        _dialog,
        response: str,
        on_confirm,
        offer_seed: bool = False,
    ) -> None:
        if response == "seed" and offer_seed:
            self._seed_then_enable()
            return
        if response != "confirm":
            self._apply_activity()
            return
        on_confirm()

    def _enable_sync_after_preview(self) -> None:
        Path(str(self.cfg.get("sync_folder") or configured_sync_folder())).expanduser().mkdir(parents=True, exist_ok=True)
        _set_autostart(True)
        self._persist(sync_enabled=True, autostart=True, sync_paused=False)
        self._set_sync_switch_active(True)
        self._set_sync_pause_row_active(False)
        self.sync_pause_row.set_sensitive(True)
        if not self.autostart_row.get_active():
            self.autostart_row.set_active(True)
        application = self.window.get_application()
        if isinstance(application, DriveApp):
            application.refresh_path_trigger_watch()
            application.start_sync_now()
            application._refresh_sync_label()
            if application._tray is not None:
                application._tray.set_sync_paused(False, enabled=True)
        self._apply_activity()

    def _seed_then_enable(self) -> None:
        """Seed delta fingerprints, then enable always-on without a bulk first pass."""
        if self._sync_preview_busy:
            return
        self._sync_preview_busy = True
        Path(str(self.cfg.get("sync_folder") or configured_sync_folder())).expanduser().mkdir(
            parents=True, exist_ok=True
        )
        self.sync_worker_row.set_subtitle(_("Seeding…"))
        cfg = dict(self.cfg)

        def work():
            return seed_sync_delta(cfg=cfg, cli=self.window.cli)

        def done(result: dict) -> None:
            self._sync_preview_busy = False
            self._enable_sync_after_preview()
            self.window._toast(format_seed_message(result))

        def failed(exc: BaseException) -> None:
            self._sync_preview_busy = False
            self._apply_activity()
            if isinstance(exc, NotLoggedIn):
                self.window._toast(_("Sign in required to assume already synced"))
            else:
                self.window._toast(
                    _("Assume already synced failed: {error}").format(error=str(exc)[:120])
                )

        self.window._bg(work, done, failed)

    def _on_sync_seed(self, *_args) -> None:
        """Explicit Settings control: seed delta from current local+remote state."""
        if self._sync_preview_busy:
            return
        self._sync_preview_busy = True
        Path(str(self.cfg.get("sync_folder") or configured_sync_folder())).expanduser().mkdir(
            parents=True, exist_ok=True
        )
        self.sync_worker_row.set_subtitle(_("Seeding…"))
        cfg = dict(self.cfg)

        def work():
            return seed_sync_delta(cfg=cfg, cli=self.window.cli)

        def done(result: dict) -> None:
            self._sync_preview_busy = False
            self._apply_activity()
            self.window._toast(format_seed_message(result))

        def failed(exc: BaseException) -> None:
            self._sync_preview_busy = False
            self._apply_activity()
            if isinstance(exc, NotLoggedIn):
                self.window._toast(_("Sign in required to assume already synced"))
            else:
                self.window._toast(
                    _("Assume already synced failed: {error}").format(error=str(exc)[:120])
                )

        self.window._bg(work, done, failed)

    def _start_sync_after_preview(self) -> None:
        application = self.window.get_application()
        if isinstance(application, DriveApp):
            application.start_sync_now()
            application._refresh_sync_label()
        self._apply_activity()

    def _on_sync_enabled(self, row, _pspec) -> None:
        if self._sync_switch_guard:
            return
        enabled = bool(row.get_active())
        application = self.window.get_application()
        if enabled:
            # Revert until the dry-run preview is confirmed (or assume-synced).
            self._set_sync_switch_active(False)
            self._run_sync_preview(
                confirm_label=_("Enable"),
                on_confirm=self._enable_sync_after_preview,
                offer_seed=True,
            )
            return
        self._persist(sync_enabled=False)
        if isinstance(application, DriveApp):
            application._stop_sync_worker()
            application.refresh_path_trigger_watch()
            application._refresh_sync_label()
            if application._tray is not None:
                application._tray.set_sync_paused(False, enabled=False)
        mark_worker_stopped()
        self._set_sync_pause_row_active(False)
        self.sync_pause_row.set_sensitive(False)
        self._apply_activity()

    def _sync_now(self, *_args) -> None:
        Path(str(self.cfg.get("sync_folder") or configured_sync_folder())).expanduser().mkdir(parents=True, exist_ok=True)
        if not bool(self.cfg.get("sync_enabled")):
            # Triggers dry-run preview via _on_sync_enabled, then enables.
            self.sync_switch.set_active(True)
            return
        application = self.window.get_application()
        if isinstance(application, DriveApp):
            application.start_sync_now()
        self._apply_activity()

    def _apply_activity(self) -> None:
        snap = activity_snapshot()
        worker = str(snap["worker"])
        application = self.window.get_application()
        if isinstance(application, DriveApp):
            proc = application._sync_proc
            if snap["enabled"] and not snap.get("paused") and proc is not None and proc.poll() is None and not snap["running"]:
                worker = _("Running (pid {pid})").format(pid=proc.pid)
            application._refresh_sync_label()
        self.sync_worker_row.set_subtitle(worker)
        self.sync_last_pass_row.set_subtitle(str(snap["last_success"]))
        files = str(snap["files"])
        if snap.get("last_timeout"):
            files = _("{files}; last pass timed out").format(files=files)
        self.sync_files_row.set_subtitle(files)
        self.sync_error_row.set_subtitle(str(snap["last_error"]))
        history_lines = list(snap.get("history_lines") or [])
        if history_lines:
            self.sync_history_row.set_subtitle("\n".join(history_lines[:8]))
        else:
            self.sync_history_row.set_subtitle(_("No history yet"))
        self.sync_pause_row.set_sensitive(bool(snap.get("enabled")))

    def _on_sync_paused(self, row, _pspec) -> None:
        if self._sync_pause_guard:
            return
        paused = bool(row.get_active())
        application = self.window.get_application()
        if isinstance(application, DriveApp):
            application.set_sync_paused(paused)
        else:
            self._persist(sync_paused=paused)
        self.cfg = load_config()
        self._apply_activity()

    def _set_sync_pause_row_active(self, active: bool) -> None:
        self._sync_pause_guard = True
        self.sync_pause_row.set_active(active)
        self._sync_pause_guard = False

    def _rebuild_sync_pair_rows(self) -> None:
        for row in getattr(self, "_sync_pair_rows", []):
            self._sync_pairs_group.remove(row)
        self._sync_pair_rows = []
        pairs = ensure_sync_pairs(self.cfg)
        for index, pair in enumerate(pairs):
            local = str(pair.get("local_path") or "")
            remote = str(pair.get("remote_root") or "/my-files")
            title = _("Pair {n}").format(n=index + 1)
            if index == 0:
                title = _("Primary pair")
            row = Adw.ActionRow(
                title=title,
                subtitle=f"{local} ↔ {remote}",
            )
            enabled = Gtk.Switch(valign=Gtk.Align.CENTER)
            enabled.set_active(bool(pair.get("enabled", True)))
            enabled.connect("notify::active", self._on_pair_enabled, pair.get("id"))
            row.add_suffix(enabled)
            if index > 0:
                remove_btn = Gtk.Button(label=_("Remove"), valign=Gtk.Align.CENTER)
                remove_btn.connect("clicked", self._on_remove_sync_pair, pair.get("id"))
                row.add_suffix(remove_btn)
            edit_btn = Gtk.Button(label=_("Edit"), valign=Gtk.Align.CENTER)
            edit_btn.connect("clicked", self._on_edit_sync_pair, pair.get("id"))
            row.add_suffix(edit_btn)
            self._sync_pairs_group.add(row)
            self._sync_pair_rows.append(row)

    def _pairs_from_cfg(self) -> list[dict]:
        return ensure_sync_pairs(self.cfg)

    def _save_pairs(self, pairs: list[dict]) -> None:
        self._persist(sync_pairs=pairs)
        self.cfg = load_config()
        self.sync_folder_row.set_subtitle(str(self.cfg.get("sync_folder") or ""))
        self.sync_remote_row.set_text(str(self.cfg.get("sync_remote_root") or "/my-files"))
        self.sync_exclude_row.set_text(str(self.cfg.get("sync_exclude") or ""))
        self._rebuild_sync_pair_rows()
        application = self.window.get_application()
        if isinstance(application, DriveApp):
            application.refresh_path_trigger_watch()
            if bool(self.cfg.get("sync_path_trigger")) and systemd_user_available():
                set_sync_path_trigger(True, folders=sync_pair_local_paths(self.cfg, enabled_only=True))

    def _on_pair_enabled(self, switch, _pspec, pair_id: str) -> None:
        pairs = self._pairs_from_cfg()
        for pair in pairs:
            if pair.get("id") == pair_id:
                pair["enabled"] = bool(switch.get_active())
                break
        self._save_pairs(pairs)

    def _on_remove_sync_pair(self, _btn, pair_id: str) -> None:
        pairs = [pair for pair in self._pairs_from_cfg() if pair.get("id") != pair_id]
        if not pairs:
            pairs = [empty_sync_pair(pair_id="default")]
        self._save_pairs(pairs)
        self.window._toast(_("Sync pair removed"))

    def _on_add_sync_pair(self, *_args) -> None:
        self._edit_sync_pair_dialog(None)

    def _on_edit_sync_pair(self, _btn, pair_id: str) -> None:
        pairs = self._pairs_from_cfg()
        target = next((pair for pair in pairs if pair.get("id") == pair_id), None)
        self._edit_sync_pair_dialog(target)

    def _edit_sync_pair_dialog(self, pair: dict | None) -> None:
        creating = pair is None
        current = dict(pair) if pair is not None else empty_sync_pair()
        dialog = Adw.MessageDialog(
            transient_for=self.window,
            heading=_("Add sync pair") if creating else _("Edit sync pair"),
            body=_("Local folder and remote /my-files path for this pair."),
        )
        dialog.add_response("cancel", _("Cancel"))
        dialog.add_response("save", _("Save"))
        dialog.set_default_response("save")
        dialog.set_response_appearance("save", Adw.ResponseAppearance.SUGGESTED)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.set_margin_top(8)
        local_entry = Gtk.Entry()
        local_entry.set_placeholder_text(_("Local folder path"))
        local_entry.set_text(str(current.get("local_path") or ""))
        remote_entry = Gtk.Entry()
        remote_entry.set_placeholder_text("/my-files/…")
        remote_entry.set_text(str(current.get("remote_root") or "/my-files"))
        exclude_entry = Gtk.Entry()
        exclude_entry.set_placeholder_text(_("Exclude patterns (optional)"))
        exclude_entry.set_text(str(current.get("exclude") or ""))
        box.append(Gtk.Label(label=_("Local folder"), xalign=0))
        box.append(local_entry)
        box.append(Gtk.Label(label=_("Remote root"), xalign=0))
        box.append(remote_entry)
        box.append(Gtk.Label(label=_("Exclude"), xalign=0))
        box.append(exclude_entry)
        dialog.set_extra_child(box)

        def on_response(_dialog, response: str) -> None:
            if response != "save":
                return
            local = str(local_entry.get_text() or "").strip()
            remote = normalize_sync_remote_root(remote_entry.get_text())
            if not local:
                self.window._toast(_("Local folder is required"))
                return
            Path(local).expanduser().mkdir(parents=True, exist_ok=True)
            updated = empty_sync_pair(
                pair_id=str(current.get("id") or ""),
                local_path=local,
                remote_root=remote,
                enabled=bool(current.get("enabled", True)),
                exclude=str(exclude_entry.get_text() or ""),
                conflict_policy=current.get("conflict_policy") or self.cfg.get("sync_conflict_policy"),
                direction=current.get("direction") or self.cfg.get("sync_direction"),
            )
            pairs = self._pairs_from_cfg()
            if creating:
                pairs.append(updated)
            else:
                for index, item in enumerate(pairs):
                    if item.get("id") == updated["id"]:
                        pairs[index] = updated
                        break
                else:
                    pairs.append(updated)
            self._save_pairs(pairs)
            self.window._toast(_("Sync pair saved"))

        dialog.connect("response", on_response)
        dialog.present()

    def _on_activity_tick(self) -> bool:
        if not self._activity_alive:
            self._activity_source = 0
            return False
        self._apply_activity()
        if not self._activity_alive:
            self._activity_source = 0
            return False
        return True

    def _on_settings_closed(self, *_args) -> None:
        self._activity_alive = False
        source = getattr(self, "_activity_source", 0) or 0
        if source:
            GLib.source_remove(source)
            self._activity_source = 0

    def _choose_cli(self, *_args) -> None:
        dialog = Gtk.FileDialog(title=_("Official proton-drive binary"))
        dialog.open(self.window, None, self._on_cli_chosen)

    def _on_cli_chosen(self, dialog, result) -> None:
        try:
            file = dialog.open_finish(result)
        except GLib.Error:
            return
        if file is None or not file.get_path():
            return
        path = file.get_path()
        if not Path(path).is_file():
            return
        self._persist(cli_path=path)
        self.window.cli = ProtonDriveCli(path)
        self.cli_row.set_subtitle(path)
        self.window._bg(self.window.cli.version_info, self._apply_cli_version)
        self.window._bg(
            lambda: verify_proton_drive_binary(path, force=True),
            self._on_cli_checksum,
            lambda *_: None,
        )

    def _sign_out(self, *_args) -> None:
        def work():
            self.window.cli.logout()
            return True

        def done(_ok) -> None:
            self.window.email = ""
            self.email_row.set_subtitle(_("Not signed in"))
            self.window.account_label.set_text(sidebar_account_text(signed_in=False))
            self.window.reload()
            self.close()

        self.window._bg(work, done)


def main() -> int:
    from .i18n import install as install_i18n

    install_i18n()
    Adw.init()
    apply_gtk_direction()
    os.environ.setdefault("ADW_DISABLE_PORTAL", "0")
    apply_theme()
    app = DriveApp()
    return app.run()
