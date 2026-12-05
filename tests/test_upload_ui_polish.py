#!/usr/bin/env python3
"""Offline checks for sidebar email, transfer strip labels, and upload placeholders."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from proton_drive_desktop.app import (  # noqa: E402
    _item_count,
    file_type_icon,
    listing_status_extra,
    open_intent_for_kind,
    OPEN_INTENT_REFUSE,
    pending_upload_names_missing,
    sidebar_account_text,
    transfer_strip_label,
)
from proton_drive_desktop.cli import TransferProgress  # noqa: E402


def test_sidebar_account_shows_email() -> None:
    assert sidebar_account_text(signed_in=True, email="user@proton.me") == "user@proton.me"
    assert sidebar_account_text(signed_in=True, email="  a@b.co  ") == "a@b.co"
    assert sidebar_account_text(signed_in=True, email="") == "Signed in"
    assert sidebar_account_text(signed_in=False) == "Not signed in"
    assert sidebar_account_text(signed_in=False, email="ignored@x.com") == "Not signed in"


def test_listing_status_extra_omits_email() -> None:
    assert listing_status_extra() == ""
    assert listing_status_extra(invitation_count=2) == "2 invitations"
    assert listing_status_extra(photos_timeline_count=5) == "5 photos"
    joined = "61 items · " + listing_status_extra()
    assert "@" not in joined
    assert joined.strip().endswith("items") or "61 items" in joined


def test_single_transfer_strip_omits_item_count_title() -> None:
    progress = TransferProgress(percent=2.2, name="clip.mp4", size_label="734.40 MiB")
    assert transfer_strip_label("1 item", progress=progress, active_count=1) == ""
    assert transfer_strip_label(_item_count(1), active_count=1) == ""
    assert transfer_strip_label("clip.mp4", active_count=1) == ""


def test_multi_transfer_strip_keeps_queue_summary() -> None:
    progress = TransferProgress(percent=10.0, name="a.bin", size_label="1 MiB")
    label = transfer_strip_label("2 transfers running", progress=progress, active_count=2)
    assert "2 transfers running" in label
    assert "10.00%" in label
    assert "a.bin" in label


def test_pending_upload_names_missing() -> None:
    assert pending_upload_names_missing({"a.bin", "b.bin"}, {"b.bin", "c.bin"}) == ["c.bin"]
    assert pending_upload_names_missing(set(), ["z.mp4"]) == ["z.mp4"]
    assert pending_upload_names_missing({"a"}, {"a"}) == []


def test_uploading_row_icon_and_open_intent() -> None:
    assert file_type_icon(kind="uploading", name="clip.mp4") == "emblem-synchronizing-symbolic"
    assert open_intent_for_kind("uploading") == OPEN_INTENT_REFUSE


def test_upload_toolbar_icon_is_folder_upload() -> None:
    text = (ROOT / "proton_drive_desktop" / "app.py").read_text(encoding="utf-8")
    assert '("folder-upload-symbolic", _("Upload (Ctrl+U)")' in text or (
        "(\"folder-upload-symbolic\", _(\"Upload (Ctrl+U)\")" in text
    )
    assert '("document-send-symbolic", _("Upload")' not in text
    assert "(\"document-send-symbolic\", _(\"Upload\")" not in text
    assert '("document-save-symbolic", _("Upload")' not in text
    svg = ROOT / "data" / "icons" / "hicolor" / "scalable" / "actions" / "folder-upload-symbolic.svg"
    assert svg.is_file()


def test_transfer_strip_lives_in_sidebar() -> None:
    """Active transfers pin under Account/CLI in the left sidebar; footer stays item count."""
    text = (ROOT / "proton_drive_desktop" / "app.py").read_text(encoding="utf-8")
    assert "sidebar_toolbar.add_bottom_bar(self.transfer_bar)" in text
    assert "content_toolbar.add_bottom_bar(self.transfer_bar)" not in text
    assert "content_toolbar.add_bottom_bar(self.status)" in text
    assert 'css_classes=["transfer-strip", "sidebar-transfer"]' in text or (
        '"transfer-strip", "sidebar-transfer"' in text
    )


if __name__ == "__main__":
    test_sidebar_account_shows_email()
    test_listing_status_extra_omits_email()
    test_single_transfer_strip_omits_item_count_title()
    test_multi_transfer_strip_keeps_queue_summary()
    test_pending_upload_names_missing()
    test_uploading_row_icon_and_open_intent()
    test_upload_toolbar_icon_is_folder_upload()
    test_transfer_strip_lives_in_sidebar()
    print("upload UI polish checks passed")
