# Usage

Launch `proton-drive-desktop`. Sidebar sections map to CLI paths `/my-files`, `/photos`, `/shared-with-me`, `/trash`. Enter opens a folder. Download writes to the folder in Settings (default `~/Downloads`). Rubber-band multi-select works from empty gaps between items.

**Toolbar vs right-click:** the header keeps back, search, view, menu, new folder/album, upload, download, refresh, and trash-section empty/delete-permanent. Open, share, rename, copy, move, trash/restore, and properties are on the **right-click** menu (symbolic icons + labels).

**Open vs Download:** **Open** enters folders/albums/days; for files and photos it downloads into the download folder if needed (transfer queue) then launches with the default app. **Download** only saves to the download folder (and may open that folder in the file manager when the queue finishes) — it does not launch the file.

**Drag-in / drag-out** are independent Settings toggles under Downloads:
- **Enable drag files in (upload)** — **on by default**. Drop local files onto My files (`filesystem upload`).
- **Enable drag files out (to file manager)** — **off by default**. First drag stages a CLI download; drag again for `Gdk.FileList`. Still risky on some compositors — prefer toolbar Download if drops stay under `/tmp`.

**Search (Ctrl+F):** default scope filters the current folder listing. Choose a **Deep:** scope and press Enter / Find to walk the tree with official `filesystem list` (name match only; cancel anytime; no content index; slow on large drives).

**Account takeout** (Settings → Account takeout, or Help → Account takeout) runs official `proton-drive takeout run` with chosen sections (`my-files` / `devices` / `photos` / `revisions`) into a local folder. It does not change your account.

Toolbar uploads/downloads run in a parallel queue (default **2** official CLI processes; Settings → Downloads → Parallel transfers, 1–4). You can start another transfer to a different path while the first runs and keep browsing sections. The **bottom of the left sidebar** (under Account / CLI status) shows a short stack — queue summary, filename+percent, progress bar, compact Cancel/Clear — not a full-width bar over the file list. The window footer still shows `N items` only. Set parallel slots to **1** if the CLI reports cache lock errors.

## Folder upload and ignore rules

When you upload or drag-in a **local directory** (not a single file), the app filters the tree before calling official `filesystem upload`:

- Activates if the folder is a git work tree (`.git` present), has a root `.gitignore` / `.ignore`, or an immediate child is a nested work tree / ignore root.
- Honors `.gitignore`, `.ignore`, `.git/info/exclude`, and (when `git` is on `PATH`) `core.excludesFile`. Nested `.gitignore` files apply under their directories. `.rgignore` / `.fdignore` are **not** read.
- Prefer `git ls-files -co --exclude-standard` inside a work tree; otherwise a pure fallback walker applies the same ignore files.
- **Hard opsec rule:** `.git/` contents are never uploaded (packfiles, config with remotes, etc.), even if a negation rule would re-include them. This is not `git push` to Proton Drive.
- Plain folders without ignore signals keep the previous whole-folder upload behavior. A root `.gitignore` without `.git` is still honored.
- Toast shows a **count only** (`Skipping N ignored paths`) — ignored filenames are not listed.
- Always-on sync exclude globs in Settings are a separate mechanism and are unchanged.

## Keyboard & mouse

Shortcuts map only to existing window actions (no clipboard dumps of paths/emails).

| Binding | Action |
| --- | --- |
| Ctrl+F | Search / filter bar |
| Ctrl+A | Select all in the current listing |
| Enter | Open selected item |
| F2 | Rename |
| Delete / Backspace | Trash / restore (section-aware) |
| Escape | Close search (or cancel deep search); if search is closed, cancel active transfer |
| F5 / Ctrl+R | Refresh listing |
| Alt+Left | History back (Nautilus-style; was go-up in 1.19.5) |
| Alt+Right | History forward |
| Alt+Up | Go up (parent crumb) |
| Ctrl+Shift+N | New folder / album |
| Ctrl+U | Upload |
| Ctrl+Shift+S | Download selected |
| Ctrl+1 / Ctrl+2 | List view / grid view |
| Ctrl+Shift+Escape | Cancel active transfer |
| Ctrl+, / F1 / Ctrl+Q | Settings / Help / Quit (app menu) |

**Mouse:** Back (button 8) and Forward (button 9) walk the in-app browse history (same as Alt+Left / Alt+Right). Middle-click opens the item under the pointer. History is session-only (remote paths in RAM; not written to disk). Parent folder remains Alt+Up or the breadcrumb trail. Gaming-mouse vendor profiles, OpenRGB, and xbindkeys are out of scope — standard GDK Back/Forward buttons are enough.

**Photos** lists albums from `proton-drive album list` above the capture-date timeline. New album (the folder-new toolbar button in Photos) runs `album create`. Rename an album with the toolbar, F2, or right-click (`album update -n`). Delete album asks for confirmation then runs `album delete -s` (photos stay in the timeline). Open a day, select a photo, then Copy / Add to album (`album add-photo` with `/photos/{uid}`). Inside an album, Remove from album or the trash button runs `album remove-photo`.

**Share** (toolbar) runs live `proton-drive sharing` on the selected file or folder: invite by email (viewer / editor / admin), list members and pending invites, create or remove a public link, stop sharing, or leave a share that was shared with you.

**Rename**, **Copy**, and **Move** (toolbar and right-click) run `proton-drive filesystem rename|copy|move`. Copy and Move open a folder picker over live `filesystem list`. F2 also renames. In **Trash**, Restore is the trash toolbar button. **Delete permanently** asks for confirmation then runs `filesystem delete` on the selected trashed item only. **Empty trash** asks for confirmation then runs `filesystem empty-trash` (permanently deletes `/trash` only, not Photos trash).

Pending invitations from `proton-drive invitation list` appear at the top of **Shared with me**. Open one to Accept or Reject (`invitation accept` / `invitation reject`).

Settings can enable an **always-on folder** (default `~/Proton Drive`). That is not a FUSE mount: official CLI 0.9.0 has no `mount` command. Enabling it starts a separate niced process (`filesystem download` then `filesystem upload` with skip/merge) and turns on session autostart so the worker stays on after login. Existing local and remote files are never replaced. Sync does not touch `/trash`. Settings shows live **Worker** (Off / Stopped / Running with pid), **Last successful pass**, **Files last pass**, and **Last error** from `~/.config/proton-drive-desktop/sync-status.json` and the worker lock. Official `proton-drive` has no Windows-style Activity log. Settings → **Sync interval** sets how often the worker polls (default 300s; 60–86400). Settings → **systemd user timer** is optional and runs the same `--once` worker via `systemctl --user` on that interval alongside XDG autostart (not a replacement). Settings → **Sync soon after local edits** is optional: after a short debounce it requests a pass when the always-on folder changes (recursive inotify while the app runs; optional systemd path unit for the folder root and immediate subfolders when `systemctl --user` is available — deep nested edits while the GUI is closed wait for the sync interval). Settings → **Assume already synced** (also offered on first enable) records current local and remote fingerprints into delta state via a real Drive list so the next pass skips bulk transfer when both sides already match.

The primary menu (hamburger) matches official Drive’s Help / Settings / About / account actions:

- **Settings** — live account email, Storage quota (Unavailable until the official CLI exposes a quota command; probed on open), CLI version vs Proton newer check and path, **This GUI** updates via GitHub Releases (separate from CLI updates; open release or verified source tarball; no silent install), theme, language (System default, English, ru, zh_CN, ar, it, pt, es, ko, ja; restarts the app; Arabic RTL), download folder, parallel transfers (1–4 CLI jobs), always-on folder (enable, path, worker activity), XDG autostart, optional systemd user timer, sign out (`proton-drive auth logout`)
- **About → Legal** — MIT license text (VoxHash Technologies), no warranty, Proton AG trademark disclaimer; this GUI is not Proton’s official Linux Drive client
- **Proton Drive Help** — https://proton.me/support/drive
- **Drive CLI Help** — https://proton.me/support/drive-cli
- **Open Drive in browser** — https://drive.proton.me
- **Open always-on folder** — opens the local always-on folder
- **About** — this unofficial GUI, live `proton-drive version` (latest vs newer), plus Proton Terms and Privacy links from the Windows Drive About pane

## Guided setup, multi-folder pairs, pause, Activity

- **Guided setup** — first launch (or primary menu / Settings → Always-on → Guided setup): CLI SHA-512 verify, preview counts, optional seed / assume-already-synced, enable always-on. Walkthrough: [examples/example-02.md](examples/example-02.md).
- **Sync pairs** — Settings → Always-on → Sync pairs: multiple local folders ↔ `/my-files/...` roots; legacy single folder migrates into the first pair.
- **Pause / resume** — Settings → Pause sync, or tray **Pause sync** / **Resume sync** (`sync_paused`). Always-on stays enabled; the worker skips passes until resume.
- **Activity** — Settings shows Worker / last pass / files / errors plus bounded **Recent passes** from `sync-status.json` (not a Proton CLI Activity log).

## Interop, not replace

This desktop GUI and its always-on folder worker talk only to the official `proton-drive` CLI. They do **not** vendor, fork, or productize FUSE mounts, rclone stacks, TrueNAS cron packages, or Home Assistant add-ons. Use those separately when you need them (their own auth, packages, and risk model). Pointers only:

| Audience / need | Project | Link |
| --- | --- | --- |
| Kernel FUSE mount | `khaosdoctor/proton-drive-linux-fs` | https://github.com/khaosdoctor/proton-drive-linux-fs |
| Friendly rclone mount GUI | `stektus/monti` | https://github.com/stektus/monti |
| rclone bisync + systemd | `tibo-develop/proton-drive-sync-for-linux` | https://github.com/tibo-develop/proton-drive-sync-for-linux |
| TrueNAS / NAS one-way UP cron | `F1VWdk/truenas-to-proton-sync` | https://github.com/F1VWdk/truenas-to-proton-sync |
| Home Assistant snapshot backup | `ashishdevasia/ha-proton-drive-backup` | https://github.com/ashishdevasia/ha-proton-drive-backup |

**Recipes that stay in this app (no extra install):** upload-only or download-only direction, exclude globs, selective `/my-files/...` remote root, retry/timeout, seed / assume-synced, multi-folder pairs — see [Configuration](configuration.md). Those cover many TrueNAS-style one-way folder jobs on a desktop without adopting the NAS cron package.

Official CLI 0.9.0 still has no `mount` command. Running an external mount and this app’s always-on folder against the same local path at once is unsupported — pick one local sync approach per directory.
