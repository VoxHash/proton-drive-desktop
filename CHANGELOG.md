# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [1.22.0] — 2026-12-12

### Added

- **AUR packaging path**: `packaging/arch/PKGBUILD` now installs from the GitHub Release source tarball with a pinned SHA-256 (no `git`/`SKIP`), ships `.SRCINFO`, and adds `scripts/aur-publish.sh` / `make aur-publish` plus `scripts/aur-sync-sums.sh` to sync `pkgver` after each release. GUI only — optdepends on AUR `proton-drive-cli` / `proton-drive-cli-bin`; never vendors the official CLI.

### Changed

- README and `docs/installation.md` document Arch/AUR install and the publish/sync helpers

## [1.21.0] — 2026-12-12

### Added

- **Apply update & restart** for this GUI (Help → Check for GUI updates; Settings → Application → This GUI): after GitHub Releases check + SHA-256 verify, replaces a `~/.local` user-install from the release source tarball or swaps the running AppImage, then relaunches one instance. Never touches the official `proton-drive` CLI. System/`.deb` installs cannot elevate silently — Apply stays unavailable and Open release / Download source remain.

### Changed

- GUI update dialog and Settings buttons: **Apply & restart** is primary when the layout supports it; **Download source** and **Open release** stay as secondary fallbacks

## [1.20.0] — 2026-12-12

### Added

- **Guided installer** (`scripts/guided-install.sh`, also `./install.sh --guided`): Linux interactive / `--method=user|appimage|deb` wrapper around existing cold-install paths. Downloads GitHub Release assets when needed, verifies `SHA256SUMS` before use, never elevates silently (`.deb` asks before `sudo dpkg -i`), keeps optional CLI fetch inside `./install.sh` (Proton SHA-512 only). Not a Windows-style `.exe`.

### Changed

- README and `docs/installation.md` document the guided installer as the recommended cold-install path alongside one-shot `./install.sh`
- ROADMAP distribution: guided installer marked done; Apply update & restart remains next

## [1.19.10] — 2026-12-10

### Fixed

- Use character-class glob escaping (`[[]`, `[]]`, `[*]`, `[?]`) in `escape_cli_local_path()` instead of backslash escapes, and leave parentheses untouched, matching the official `proton-drive` CLI's Bun `fs.promises.glob` / `lstat` path resolution
- Promote actionable CLI error lines above `Transfer summary:` in `run_transfer()` so notifications and Settings last-error summaries show the actual failure reason instead of truncating at `Transfer summary:`

## [1.19.9] — 2026-12-09

### Fixed

- Escape glob metacharacters (`[`, `]`, `(`, `)`, `{`, `}`, `*`, `?`, `\`) in literal local paths passed to `proton-drive filesystem upload` and `proton-drive photo upload`, preventing `No paths matched` failures on filenames or directories containing brackets or parentheses
- Match exact literal names before `fnmatch` in always-on sync exclude rules so excluded names containing brackets match reliably

## [1.19.8] — 2026-12-05

### Fixed

- Sidebar transfer chrome: collapse duplicate status into one short summary (`2 running`) plus a single filename+percent line; show a clear `Gtk.ProgressBar` trough (no overlay text); compact Cancel/Clear buttons that fit the narrow sidebar; consistent one-decimal percent; ellipsize labels; hide idle chrome when the queue is empty

## [1.19.7] — 2026-12-05

### Added

- Folder upload / drag-in respects project ignore rules when the selected directory is a git work tree or carries ignore files: `.gitignore`, `.ignore`, `.git/info/exclude`, and (when `git` is available) `core.excludesFile`. Enumeration prefers `git ls-files -co --exclude-standard`; a pure fallback walker runs when git cannot enumerate. Always-on sync exclude globs are unchanged.
- Opsec hard rule: `.git/` contents are never uploaded (even if a negation rule would re-include them). Count-only toast when paths are skipped — no ignored filenames in the notification.

## [1.19.6] — 2026-12-05

### Added

- In-app browse history (session-only back + forward stacks of remote path / section / crumbs; never persisted to disk)
- Mouse Forward (X11/Wayland button 9) → history forward; mouse Back (button 8) → history back
- Alt+Right → history forward

### Changed

- Nautilus-style navigation: Alt+Left / toolbar Back / mouse Back = history back; Alt+Up = parent folder (1.19.5 bound Alt+Left to go-up)

## [1.19.5] — 2026-12-05

### Changed

- Active transfer UI (filename + progress + Cancel / Clear queue) moves to the **bottom of the left sidebar** under Account / CLI / always-on status; the main file list no longer hosts a full-width transfer strip. Window footer still shows `N items` only (no email in transfer chrome; filenames still truncate ~22 chars)

### Added

- Keyboard shortcuts for real window actions: Ctrl+F search, Ctrl+A select all, F5 / Ctrl+R refresh, Alt+Left / Alt+Up go up, Ctrl+Shift+N new folder, Ctrl+U upload, Ctrl+Shift+S download, Ctrl+1 list / Ctrl+2 grid, Ctrl+Shift+Escape cancel transfer (Escape still closes search first, then cancels an active transfer). Enter / F2 / Delete|Backspace unchanged on the file list
- Mouse: Back button (X11/Wayland button 8) goes up; middle-click opens the item under the pointer. Forward (button 9) skipped — no forward history stack

## [1.19.4] — 2026-12-05

### Fixed

- Folder item count (`N items`) lives in the window **footer** bar (bottom-most chrome), not stacked above/into the transfer strip during uploads
- Transfer progress bar truncates long filenames to about 20–25 characters (keeps extension when possible); percent and size after the em dash stay unchanged

## [1.19.3] — 2026-12-05

### Fixed

- Sidebar shows the signed-in email again (footer remains email-free: item counts / transfer status only)
- Single-file transfer strip no longer stacks a second `{n} items` title under the listing footer; progress bar keeps filename + percent + Cancel
- Upload toolbar icon is `folder-upload-symbolic` (same tray style as Download, arrow up), shipped under `data/icons` because Adwaita omits the upload twin

## [1.19.2] — 2026-12-05

### Fixed

- Footer status no longer appends the account email (`N items` / transfer status only); sidebar shows **Account** instead of the address (Settings → Account still shows the live email)
- Upload toolbar icon uses `document-send-symbolic` (send/upload) instead of the floppy-disk `document-save-symbolic`

### Changed

- Transfer strip titles use a short `{n} items` form instead of `Uploading {n} item(s)` / long download prefixes
- While toolbar uploads run, listing reload stays quiet (no full-page busy overlay); in-flight basenames appear as dimmed **Uploading…** rows from the real transfer queue; each successful upload quietly refreshes/merges the current folder listing

## [1.19.1] — 2026-12-05

### Fixed

- Single-file uploads no longer stack duplicate progress captions: the transfer strip keeps one job/queue label and one progress-bar percent (status bar is not mirrored with the same percent string)

### Added

- Clickable list headers for **Name** / **Modified** / **Size**: client-side sort of the already-loaded listing only (no new CLI APIs). Preference stored in `gui.json` as `list_sort_column` / `list_sort_direction`. Grid view uses the same sorted model; folders/albums/days stay first

## [1.19.0] — 2026-11-29

### Added

- **GUI updates** (Help → Check for GUI updates; Settings → Application → This GUI): query GitHub Releases over HTTPS, compare to local `__version__`, open the release page, or optionally download the source tarball after SHA-256 verify. Not silent auto-install; not Proton CLI updates. No custom CDN.
- Opsec-safe README screenshots under `docs/images/` (empty Shared with me, Photos timeline, search/grid chrome with names redacted, Settings Account/Application); prior assets remain purged from history (1.15.3)

### Fixed

- About → Legal: use custom MIT license text so Adw no longer shows “See the The MIT License (MIT)”; copyright, no-warranty, VoxHash Technologies / Proton AG trademark, and GUI≠CLI messaging stay aligned with `LICENSE`

### Changed

- Packaging maintainer contact is `contact@voxhash.dev` (PKGBUILD, Debian `control.in`, deb changelog) instead of a private GitHub noreply address

## [1.18.2] — 2026-10-24

### Changed

- List and grid views use richer MIME / extension themed icons (epub, fonts, ISO/DMG, Python, archives, drawings, torrents, and more) from listing ``mediaType`` and filename — still no pixel image previews

### Caveats

- **Pixel thumbnails deferred (opsec):** live official CLI 0.9.0 has no thumbnail/preview download command (upload-only ``--skip-thumbnails``; SDK strings exist but are not a public CLI API). Listing / ``filesystem info`` expose ``mediaType`` only. This app does **not** download every file in a folder to generate thumbs. When Proton ships a CLI-native preview, list/grid can adopt it with a local clearable cache.

## [1.18.1] — 2026-10-23

### Fixed

- **Open** and **Download** no longer do the same thing: folders/albums/days **Open** navigates; files/photos **Open** downloads (if needed) then launches with the default app (`Gio.AppInfo` / `xdg-open`). **Download** only saves to the download folder and opens that folder when the queue goes idle

## [1.18.0] — 2026-10-23

### Added

- Independent Settings toggles: **Enable drag files in (upload)** (default **ON**) and **Enable drag files out (to file manager)** (default **OFF**)
- Deep name search (Ctrl+F scope): walk My files / Shared / current subtree with official `filesystem list` only — progress, cancel, name match; no content index
- Glass-style CSS overlays on header, sidebar, transfer strip, and search chrome (Proton dark base retained)

### Changed

- Header toolbar cleaned up: keep back / search / view / menu / new / upload / download / refresh (+ trash-section empty/delete-permanent). Rename, copy, move, share, open, trash, and properties are **right-click** (icon + label)
- Context menu actions use recognizable symbolic icons with tooltips

### Caveats

- Deep search is best-effort and slow on large trees (one CLI list per folder; fair-use rate limits). Not a content search engine.
- Drag-out remains opt-in and risky on some compositors

## [1.17.0] — 2026-10-23

### Added

- Settings / Help **Account takeout** wizard: choose official CLI sections (`my-files`, `devices`, `photos`, `revisions`), pick a local folder, run real `proton-drive takeout run` (no fake data; does not change the account)
- Opt-in **drag files to file manager** from My files (Settings → Downloads, **default OFF**): first drag stages a download via the transfer queue; second drag offers `Gdk.FileList` from staging. `DragSource::prepare` never blocks or pumps GDK; rubberband is disabled while pressing an item (empty-space multi-select unchanged)

### Changed

- Documented residual drag-out risk (some compositors/file managers may leave copies under `/tmp` staging — use toolbar Download if that happens)
- ROADMAP: takeout wizard and opt-in drag-out marked done with caveats

## [1.16.0] — 2026-10-23

### Added

- Parallel toolbar uploads/downloads: up to **2** owned `proton-drive` CLI processes by default (Settings → Downloads → Parallel transfers, range 1–4) so different remote paths / local destinations can transfer at once while you keep browsing
- Bottom transfer strip (progress, Cancel, Clear queue) so transfers no longer replace the file list with a full-page spinner

### Changed

- `TransferQueue` and `ProtonDriveCli.run_transfer` track multiple process trees; Cancel kills every active owned tree
- Documented why a Rust/Go/Zig/C helper (and a full native GUI rewrite) is deferred: crypto/network cost stays inside Proton’s Bun CLI; raising Python-side CLI concurrency is the justified lever

### Caveats

- Official CLI 0.9.x shares per-user SQLite caches under `~/.cache/proton-drive-cli` (WAL). Concurrent processes are best-effort; set Parallel transfers to **1** if you see lock/busy failures. Fair-use rate limits still apply.

## [1.15.3] — 2026-10-23

### Removed

- Drag-out download from My files (`Gtk.DragSource` / staging / `Gdk.FileList`) — drops landed under `/tmp` with the filename instead of the file-manager target; deferred until fixed (see ROADMAP)
- README / docs screenshot assets and references under `docs/images/` (purged from git history)

### Changed

- Drag-and-drop **upload** onto My files is unchanged; use the Download toolbar action for downloads

## [1.15.2] — 2026-10-23

### Fixed

- Delete / Backspace on the file list or grid runs the same Trash toolbar action as the current selection (move to trash, restore in Trash, or album actions in Photos)
- Right-click selects the row under the pointer before opening the context menu (Ctrl adds to the selection), so Rename / Copy / Move / Properties / Trash apply to the clicked item in list and grid views

## [1.15.1] — 2026-10-23

### Fixed

- Drag-out from My files (later removed in 1.15.3): `Gtk.DragSource` vs ColumnView/GridView rubberband and prepare wait without pumping GDK button-release

## [1.15.0] — 2026-10-23

### Added

- Drag-out download from My files (later removed in 1.15.3 — see ROADMAP)
- Properties → Size for folders uses live `proton-drive filesystem size` (CLI 0.9.0+) with descendant count when present
- CLI wrapper helpers: `filesystem_size`, `takeout_run`, `parse_filesystem_size_payload` (takeout UI deferred — see ROADMAP)

### Changed

- Documented against official Proton Drive CLI **0.9.0** (still no `mount` / account quota command; new `filesystem size` and `takeout run`)

## [1.14.2] — 2026-10-05

### Fixed

- Offline packaging smoke accepts `control.tar.zst` / `data.tar.zst` from `dpkg-deb` on modern Ubuntu CI runners (previously only `.gz` / `.xz`, so CI failed while the `.deb` itself was valid)
- CI installs `binutils` and `zstd` so the `.deb` smoke can list and extract zstd-compressed members

## [1.14.1] — 2026-10-05

### Fixed

- `scripts/uninstall.sh --help` no longer prints `set -euo pipefail` after the usage text (sed range included the non-comment shell line)

## [1.14.0] — 2026-10-01

### Added

- Debian/Ubuntu `.deb` packaging (`packaging/debian/`, `make deb`): GUI only (Python, data, desktop/metainfo/icons/locales); Depends on GTK4 / libadwaita / python3-gi packages; does **not** ship `proton-drive` CLI
- GitHub Release workflow optionally attaches `proton-drive-desktop_<version>_all.deb` and its SHA-256 in `SHA256SUMS` (same optional pattern as AppImage)
- Installation docs cover `.deb` install (`dpkg -i`) and remove (`dpkg -r`); `install.sh` apt user-install path unchanged

## [1.13.1] — 2026-09-30

### Added

- `make user-uninstall`, `scripts/uninstall.sh`, and `./install.sh --uninstall` remove the user-install payload under `~/.local` (binary, lib tree, desktop entry, AppStream metainfo, hicolor icons, locale `.mo` files), plus XDG autostart and optional systemd user sync units when present
- Uninstall flags `--purge` (delete `~/.config/proton-drive-desktop`) and `--remove-cli` (delete `~/.local/bin/proton-drive`); defaults leave both alone
- Installation docs cover uninstall and applications-menu paths (`Name=Proton Drive`, `io.github.voxhash.ProtonDriveDesktop`)

### Fixed

- Guided setup no longer crashes: `Adw.MessageDialog.present()` is called without a parent argument (transient parent remains set in the constructor), matching other message dialogs
- `make user-install` rewrites the installed `.desktop` `Exec=` / `TryExec=` to the absolute `~/.local/bin/proton-drive-desktop` path and refreshes the icon cache so desktop menus that check `TryExec` without `~/.local/bin` on `PATH` still show **Proton Drive**

## [1.13.0] — 2026-09-30

### Changed

- Renamed package, Python module, binary, AppStream id, gettext domain, and config dir from `proton-drive-linux` / `ProtonDriveLinux` to **`proton-drive-desktop`** / **`ProtonDriveDesktop`** (`io.github.voxhash.ProtonDriveDesktop`); config migrates from the legacy path when present
- Distribution install paths and docs focus on GitHub Releases, `install.sh`, and optional AppImage (AUR/Flathub remain roadmap, unpublished)

### Added

#### Engagement

- Multi-folder sync pairs (local ↔ `/my-files/...`; Settings add/remove/edit; legacy single folder migrates into the first pair)
- Pause / resume always-on sync from Settings and the system tray (`sync_paused`)
- Richer Activity history: bounded recent passes with pull / push / skip / error / timeout notes in `sync-status.json`
- Guided setup / welcome flow: CLI SHA-512 verify, preview, seed / assume-synced, enable always-on (`setup_completed`)
- Docs walkthrough: [docs/examples/example-02.md](docs/examples/example-02.md); interop pointers for FUSE / rclone / TrueNAS / Home Assistant (link-only, not productized)

#### Desktop UX parity

- Drag-and-drop upload onto My files
- Transfer progress (best-effort CLI spinner scrape) and in-memory transfer queue with cancel of the owned process tree
- In-list search (Ctrl+F), clickable breadcrumbs, list/grid toggle with extension-aware icons
- Multi-select bulk trash / download / move; read-only Properties dialog
- Remember window size and last-visited folder; desktop notifications when the always-on worker fails or auth expires

#### Always-on sync quality

- Exclude patterns (gitignore-style), selective remote root, dry-run / preview before enable
- Explicit conflict policy, configurable sync interval, bidirectional / upload-only / download-only direction
- Optional systemd user timer and path trigger (inotify / systemd.path) for sooner passes after local edits
- Local delta tracking, retry with backoff, optional per-pass timeout watchdog
- Seed / assume already synced on first enable

#### Distribution and safety

- GitHub Releases workflow: source tarball + `SHA256SUMS` on `v*` tags; optional AppImage (GUI only; never vendors `proton-drive`)
- `install.sh`: distro GTK deps, `make user-install`, optional CLI download only after Proton SHA-512 verify
- `make test-offline` / CI packaging smoke; CLI binary verify warn-before-use; threat model in SECURITY.md

### Documentation

- README badges (Release, CI), clear Releases / AppImage / `install.sh` paths
- FAQ / Usage / Architecture interop section (FUSE, rclone, TrueNAS, HA — recipes and links only)
- ROADMAP: engagement / UX / sync / safety / distribution items marked done; “Out of scope” block removed

## [1.12.0] — 2026-09-28

- Complete gettext catalogs for Russian (`ru`), Simplified Chinese (`zh_CN`), Arabic (`ar`), Italian (`it`), Portuguese (`pt`), Spanish (`es`), Korean (`ko`), and Japanese (`ja`)
- Settings → Language lists System default, English, and each language in its native name; the choice is saved in `gui.json` and restarts this Gio app so strings reload
- Arabic sets GTK widget direction to right-to-left. Portuguese uses gettext locale `pt` (not a separate `pt_BR`) so `LANGUAGE=pt` and `pt_BR` both load one catalog

## [1.11.0] — 2026-09-28

- GNU gettext for the GTK UI: `_()` / `ngettext()`, `po/en.po`, and `make user-install` compiles and installs the English `.mo`
- Settings → Language matches Proton Drive (System default or English). Changing language saves `gui.json` and restarts this Gio app so strings reload

## [1.10.0] — 2026-09-28

- Settings and About show the official CLI version from live `proton-drive version`, including whether Proton reports a newer CLI, with Download / CLI Help links to proton.me when an update exists (no Proton binary is downloaded into this repo)

## [1.9.0] — 2026-09-28

- Settings always-on folder activity: live worker running/stopped, last successful pass, files copied last pass, and last error from the niced `python3 -m proton_drive_desktop.sync` lock and `~/.config/proton-drive-desktop/sync-status.json` (official CLI has no Activity log)

## [1.8.0] — 2026-09-28

- Permanent per-item delete in Trash (`proton-drive filesystem delete`) with a destructive confirmation; Empty trash remains bulk-only

## [1.7.0] — 2026-09-28

- Photos albums: create, rename, delete, add photo, and remove photo from the GUI (`proton-drive album create|update|delete|add-photo|remove-photo`)

## [1.6.0] — 2026-09-28

- Settings always-on folder: enable starts the niced CLI download/upload worker immediately, keeps the chosen path, and turns on session autostart so the local folder stays on after login (still not FUSE)

## [1.5.0] — 2026-09-28

- Local My files folder in Settings: official CLI 0.8.0 still cannot FUSE-mount Drive, so a separate niced process skip/merge-copies `/my-files` into a user-chosen directory and uploads new local children without blocking the file list

## [1.4.0] — 2026-09-28

- Rename, Copy, and Move from the toolbar and right-click menu (`proton-drive filesystem rename|copy|move`)
- Empty trash from Trash with a destructive confirmation (`proton-drive filesystem empty-trash`)

## [1.3.0] — 2026-09-28

- Share from the toolbar: invite by email (`proton-drive sharing invite`), members and pending invites (`sharing status` / `sharing remove`), public links (`sharing set-url` / `sharing remove-url`), leave a share (`sharing leave`)
- Pending invitations in Shared with me from live `proton-drive invitation list`, with Accept / Reject (`invitation accept` / `invitation reject`)

## [1.2.0] — 2026-09-28

- Primary menu with Settings and Help, mapped to official Drive (Help opens https://proton.me/support/drive; Settings uses the live CLI session)
- Official Proton Drive launcher artwork for the window, .desktop file, hicolor icons, and tray StatusNotifierItem
- `make user-install`, AppStream metainfo, and an Arch PKGBUILD so a source install is a real desktop app

## [1.1.0] — 2026-09-28

- System tray via StatusNotifierItem / DBusMenu (Show, Hide, Open My files, Quit); closing the window hides to tray
- Photos timeline from the official `proton-drive photo timeline` and `album list` CLI, with live JSON

## [1.0.0] — 2026-09-28

- First GTK4 GUI for Proton's official Drive CLI on Linux
- Live account listing, upload/download, trash, new folder

[1.22.0]: https://github.com/VoxHash/proton-drive-desktop/releases/tag/v1.22.0
[1.21.0]: https://github.com/VoxHash/proton-drive-desktop/releases/tag/v1.21.0
[1.20.0]: https://github.com/VoxHash/proton-drive-desktop/releases/tag/v1.20.0
[1.19.10]: https://github.com/VoxHash/proton-drive-desktop/releases/tag/v1.19.10
[1.19.9]: https://github.com/VoxHash/proton-drive-desktop/releases/tag/v1.19.9
[1.19.8]: https://github.com/VoxHash/proton-drive-desktop/releases/tag/v1.19.8
[1.19.7]: https://github.com/VoxHash/proton-drive-desktop/releases/tag/v1.19.7
[1.19.6]: https://github.com/VoxHash/proton-drive-desktop/releases/tag/v1.19.6
[1.19.5]: https://github.com/VoxHash/proton-drive-desktop/releases/tag/v1.19.5
[1.19.4]: https://github.com/VoxHash/proton-drive-desktop/releases/tag/v1.19.4
[1.19.3]: https://github.com/VoxHash/proton-drive-desktop/releases/tag/v1.19.3
[1.19.2]: https://github.com/VoxHash/proton-drive-desktop/releases/tag/v1.19.2
[1.19.1]: https://github.com/VoxHash/proton-drive-desktop/releases/tag/v1.19.1
[1.19.0]: https://github.com/VoxHash/proton-drive-desktop/releases/tag/v1.19.0
[1.18.2]: https://github.com/VoxHash/proton-drive-desktop/releases/tag/v1.18.2
[1.18.1]: https://github.com/VoxHash/proton-drive-desktop/releases/tag/v1.18.1
[1.18.0]: https://github.com/VoxHash/proton-drive-desktop/releases/tag/v1.18.0
[1.17.0]: https://github.com/VoxHash/proton-drive-desktop/releases/tag/v1.17.0
[1.16.0]: https://github.com/VoxHash/proton-drive-desktop/releases/tag/v1.16.0
[1.15.3]: https://github.com/VoxHash/proton-drive-desktop/releases/tag/v1.15.3
[1.15.2]: https://github.com/VoxHash/proton-drive-desktop/releases/tag/v1.15.2
[1.15.1]: https://github.com/VoxHash/proton-drive-desktop/releases/tag/v1.15.1
[1.15.0]: https://github.com/VoxHash/proton-drive-desktop/releases/tag/v1.15.0
[1.14.0]: https://github.com/VoxHash/proton-drive-desktop/releases/tag/v1.14.0
[1.13.1]: https://github.com/VoxHash/proton-drive-desktop/releases/tag/v1.13.1
[1.13.0]: https://github.com/VoxHash/proton-drive-desktop/releases/tag/v1.13.0
[1.12.0]: https://github.com/VoxHash/proton-drive-desktop/releases/tag/v1.12.0
[1.11.0]: https://github.com/VoxHash/proton-drive-desktop/releases/tag/v1.11.0
[1.10.0]: https://github.com/VoxHash/proton-drive-desktop/releases/tag/v1.10.0
[1.9.0]: https://github.com/VoxHash/proton-drive-desktop/releases/tag/v1.9.0
[1.8.0]: https://github.com/VoxHash/proton-drive-desktop/releases/tag/v1.8.0
[1.7.0]: https://github.com/VoxHash/proton-drive-desktop/releases/tag/v1.7.0
[1.6.0]: https://github.com/VoxHash/proton-drive-desktop/releases/tag/v1.6.0
[1.5.0]: https://github.com/VoxHash/proton-drive-desktop/releases/tag/v1.5.0
[1.4.0]: https://github.com/VoxHash/proton-drive-desktop/releases/tag/v1.4.0
[1.3.0]: https://github.com/VoxHash/proton-drive-desktop/releases/tag/v1.3.0
[1.2.0]: https://github.com/VoxHash/proton-drive-desktop/releases/tag/v1.2.0
[1.1.0]: https://github.com/VoxHash/proton-drive-desktop/releases/tag/v1.1.0
[1.0.0]: https://github.com/VoxHash/proton-drive-desktop/releases/tag/v1.0.0
