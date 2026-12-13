# Roadmap

## Done

- [x] GTK4 GUI over official CLI
- [x] My files / Shared with me / Trash
- [x] Upload, download, mkdir, trash
- [x] System tray (StatusNotifierItem)
- [x] Photos timeline
- [x] Help and Settings (official Drive Help, live CLI account/config)
- [x] Official Proton Drive app and tray icon
- [x] Desktop + AppStream + `make user-install` / Arch PKGBUILD
- [x] Sharing invites from the UI (`proton-drive sharing` / `invitation`)
- [x] Rename, copy, move, empty trash in the UI (CLI already has these)
- [x] Always-on local folder in Settings (enable, path, autostart the niced CLI worker; official CLI 0.8.0 has no FUSE `mount`)
- [x] Album management in Photos (`proton-drive album create|update|delete|add-photo|remove-photo`; list/timeline already ship)
- [x] Permanent per-item delete in the UI (`proton-drive filesystem delete`; Empty trash already covers bulk)
- [x] Always-on folder activity in Settings (worker status, last pass, errors — CLI has no Windows-style Activity log)
- [x] Surface official CLI update check (`proton-drive version` already reports latest vs newer)
- [x] English gettext / i18n for this GTK UI (Proton Windows/macOS language settings)
- [x] ru, zh_CN, ar, it, pt, es, ko, and ja catalogs (native names in Settings; Arabic RTL)



## Priority: engagement (multi-folder, pause, guided setup)

- [x] Multi-folder sync pairs (local folder ↔ `/my-files/...`; Settings add/remove/edit; migrate legacy single folder)
- [x] Pause / resume always-on sync (Settings + tray)
- [x] Richer Activity history (bounded last N passes with pull/push/skip/error/timeout notes)
- [x] Guided setup / welcome flow (CLI checksum, preview, seed/assume-synced, enable always-on)



## Priority: distribution (ship like Pass / VPN)

- [x] GitHub Releases with source tarball + SHA-256 checksums (parity with `pdrive-desktop` / AppImage-capable rivals)
- [x] Optional AppImage build that still requires a system `proton-drive` on PATH (do not vendor Proton binaries)
- [x] One-shot `install.sh`: system GTK deps, desktop launcher, optional CLI download only after verifying Proton’s published SHA-512 (see `protondrive-gui` / `pdrive-desktop`)
- [x] Debian/Ubuntu `.deb` (`make deb` / Release asset): GUI only; Depends on distro GTK/PyGObject; never vendors `proton-drive` CLI
- [x] **Guided installer (Linux, not a Windows-style `.exe`)**: `scripts/guided-install.sh` / `./install.sh --guided` — interactive or `--method=user|appimage|deb` wrapper around cold-install paths (`install.sh` / `make user-install` → `~/.local`, optional AppImage download, optional `.deb` via explicit `sudo dpkg -i` only after confirm). Verifies release assets with `SHA256SUMS` before install; CLI fetch stays optional and SHA-512-verified against Proton’s index only. Never silently elevates; never vendors unofficial `proton-drive` binaries; no phone-home beyond GitHub Releases.
- [x] **In-app Apply update & restart** (primary): Help / Settings → after GitHub Releases check + SHA-256 verify, replace this GUI’s install for the detected layout (`~/.local` user-install from source tarball, or swap the AppImage file), remove/replace the old GUI payload of this app only, then relaunch one instance. Does not touch the official `proton-drive` CLI. `.deb`/system installs: Apply hidden/unavailable (no silent root) — Open release / Download remain. Explicit user click only.
- [x] Keep **Download** / open-release as secondary fallback beside Apply (save verified source tarball or open the Release page without applying).
- [ ] **AUR**: publish `packaging/arch/PKGBUILD` to aur.archlinux.org (GUI only; do not bundle Proton’s prebuilt CLI). **In-tree ready:** release-tarball source + real SHA-256, `.SRCINFO`, `scripts/aur-publish.sh` / `make aur-publish`, `scripts/aur-sync-sums.sh` after each GitHub Release. **Deferred / blocked (account):** no usable AUR maintainer account on this host — new AUR registration is currently not accepting new accounts. Do not run `make aur-publish` until an account exists and this host’s SSH public key is registered; then `./scripts/aur-publish.sh` (marks this item done once https://aur.archlinux.org/packages/proton-drive-desktop exists).
- [ ] **Flathub**: listing where `proton-drive` stays a user-installed extra runtime (do not redistribute proton.me binaries). **Deferred / blocked (policy):** in-tree Flatpak sketch only (`packaging/flatpak/…`); Flathub rejects host-dependent core CLI by default. Do not submit until a host-CLI exception or redistributable official Linux CLI story exists.



## Priority: desktop UX parity

- [x] Drag-and-drop upload onto the file view (files and folders in My files) — Settings **Enable drag files in (upload)**, **default ON**; independent of drag-out
- [x] Drag-out download from My files onto a local folder — **opt-in, still risky** (Settings → **Enable drag files out**, **default OFF**). Stage via transfer queue on first drag; `prepare` returns `Gdk.FileList` only when ready (no MainContext pump). Rubberband disabled on item press. Residual risk: some FMs/compositors may leave files under staging `/tmp` — use toolbar Download if that happens
- [x] Toolbar cleanup — keep essentials (back, search, view, menu, new, upload, download, refresh, trash-section empty/delete-permanent); item actions (open, share, rename, copy, move, trash, properties) on **right-click** with symbolic icons
- [x] Open ≠ Download — Open navigates containers or download+launch files; Download saves to download folder only
- [x] Transfer progress for upload/download (best-effort scrape of CLI spinner text until Proton ships JSON progress)
- [x] In-memory transfer queue with configurable parallel CLI processes (default 2, Settings 1–4) and cancel of owned process trees
- [x] Browse My files / other sections while toolbar transfers run (bottom transfer strip; no full-page busy overlay for uploads/downloads)
- [x] Native helper analysis: **deferred** — keep Python GTK UI; raise CLI concurrency in `TransferQueue` (Rust/Go/Zig/C helper not justified; Ruby is a poor fit; do not rewrite GUI or Proton crypto)
- [x] In-list search / filter (Ctrl+F) over the current folder listing
- [x] Deep name search (scope: this folder / My files / Shared) via official `filesystem list` walk — cancelable; name metadata only; no content index; slow on large trees
- [x] Clickable breadcrumb trail for the current remote path
- [x] List / grid view toggle with extension-aware file-type icons (1.18.2: richer MIME/ext map; pixel thumbs blocked — CLI 0.9.x has no preview download)
- [x] Multi-select bulk trash / download / move
- [x] Read-only Properties dialog (name, type, size, modified, share status, full path; folder size via CLI 0.9.0 `filesystem size`)
- [x] Remember window size and last-visited folder across launches
- [x] Desktop notifications (`notify-send`) when the always-on worker fails or auth expires



## Priority: always-on sync quality

- [x] Sync exclude patterns (gitignore-style globs) for the always-on folder
- [x] Selective remote root (sync a chosen `/my-files/...` subtree, not only the whole tree)
- [x] Dry-run / preview pass before the first enable or after path changes (show upload/download counts; no destructive deletes)
- [x] Explicit conflict policy in Settings (keep skip/merge defaults; surface rename vs skip clearly)
- [x] Optional systemd user unit for the sync worker alongside XDG autostart
- [x] Configurable sync interval in Settings (today fixed at 300s in `sync.py`)
- [x] Optional sync direction in Settings: bidirectional (default), upload-only, or download-only (one-way UP is what TrueNAS scripts need; desktop keeps two-way as default)
- [x] Local delta tracking (mtime/size or content fingerprint) so a pass skips unchanged files instead of re-touching every child each interval
- [x] Retry with backoff for transient CLI / network failures during a sync pass (idempotent trash/create when the remote is already gone or already exists)
- [x] Optional per-pass timeout / watchdog so a hung CLI transfer cannot block the worker forever
- [x] Optional local path trigger (inotify or systemd path unit) to run a pass soon after edits under the always-on folder, not only on the fixed interval
- [x] Seed / “assume already synced” on first enable (record current local+remote state and skip the initial bulk upload when the user says both sides already match)



## Priority: safety and packaging hygiene

- [x] Verify `proton-drive` binary against Proton’s published SHA-512 before first Settings / first sync use (warn, do not auto-replace)
- [x] Document threat model and “no password in this process” guarantees (inspired by `pdrive-desktop`; keep MIT scope)
- [x] CI: packaging smoke + existing `tests/test_*.py` on every PR



## Remaining (blocked or publish work)

| Item | Status |
| --- | --- |
| AUR publish (`packaging/arch/PKGBUILD`) | **Deferred** — in-tree ready (release tarball + `.SRCINFO` + publish script); live listing blocked: no AUR maintainer account / new registration not accepting accounts |
| Flathub listing | **Deferred** — host `proton-drive` CLI must stay external; Flathub host-CLI exception (or Proton redistributable CLI) required before submit |
| Storage / quota watch in Settings | Blocked — official CLI 0.9.0 still has no quota/storage/usage API |
| Official CLI `mount` / Proton Sync | Blocked — wait for Proton (0.9.0 `--help` has no `mount`) |
| Account takeout UI (`takeout run`) | Done — Settings / Help wizard wraps real `takeout run` (my-files / devices / photos / revisions) |
| Official Proton Linux GUI | Blocked — replace this app when Proton ships it |
| Pixel image thumbnails in list/grid | Blocked — CLI 0.9.0 has no thumbnail/preview download; do not mass-download files for thumbs (see CHANGELOG 1.18.2) |
| JSON transfer progress events | Blocked — still best-effort CLI spinner scrape on 0.9.0 |
| Rust GUI rewrite (`gtk4-rs`) | Deferred / exploratory — do not start; wait for Proton Linux GUI signal and re-evaluate after distribution unblocks |

## Priority: watch Proton / ecosystem (do not reimplement)

- [ ] Adopt official CLI `mount` / Proton Sync if they ship it
- [ ] Replace with Proton's official Linux GUI when they ship it
- [x] Document optional interoperability with external FUSE / rclone / TrueNAS / Home Assistant — link and recipe pointers only; do not fork or productize those niches (see `docs/usage.md#interop-not-replace`, `docs/faq.md`, `docs/architecture.md`, README)
- [ ] Account / storage quota UI if/when the official CLI exposes it — **blocked on Proton**: live `proton-drive` 0.9.0 `--help` has no `quota` / `storage` / `usage` / `account` command; Settings → Storage quota shows Unavailable after probing help; no fake used/total numbers
- [x] Settings / Help wizard for official `takeout run` (include my-files / devices / photos / revisions) — Adw MessageDialog with section checkboxes + folder picker; runs live CLI export
- [x] Folder size in Properties via `filesystem size` (CLI 0.9.0+)
- [ ] JSON progress events from Proton for transfers (still best-effort spinner scrape on 0.9.0)
- [ ] Pixel thumbnails / previews in list+grid if/when official CLI exposes a thumbnail or preview download (local scoped cache under `~/.cache/proton-drive-desktop/thumbs/`, clearable, default-off or Photos-only; never invent folder covers; never download full files for every row)

## Long-term / exploratory

- [ ] **Convert GUI from Python to Rust (`gtk4-rs` / `libadwaita-rs`)** — **deferred / exploratory**:
  - *Rationale*: Native binary with lower idle RAM, faster cold startup, compile-time type safety, and no Python/PyGObject ABI drift or dynamic import-path surface.
  - *Constraints*: Transfer speed, encryption, and API calls remain owned by the external official `proton-drive` CLI (Bun binary); a Rust GUI still links system GTK4/libadwaita and turns `Architecture: all` / `arch=(any)` packaging into per-arch compiled builds (`x86_64` / `aarch64`) with longer CI times and `cargo-audit` / `cargo-deny` dependency auditing.
  - *Prerequisites*: Distribution (AUR, Flathub) is currently deferred for account/policy reasons — do **not** start a Rust rewrite to “fill the gap.” Re-evaluate only if Proton has still not shipped an official Linux GUI after those channels unblock.


