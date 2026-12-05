"""Ignore-aware local folder expansion for toolbar / drag-in uploads.

When the user uploads a directory that is a git work tree (or that carries
``.gitignore`` / related ignore files), expand upload candidates so ignored
paths are skipped. This is **not** ``git push`` to Proton Drive.

Opsec hard rule: never upload ``.git/`` contents (packfiles, config with remotes,
hooks, etc.), even if a negation rule would re-include them.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

# Basename segments that must never be uploaded from a folder tree.
_HARD_SKIP_NAMES = frozenset({".git"})

# Ignore files we honor (same syntax as gitignore). .rgignore / .fdignore omitted
# on purpose — document in README/docs rather than half-support.
_IGNORE_FILENAMES = (".gitignore", ".ignore")


@dataclass(frozen=True)
class IgnoreRule:
    """One gitignore-style rule relative to the directory that defined it."""

    pattern: str
    negated: bool
    dir_only: bool
    anchored: bool
    source_dir: str  # "" = upload root; else posix relpath of the .gitignore parent


@dataclass
class PreparedUploads:
    """Local paths ready for ``filesystem upload`` / ``photo upload``."""

    upload_paths: list[str]
    skipped_count: int = 0
    filtered_folder_count: int = 0
    staging_dirs: list[Path] = field(default_factory=list)

    @property
    def empty(self) -> bool:
        return not self.upload_paths

    def cleanup(self) -> None:
        for staging in self.staging_dirs:
            shutil.rmtree(staging, ignore_errors=True)
        self.staging_dirs.clear()


def is_git_work_tree(path: Path) -> bool:
    """True when *path* contains a ``.git`` file or directory."""
    return (path / ".git").exists()


def folder_needs_ignore_filter(path: Path) -> bool:
    """True when uploading *path* should expand through ignore rules.

    Activates when the selected folder is a git work tree, has a root
    ``.gitignore`` / ``.ignore`` / ``info/exclude``, or an *immediate* child
    is a nested work tree / ignore root (monorepo parent case). Deeper ignore
    files are still applied once filtering is active.
    """
    if not path.is_dir():
        return False
    if is_git_work_tree(path):
        return True
    for name in _IGNORE_FILENAMES:
        if (path / name).is_file():
            return True
    exclude = path / ".git" / "info" / "exclude"
    if exclude.is_file():
        return True
    try:
        for child in path.iterdir():
            if not child.is_dir() or child.name in _HARD_SKIP_NAMES:
                continue
            if is_git_work_tree(child):
                return True
            for name in _IGNORE_FILENAMES:
                if (child / name).is_file():
                    return True
    except OSError:
        return False
    return False

def git_available() -> bool:
    try:
        proc = subprocess.run(
            ["git", "--version"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return proc.returncode == 0


def _git_toplevel(path: Path) -> Path | None:
    if not git_available():
        return None
    try:
        proc = subprocess.run(
            ["git", "-C", str(path), "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    top = (proc.stdout or "").strip()
    return Path(top) if top else None


def _read_global_excludes_file() -> Path | None:
    """Return ``core.excludesFile`` when git can resolve it; silent on failure."""
    if not git_available():
        return None
    try:
        proc = subprocess.run(
            ["git", "config", "--get", "core.excludesFile"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    raw = (proc.stdout or "").strip()
    if not raw:
        return None
    path = Path(os.path.expanduser(raw))
    return path if path.is_file() else None


def _parse_ignore_lines(text: str, *, source_dir: str) -> list[IgnoreRule]:
    rules: list[IgnoreRule] = []
    body = text.replace("\r\n", "\n").replace("\r", "\n")
    for raw in body.split("\n"):
        line = raw.rstrip()
        if not line or line.lstrip().startswith("#"):
            continue
        # Leading escaped \# or \! are literal; strip one layer of escape.
        negated = False
        if line.startswith("!"):
            negated = True
            line = line[1:]
        if line.startswith("\\#") or line.startswith("\\!"):
            line = line[1:]
        anchored = line.startswith("/")
        if anchored:
            line = line[1:]
        dir_only = line.endswith("/")
        if dir_only:
            line = line[:-1]
        line = line.strip()
        if not line:
            continue
        rules.append(
            IgnoreRule(
                pattern=line,
                negated=negated,
                dir_only=dir_only,
                anchored=anchored,
                source_dir=source_dir,
            )
        )
    return rules


def _load_ignore_file(path: Path, *, source_dir: str) -> list[IgnoreRule]:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    return _parse_ignore_lines(text, source_dir=source_dir)


def _fnmatch_segment(name: str, pattern: str) -> bool:
    """Match one path segment with gitignore glob (``*``, ``?``, ``[``)."""
    # Translate gitignore segment globs to a regex (no recursive ** here).
    i = 0
    out: list[str] = ["^"]
    while i < len(pattern):
        ch = pattern[i]
        if ch == "*":
            out.append("[^/]*")
        elif ch == "?":
            out.append("[^/]")
        elif ch == "[":
            j = i + 1
            if j < len(pattern) and pattern[j] in ("!", "^"):
                j += 1
            while j < len(pattern) and pattern[j] != "]":
                j += 1
            if j >= len(pattern):
                out.append(re.escape(ch))
            else:
                class_body = pattern[i + 1 : j]
                if class_body.startswith("!"):
                    class_body = "^" + class_body[1:]
                elif class_body.startswith("^"):
                    class_body = "^" + class_body[1:]
                out.append("[" + class_body + "]")
                i = j
        else:
            out.append(re.escape(ch))
        i += 1
    out.append("$")
    try:
        return re.match("".join(out), name) is not None
    except re.error:
        return False


def _match_path_pattern(rel_posix: str, pattern: str, *, anchored: bool) -> bool:
    """Match *rel_posix* (no leading slash) against one gitignore *pattern*."""
    if not pattern or not rel_posix:
        return False
    # Directory patterns are matched against the path as given (caller strips trailing /).
    if pattern.startswith("**/"):
        pattern = pattern[3:]
        anchored = False
    if pattern.endswith("/**"):
        pattern = pattern[:-3]
        # Matches the directory and everything under it — handled by prefix check below
        # when pattern has no further wildcards after strip; keep as path prefix match.
        if "**" not in pattern and "*" not in pattern and "?" not in pattern and "[" not in pattern:
            base = pattern.strip("/")
            return rel_posix == base or rel_posix.startswith(base + "/")

    parts_pat = pattern.split("/")
    parts_path = rel_posix.split("/")

    def match_from(path_idx: int, pat_idx: int) -> bool:
        while pat_idx < len(parts_pat) and path_idx <= len(parts_path):
            token = parts_pat[pat_idx]
            if token == "**":
                if pat_idx == len(parts_pat) - 1:
                    return True
                for skip in range(path_idx, len(parts_path) + 1):
                    if match_from(skip, pat_idx + 1):
                        return True
                return False
            if path_idx >= len(parts_path):
                return False
            if not _fnmatch_segment(parts_path[path_idx], token):
                return False
            path_idx += 1
            pat_idx += 1
        return pat_idx == len(parts_pat) and path_idx == len(parts_path)

    if anchored or "/" in pattern.rstrip("/"):
        # Anchored or path-qualified: match from the start of the relative path
        # (relative to the .gitignore location — already adjusted by caller).
        if match_from(0, 0):
            return True
        # Also allow matching a prefix directory for dir trees when pattern is exact dir.
        return False

    # Unanchored basename-style: match in any directory.
    basename_pat = parts_pat[-1] if parts_pat else pattern
    if len(parts_pat) == 1:
        return any(_fnmatch_segment(seg, basename_pat) for seg in parts_path)
    # Unanchored multi-segment: search any starting offset.
    for start in range(0, len(parts_path)):
        if match_from(start, 0):
            return True
    return False


def _rule_matches(rel_posix: str, is_dir: bool, rule: IgnoreRule) -> bool:
    if rule.dir_only and not is_dir:
        return False
    # Path relative to the ignore file's directory.
    if rule.source_dir:
        prefix = rule.source_dir.rstrip("/") + "/"
        if not rel_posix.startswith(prefix) and rel_posix != rule.source_dir:
            return False
        local = "" if rel_posix == rule.source_dir else rel_posix[len(prefix) :]
    else:
        local = rel_posix
    if local == "":
        # The ignore file's own directory name is never matched against its rules.
        return False
    return _match_path_pattern(local, rule.pattern, anchored=rule.anchored)


def path_is_ignored(rel_posix: str, is_dir: bool, rules: list[IgnoreRule]) -> bool:
    """Last matching rule wins (gitignore)."""
    ignored = False
    matched = False
    for rule in rules:
        if not _rule_matches(rel_posix, is_dir, rule):
            continue
        matched = True
        ignored = not rule.negated
    return matched and ignored


def _hard_skip_rel(rel_posix: str) -> bool:
    parts = [p for p in rel_posix.split("/") if p]
    return any(part in _HARD_SKIP_NAMES for part in parts)


def collect_root_fallback_rules(root: Path) -> list[IgnoreRule]:
    """Load global excludes and ``.git/info/exclude`` (directory ignore files load on walk)."""
    rules: list[IgnoreRule] = []
    global_excludes = _read_global_excludes_file()
    if global_excludes is not None:
        rules.extend(_load_ignore_file(global_excludes, source_dir=""))
    info_exclude = root / ".git" / "info" / "exclude"
    if info_exclude.is_file():
        rules.extend(_load_ignore_file(info_exclude, source_dir=""))
    return rules

def _dir_ignore_rules(rel_dir: str, directory: Path) -> list[IgnoreRule]:
    """Load ``.gitignore`` / ``.ignore`` sitting directly in *directory*."""
    source = "" if not rel_dir or rel_dir == "." else rel_dir
    rules: list[IgnoreRule] = []
    for name in _IGNORE_FILENAMES:
        path = directory / name
        if path.is_file():
            rules.extend(_load_ignore_file(path, source_dir=source))
    return rules


def enumerate_via_git(root: Path) -> list[str] | None:
    """Return relative file paths via ``git ls-files``, or None if git cannot enumerate."""
    if not git_available() or not is_git_work_tree(root):
        # Still try when root is inside a work tree (upload of a subfolder).
        top = _git_toplevel(root)
        if top is None:
            return None
    else:
        top = _git_toplevel(root) or root.resolve()

    try:
        root_resolved = root.resolve()
        top_resolved = top.resolve()
        rel_scope = root_resolved.relative_to(top_resolved).as_posix()
    except (OSError, ValueError):
        # root is not inside toplevel
        if not is_git_work_tree(root):
            return None
        top_resolved = root.resolve()
        rel_scope = "."

    args = ["git", "-C", str(top_resolved), "ls-files", "-co", "--exclude-standard", "-z"]
    if rel_scope not in ("", "."):
        args.extend(["--", rel_scope])
    try:
        proc = subprocess.run(
            args,
            capture_output=True,
            timeout=120,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None

    prefix = "" if rel_scope in ("", ".") else rel_scope.rstrip("/") + "/"
    out: list[str] = []
    for raw in proc.stdout.split(b"\0"):
        if not raw:
            continue
        try:
            rel = raw.decode("utf-8", errors="surrogateescape")
        except Exception:  # noqa: BLE001
            continue
        rel = rel.replace("\\", "/")
        while rel.startswith("./"):
            rel = rel[2:]
        if prefix:
            if not rel.startswith(prefix):
                continue
            rel = rel[len(prefix) :]
        if not rel or _hard_skip_rel(rel):
            continue
        out.append(rel)
    return out


def enumerate_via_fallback(root: Path) -> tuple[list[str], int]:
    """Walk *root* applying ignore files. Returns (relative files, skipped count)."""
    root_rules = collect_root_fallback_rules(root)
    files: list[str] = []
    skipped = 0

    def walk(current: Path, rel: str, inherited: list[IgnoreRule]) -> None:
        nonlocal skipped
        rules = list(inherited)
        rules.extend(_dir_ignore_rules(rel, current))
        try:
            entries = sorted(current.iterdir(), key=lambda p: p.name.lower())
        except OSError:
            return
        for entry in entries:
            name = entry.name
            child_rel = name if not rel else f"{rel}/{name}"
            if name in _HARD_SKIP_NAMES:
                skipped += 1
                continue
            try:
                is_dir = entry.is_dir() and not entry.is_symlink()
                is_file = entry.is_file() or entry.is_symlink()
            except OSError:
                skipped += 1
                continue
            if path_is_ignored(child_rel, is_dir, rules):
                skipped += 1
                continue
            if is_dir:
                # Nested git work tree: prefer git enumeration for that subtree.
                if is_git_work_tree(entry) and git_available():
                    nested = enumerate_via_git(entry)
                    if nested is not None:
                        for nrel in nested:
                            if _hard_skip_rel(nrel):
                                skipped += 1
                                continue
                            files.append(f"{child_rel}/{nrel}")
                        continue
                walk(entry, child_rel, rules)
            elif is_file:
                files.append(child_rel)

    # Root ignore files are already in root_rules; avoid double-loading at "".
    walk(root, "", root_rules)
    return files, skipped

def enumerate_upload_files(root: Path) -> tuple[list[str], int, str]:
    """List relative file paths under *root* that should be uploaded.

    Returns ``(files, skipped_count, method)`` where *method* is ``git``,
    ``fallback``, or ``passthrough``.
    """
    root = Path(root)
    if not root.is_dir():
        return [], 0, "passthrough"

    if not folder_needs_ignore_filter(root):
        # Still hard-skip .git if somehow present without other ignore signals.
        if (root / ".git").exists():
            files, skipped = enumerate_via_fallback(root)
            return files, skipped, "fallback"
        return [], 0, "passthrough"

    git_files = enumerate_via_git(root)
    if git_files is not None:
        # Estimate skips: count on-disk files not in the git list (best-effort, capped walk).
        allowed = set(git_files)
        skipped = 0
        try:
            for dirpath, dirnames, filenames in os.walk(root):
                # Prune .git always
                if ".git" in dirnames:
                    dirnames.remove(".git")
                    skipped += 1
                rel_dir = Path(dirpath).relative_to(root).as_posix()
                if rel_dir == ".":
                    rel_dir = ""
                for name in filenames:
                    rel = name if not rel_dir else f"{rel_dir}/{name}"
                    if _hard_skip_rel(rel):
                        skipped += 1
                        continue
                    if rel not in allowed:
                        skipped += 1
        except OSError:
            pass
        # Drop missing / non-files (deleted index entries).
        existing = []
        for rel in git_files:
            full = root / rel
            try:
                if full.is_file() or full.is_symlink():
                    existing.append(rel)
            except OSError:
                skipped += 1
        return existing, skipped, "git"

    files, skipped = enumerate_via_fallback(root)
    return files, skipped, "fallback"


def _link_or_copy(src: Path, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.link(src, dest)
    except OSError:
        shutil.copy2(src, dest, follow_symlinks=False)


def stage_filtered_folder(root: Path, relative_files: Iterable[str]) -> Path:
    """Build a temp tree named like *root* containing only *relative_files*."""
    staging = Path(tempfile.mkdtemp(prefix="proton-drive-desktop-upload-"))
    staged_root = staging / root.name
    staged_root.mkdir(parents=True, exist_ok=True)
    for rel in relative_files:
        if not rel or _hard_skip_rel(rel):
            continue
        src = root / rel
        try:
            if not (src.is_file() or src.is_symlink()):
                continue
        except OSError:
            continue
        _link_or_copy(src, staged_root / rel)
    return staging


def prepare_upload_paths(paths: list[str] | tuple[str, ...]) -> PreparedUploads:
    """Expand local upload paths, filtering ignore-matched folder contents.

    Plain files and folders without ignore rules pass through unchanged.
    Filtered folders are replaced by a staging directory of the same basename.
    """
    upload_paths: list[str] = []
    skipped_total = 0
    filtered_folders = 0
    staging_dirs: list[Path] = []

    for raw in paths:
        path = Path(raw)
        try:
            if path.is_file() or path.is_symlink():
                if path.name in _HARD_SKIP_NAMES:
                    skipped_total += 1
                    continue
                upload_paths.append(str(path))
                continue
        except OSError:
            continue
        if not path.is_dir():
            continue

        files, skipped, method = enumerate_upload_files(path)
        if method == "passthrough":
            upload_paths.append(str(path))
            continue

        skipped_total += skipped
        filtered_folders += 1
        if not files:
            # Everything ignored — do not upload an empty shell that still
            # might confuse users; count as skipped folder contents.
            continue
        staging = stage_filtered_folder(path, files)
        staging_dirs.append(staging)
        staged = staging / path.name
        upload_paths.append(str(staged))

    return PreparedUploads(
        upload_paths=upload_paths,
        skipped_count=skipped_total,
        filtered_folder_count=filtered_folders,
        staging_dirs=staging_dirs,
    )
