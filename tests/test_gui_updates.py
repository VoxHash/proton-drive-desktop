#!/usr/bin/env python3
"""Offline unit tests for GitHub Releases GUI update checks (no network)."""

from __future__ import annotations

import io
import sys
import tarfile
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from proton_drive_desktop.gui_updates import (  # noqa: E402
    apply_gui_update,
    check_latest_gui_release,
    detect_install_layout,
    download_release_tarball,
    install_user_prefix_from_tree,
    is_newer_version,
    normalize_version,
    parse_latest_release_payload,
    parse_sha256sums,
    sha256_bytes,
)


def _sample_payload(*, tag: str = "v1.19.0") -> dict:
    return {
        "tag_name": tag,
        "html_url": f"https://github.com/VoxHash/proton-drive-desktop/releases/tag/{tag}",
        "body": "notes",
        "assets": [
            {
                "name": "proton-drive-desktop-1.19.0.tar.gz",
                "browser_download_url": (
                    "https://github.com/VoxHash/proton-drive-desktop/releases/"
                    "download/v1.19.0/proton-drive-desktop-1.19.0.tar.gz"
                ),
            },
            {
                "name": "SHA256SUMS",
                "browser_download_url": (
                    "https://github.com/VoxHash/proton-drive-desktop/releases/"
                    "download/v1.19.0/SHA256SUMS"
                ),
            },
            {
                "name": "ProtonDriveDesktop-1.19.0-x86_64.AppImage",
                "browser_download_url": (
                    "https://github.com/VoxHash/proton-drive-desktop/releases/"
                    "download/v1.19.0/ProtonDriveDesktop-1.19.0-x86_64.AppImage"
                ),
            },
        ],
    }


def test_normalize_and_compare() -> None:
    assert normalize_version("v1.19.0") == (1, 19, 0)
    assert normalize_version("1.18.2") == (1, 18, 2)
    assert normalize_version("bogus") == ()
    assert is_newer_version("1.19.0", "1.18.2")
    assert is_newer_version("v1.19.0", "1.19.0") is False
    assert is_newer_version("1.18.2", "1.19.0") is False
    assert is_newer_version("1.19", "1.18.9")
    print("compare ok")


def test_parse_latest_release() -> None:
    newer = parse_latest_release_payload(_sample_payload(), local_version="1.18.2")
    assert newer.update_available is True
    assert newer.version == "1.19.0"
    assert newer.tarball_name == "proton-drive-desktop-1.19.0.tar.gz"
    assert newer.sha256sums_url.endswith("SHA256SUMS")
    assert newer.appimage_name.endswith(".AppImage")
    assert newer.appimage_url.endswith(".AppImage")
    assert "newer GUI" in newer.status_line

    current = parse_latest_release_payload(_sample_payload(), local_version="1.19.0")
    assert current.update_available is False
    assert "latest GUI" in current.status_line
    print("parse ok")


def test_check_latest_gui_release() -> None:
    info = check_latest_gui_release(
        local_version="1.0.0",
        fetch=lambda _url: _sample_payload(tag="v1.19.0"),
    )
    assert info.update_available is True
    assert info.tag == "v1.19.0"

    def boom(_url: str):
        raise OSError("offline")

    try:
        check_latest_gui_release(fetch=boom)
        raise AssertionError("expected RuntimeError")
    except RuntimeError as exc:
        assert "Could not check GitHub Releases" in str(exc)
    print("check ok")


def test_parse_sha256sums() -> None:
    text = (
        "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa  "
        "proton-drive-desktop-1.19.0.tar.gz\n"
        "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb *"
        "SHA256SUMS\n"
    )
    found = parse_sha256sums(text)
    assert found["proton-drive-desktop-1.19.0.tar.gz"].startswith("aaaa")
    assert found["SHA256SUMS"].startswith("bbbb")
    print("sums ok")


def test_download_release_tarball_verifies() -> None:
    blob = b"gui-tarball-bytes"
    digest = sha256_bytes(blob)
    info = parse_latest_release_payload(_sample_payload(), local_version="1.0.0")
    sums = f"{digest}  {info.tarball_name}\n"

    def fetch(url: str) -> bytes:
        if url.endswith("SHA256SUMS"):
            return sums.encode("utf-8")
        if url.endswith(".tar.gz"):
            return blob
        raise AssertionError(url)

    with tempfile.TemporaryDirectory() as tmp:
        path = download_release_tarball(info, Path(tmp), fetch=fetch)
        assert path.name == info.tarball_name
        assert path.read_bytes() == blob
    print("download ok")


def test_download_release_tarball_rejects_mismatch() -> None:
    info = parse_latest_release_payload(_sample_payload(), local_version="1.0.0")
    sums = (
        "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa  "
        f"{info.tarball_name}\n"
    )

    def fetch(url: str) -> bytes:
        if url.endswith("SHA256SUMS"):
            return sums.encode("utf-8")
        return b"different-bytes"

    with tempfile.TemporaryDirectory() as tmp:
        try:
            download_release_tarball(info, Path(tmp), fetch=fetch)
            raise AssertionError("expected checksum mismatch")
        except RuntimeError as exc:
            assert "Checksum mismatch" in str(exc)
    print("mismatch ok")


def test_detect_install_layout() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp)
        user_lib = home / ".local" / "lib" / "proton-drive-desktop" / "proton_drive_desktop"
        user_lib.mkdir(parents=True)
        fake_mod = user_lib / "gui_updates.py"
        fake_mod.write_text("# stub\n", encoding="utf-8")
        layout = detect_install_layout(package_file=fake_mod, home=home, environ={})
        assert layout.kind == "user"
        assert layout.can_apply is True

        appimage = home / "ProtonDriveDesktop.AppImage"
        appimage.write_bytes(b"AI")
        layout_ai = detect_install_layout(
            package_file=fake_mod,
            home=home,
            environ={"APPIMAGE": str(appimage)},
        )
        assert layout_ai.kind == "appimage"
        assert layout_ai.can_apply is True
        assert layout_ai.replace_path == appimage

        sys_mod = Path("/usr/lib/proton-drive-desktop/proton_drive_desktop/gui_updates.py")
        layout_sys = detect_install_layout(package_file=sys_mod, home=home, environ={})
        assert layout_sys.kind == "system"
        assert layout_sys.can_apply is False
        assert "silently" in layout_sys.reason.lower() or "elevate" in layout_sys.reason.lower()
    print("layout ok")


def _mini_source_tree(root: Path) -> Path:
    """Minimal tree shaped like the release source archive."""
    src = root / "proton-drive-desktop-9.9.9"
    pkg = src / "proton_drive_desktop"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text('__version__ = "9.9.9"\n', encoding="utf-8")
    scripts = src / "scripts"
    scripts.mkdir()
    (scripts / "proton-drive-desktop").write_text("#!/usr/bin/env python3\nprint('ok')\n", encoding="utf-8")
    data = src / "data"
    data.mkdir()
    (data / "io.github.voxhash.ProtonDriveDesktop.desktop").write_text(
        "[Desktop Entry]\nName=Proton Drive\nExec=proton-drive-desktop\nTryExec=proton-drive-desktop\n",
        encoding="utf-8",
    )
    (data / "io.github.voxhash.ProtonDriveDesktop.metainfo.xml").write_text(
        "<component/>\n", encoding="utf-8"
    )
    icons = data / "icons" / "hicolor" / "scalable" / "apps"
    icons.mkdir(parents=True)
    (icons / "io.github.voxhash.ProtonDriveDesktop.svg").write_text("<svg/>\n", encoding="utf-8")
    po = src / "po"
    po.mkdir()
    return src


def test_install_user_prefix_from_tree() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        src = _mini_source_tree(root)
        prefix = root / "prefix"
        launcher = install_user_prefix_from_tree(src, prefix=prefix)
        assert launcher.is_file()
        assert (prefix / "lib" / "proton-drive-desktop" / "proton_drive_desktop" / "__init__.py").is_file()
        desktop = (prefix / "share" / "applications" / "io.github.voxhash.ProtonDriveDesktop.desktop").read_text(
            encoding="utf-8"
        )
        assert f"Exec={launcher}" in desktop
        assert f"TryExec={launcher}" in desktop
        # Must not create or touch proton-drive CLI
        assert not (prefix / "bin" / "proton-drive").exists()
    print("user-install ok")


def test_apply_gui_update_user() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        src = _mini_source_tree(root)
        # Build a real gzip tarball of the mini tree
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as archive:
            archive.add(src, arcname=src.name)
        blob = buf.getvalue()
        digest = sha256_bytes(blob)
        info = parse_latest_release_payload(_sample_payload(tag="v9.9.9"), local_version="1.0.0")
        # Force tarball name to match what download expects from info
        info = parse_latest_release_payload(
            {
                **_sample_payload(tag="v9.9.9"),
                "assets": [
                    {
                        "name": "proton-drive-desktop-9.9.9.tar.gz",
                        "browser_download_url": "https://example.test/proton-drive-desktop-9.9.9.tar.gz",
                    },
                    {
                        "name": "SHA256SUMS",
                        "browser_download_url": "https://example.test/SHA256SUMS",
                    },
                ],
            },
            local_version="1.0.0",
        )
        sums = f"{digest}  {info.tarball_name}\n"

        def fetch(url: str) -> bytes:
            if url.endswith("SHA256SUMS"):
                return sums.encode("utf-8")
            if url.endswith(".tar.gz"):
                return blob
            raise AssertionError(url)

        home = root / "home"
        home.mkdir()
        layout = detect_install_layout(
            package_file=home / ".local" / "lib" / "proton-drive-desktop" / "proton_drive_desktop" / "gui_updates.py",
            home=home,
            environ={},
        )
        # Pretend user layout even before install by using source layout with same relaunch
        from proton_drive_desktop.gui_updates import InstallLayout

        layout = InstallLayout(
            kind="user",
            can_apply=True,
            reason="",
            relaunch_cmd=(str(home / ".local" / "bin" / "proton-drive-desktop"),),
        )
        result = apply_gui_update(info, layout=layout, fetch=fetch, home=home)
        assert result.version == "9.9.9"
        assert (home / ".local" / "bin" / "proton-drive-desktop").is_file()
        assert not (home / ".local" / "bin" / "proton-drive").exists()
    print("apply-user ok")


def test_apply_gui_update_appimage() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        current = root / "ProtonDriveDesktop-old.AppImage"
        current.write_bytes(b"old-appimage")
        blob = b"new-appimage-bytes"
        digest = sha256_bytes(blob)
        info = parse_latest_release_payload(_sample_payload(tag="v1.21.0"), local_version="1.0.0")
        sums = (
            f"{digest}  {info.appimage_name}\n"
            f"{'a' * 64}  {info.tarball_name}\n"
        )

        def fetch(url: str) -> bytes:
            if url.endswith("SHA256SUMS"):
                return sums.encode("utf-8")
            if url.endswith(".AppImage"):
                return blob
            raise AssertionError(url)

        from proton_drive_desktop.gui_updates import InstallLayout

        layout = InstallLayout(
            kind="appimage",
            can_apply=True,
            reason="",
            relaunch_cmd=(str(current),),
            replace_path=current,
        )
        result = apply_gui_update(info, layout=layout, fetch=fetch)
        assert current.read_bytes() == blob
        assert result.relaunch_cmd[0] == str(current)
    print("apply-appimage ok")


def test_apply_gui_update_rejects_system() -> None:
    info = parse_latest_release_payload(_sample_payload(), local_version="1.0.0")
    from proton_drive_desktop.gui_updates import InstallLayout

    layout = InstallLayout(
        kind="system",
        can_apply=False,
        reason="no silent root",
        relaunch_cmd=(),
    )
    try:
        apply_gui_update(info, layout=layout, fetch=lambda _u: b"")
        raise AssertionError("expected RuntimeError")
    except RuntimeError as exc:
        assert "silent" in str(exc).lower() or "not available" in str(exc).lower() or "no silent" in str(exc).lower()
    print("apply-system ok")


if __name__ == "__main__":
    test_normalize_and_compare()
    test_parse_latest_release()
    test_check_latest_gui_release()
    test_parse_sha256sums()
    test_download_release_tarball_verifies()
    test_download_release_tarball_rejects_mismatch()
    test_detect_install_layout()
    test_install_user_prefix_from_tree()
    test_apply_gui_update_user()
    test_apply_gui_update_appimage()
    test_apply_gui_update_rejects_system()
    print("gui_updates checks passed")
