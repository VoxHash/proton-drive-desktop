#!/usr/bin/env python3
"""Offline checks for email-free status, short transfer titles, and upload placeholders."""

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
)


def test_sidebar_account_hides_email() -> None:
    assert sidebar_account_text(signed_in=True) == "Account"
    assert sidebar_account_text(signed_in=False) == "Not signed in"
    assert "@" not in sidebar_account_text(signed_in=True)


def test_listing_status_extra_omits_email() -> None:
    assert listing_status_extra() == ""
    assert listing_status_extra(invitation_count=2) == "2 invitations"
    assert listing_status_extra(photos_timeline_count=5) == "5 photos"
    joined = "61 items · " + listing_status_extra()
    assert "@" not in joined
    assert joined.strip().endswith("items") or "61 items" in joined


def test_transfer_title_is_short_item_count() -> None:
    assert _item_count(1) == "1 item"
    assert _item_count(3) == "3 items"
    assert "Uploading" not in _item_count(3)
    assert "Downloading" not in _item_count(3)


def test_pending_upload_names_missing() -> None:
    assert pending_upload_names_missing({"a.bin", "b.bin"}, {"b.bin", "c.bin"}) == ["c.bin"]
    assert pending_upload_names_missing(set(), ["z.mp4"]) == ["z.mp4"]
    assert pending_upload_names_missing({"a"}, {"a"}) == []


def test_uploading_row_icon_and_open_intent() -> None:
    assert file_type_icon(kind="uploading", name="clip.mp4") == "emblem-synchronizing-symbolic"
    assert open_intent_for_kind("uploading") == OPEN_INTENT_REFUSE


def test_upload_toolbar_icon_is_send_not_save() -> None:
    text = (ROOT / "proton_drive_desktop" / "app.py").read_text(encoding="utf-8")
    assert '("document-send-symbolic", _("Upload")' in text or "(\"document-send-symbolic\", _(\"Upload\")" in text
    assert '("document-save-symbolic", _("Upload")' not in text
    assert "(\"document-save-symbolic\", _(\"Upload\")" not in text


if __name__ == "__main__":
    test_sidebar_account_hides_email()
    test_listing_status_extra_omits_email()
    test_transfer_title_is_short_item_count()
    test_pending_upload_names_missing()
    test_uploading_row_icon_and_open_intent()
    test_upload_toolbar_icon_is_send_not_save()
    print("upload UI polish checks passed")
