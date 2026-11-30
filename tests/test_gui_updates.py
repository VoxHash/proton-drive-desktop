#!/usr/bin/env python3
"""Offline unit tests for GitHub Releases GUI update checks (no network)."""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from proton_drive_desktop.gui_updates import (  # noqa: E402
    check_latest_gui_release,
    download_release_tarball,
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


if __name__ == "__main__":
    test_normalize_and_compare()
    test_parse_latest_release()
    test_check_latest_gui_release()
    test_parse_sha256sums()
    test_download_release_tarball_verifies()
    test_download_release_tarball_rejects_mismatch()
    print("gui_updates checks passed")
