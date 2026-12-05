#!/usr/bin/env python3
"""Offline checks for ignore-aware folder upload expansion."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from proton_drive_desktop.upload_ignore import (  # noqa: E402
    enumerate_upload_files,
    folder_needs_ignore_filter,
    is_git_work_tree,
    path_is_ignored,
    prepare_upload_paths,
    _parse_ignore_lines,
)


def _git_init(folder: Path) -> None:
    subprocess.run(["git", "init"], cwd=folder, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=folder, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=folder, check=True, capture_output=True)


def test_hard_skip_git_even_with_negation(tmp_path: Path | None = None) -> None:
    folder = tmp_path or Path("/tmp/proton-drive-desktop-upload-ignore-hard")
    folder.mkdir(parents=True, exist_ok=True)
    (folder / ".gitignore").write_text("!.git/\n", encoding="utf-8")
    _git_init(folder)
    (folder / "readme.txt").write_text("ok", encoding="utf-8")
    # Plant a decoy file inside .git that must never be staged.
    decoy = folder / ".git" / "SECRET_SHOULD_NOT_UPLOAD"
    decoy.write_text("nope", encoding="utf-8")

    files, skipped, method = enumerate_upload_files(folder)
    assert method in ("git", "fallback")
    assert "readme.txt" in files
    assert all(not f.startswith(".git/") and f != ".git" for f in files)
    assert not any("SECRET" in f for f in files)
    assert skipped >= 1

    prepared = prepare_upload_paths([str(folder)])
    try:
        assert not prepared.empty
        staged = Path(prepared.upload_paths[0])
        assert staged.is_dir()
        assert not (staged / ".git").exists()
        assert (staged / "readme.txt").is_file()
    finally:
        prepared.cleanup()
    print("hard skip .git ok")


def test_git_ls_files_respects_gitignore(tmp_path: Path | None = None) -> None:
    folder = tmp_path or Path("/tmp/proton-drive-desktop-upload-ignore-git")
    if folder.exists():
        import shutil

        shutil.rmtree(folder)
    folder.mkdir(parents=True)
    (folder / ".gitignore").write_text("node_modules/\n*.log\n!.keep.log\n", encoding="utf-8")
    (folder / "src").mkdir()
    (folder / "src" / "app.py").write_text("print(1)\n", encoding="utf-8")
    (folder / "node_modules").mkdir()
    (folder / "node_modules" / "pkg.js").write_text("x", encoding="utf-8")
    (folder / "noise.log").write_text("log", encoding="utf-8")
    (folder / ".keep.log").write_text("keep", encoding="utf-8")
    _git_init(folder)
    (folder / ".git" / "info").mkdir(exist_ok=True)
    (folder / ".git" / "info" / "exclude").write_text("secret.env\n", encoding="utf-8")
    (folder / "secret.env").write_text("TOKEN=1\n", encoding="utf-8")

    files, skipped, method = enumerate_upload_files(folder)
    assert method == "git"
    assert "src/app.py" in files
    assert ".keep.log" in files
    assert ".gitignore" in files
    assert "node_modules/pkg.js" not in files
    assert "noise.log" not in files
    assert "secret.env" not in files
    assert skipped >= 3
    print("git ls-files ignore ok")


def test_fallback_without_git_dir(tmp_path: Path | None = None) -> None:
    folder = tmp_path or Path("/tmp/proton-drive-desktop-upload-ignore-fallback")
    if folder.exists():
        import shutil

        shutil.rmtree(folder)
    folder.mkdir(parents=True)
    (folder / ".gitignore").write_text("dist/\n*.pyc\n", encoding="utf-8")
    (folder / "main.py").write_text("x", encoding="utf-8")
    (folder / "dist").mkdir()
    (folder / "dist" / "out.js").write_text("y", encoding="utf-8")
    (folder / "x.pyc").write_text("z", encoding="utf-8")
    assert not is_git_work_tree(folder)
    assert folder_needs_ignore_filter(folder) is True

    files, skipped, method = enumerate_upload_files(folder)
    assert method == "fallback"
    assert "main.py" in files
    assert ".gitignore" in files
    assert "dist/out.js" not in files
    assert "x.pyc" not in files
    assert skipped >= 2
    print("fallback gitignore ok")


def test_plain_folder_passthrough(tmp_path: Path | None = None) -> None:
    folder = tmp_path or Path("/tmp/proton-drive-desktop-upload-ignore-plain")
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "photo.jpg").write_text("img", encoding="utf-8")
    assert folder_needs_ignore_filter(folder) is False
    files, skipped, method = enumerate_upload_files(folder)
    assert method == "passthrough"
    assert files == []
    prepared = prepare_upload_paths([str(folder)])
    try:
        assert prepared.upload_paths == [str(folder)]
        assert prepared.skipped_count == 0
        assert prepared.staging_dirs == []
    finally:
        prepared.cleanup()
    print("plain passthrough ok")


def test_ignore_rule_negation_and_dir_only() -> None:
    rules = _parse_ignore_lines("*.log\n!important.log\nbuild/\n", source_dir="")
    assert path_is_ignored("a.log", False, rules) is True
    assert path_is_ignored("important.log", False, rules) is False
    assert path_is_ignored("build", True, rules) is True
    assert path_is_ignored("build", False, rules) is False  # dir-only
    print("rule negation ok")


def test_single_file_upload_unchanged(tmp_path: Path | None = None) -> None:
    folder = tmp_path or Path("/tmp/proton-drive-desktop-upload-ignore-file")
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / "solo.txt"
    target.write_text("hi", encoding="utf-8")
    prepared = prepare_upload_paths([str(target)])
    try:
        assert prepared.upload_paths == [str(target)]
        assert prepared.staging_dirs == []
    finally:
        prepared.cleanup()
    print("single file unchanged ok")


def test_nested_gitignore_in_fallback(tmp_path: Path | None = None) -> None:
    folder = tmp_path or Path("/tmp/proton-drive-desktop-upload-ignore-nested")
    if folder.exists():
        import shutil

        shutil.rmtree(folder)
    folder.mkdir(parents=True)
    (folder / ".gitignore").write_text("*.tmp\n", encoding="utf-8")
    (folder / "pkg").mkdir()
    (folder / "pkg" / ".gitignore").write_text("cache/\n", encoding="utf-8")
    (folder / "pkg" / "lib.py").write_text("x", encoding="utf-8")
    (folder / "pkg" / "cache").mkdir()
    (folder / "pkg" / "cache" / "x.bin").write_text("y", encoding="utf-8")
    (folder / "root.tmp").write_text("z", encoding="utf-8")

    files, skipped, method = enumerate_upload_files(folder)
    assert method == "fallback"
    assert "pkg/lib.py" in files
    assert "pkg/cache/x.bin" not in files
    assert "root.tmp" not in files
    assert skipped >= 2
    print("nested gitignore ok")


if __name__ == "__main__":
    import tempfile

    with tempfile.TemporaryDirectory(prefix="pdd-upload-ignore-") as td:
        base = Path(td)
        test_hard_skip_git_even_with_negation(base / "hard")
        test_git_ls_files_respects_gitignore(base / "git")
        test_fallback_without_git_dir(base / "fallback")
        test_plain_folder_passthrough(base / "plain")
        test_ignore_rule_negation_and_dir_only()
        test_single_file_upload_unchanged(base / "file")
        test_nested_gitignore_in_fallback(base / "nested")
    print("upload ignore checks passed")
