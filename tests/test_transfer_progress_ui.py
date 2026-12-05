#!/usr/bin/env python3
"""Offline checks that transfer strip does not duplicate progress captions."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from proton_drive_desktop.app import (  # noqa: E402
    transfer_progress_bar_caption,
    transfer_strip_label,
    truncate_transfer_filename,
)
from proton_drive_desktop.cli import TransferProgress  # noqa: E402


def test_single_job_label_omits_percent() -> None:
    progress = TransferProgress(percent=29.42, name="clip.mp4", size_label="1.61 GiB")
    # Single active job: summary stays empty so listing count stays in the footer only.
    label = transfer_strip_label("clip.mp4", progress=progress, active_count=1)
    assert label == ""
    assert transfer_strip_label("1 item", progress=progress, active_count=1) == ""


def test_single_job_bar_owns_percent() -> None:
    progress = TransferProgress(percent=29.42, name="clip.mp4", size_label="1.61 GiB")
    bar_text, fraction = transfer_progress_bar_caption(progress, active_count=1, pending_count=0)
    assert fraction is not None
    assert abs(fraction - 0.2942) < 1e-6
    assert bar_text is not None
    assert "29.4%" in bar_text
    assert "clip.mp4" in bar_text
    assert "1.61 GiB" in bar_text
    # One-decimal percent only; never echo status_text's two-decimal form.
    assert "29.42%" not in bar_text


def test_truncate_transfer_filename() -> None:
    assert truncate_transfer_filename("clip.mp4") == "clip.mp4"
    assert truncate_transfer_filename("short.txt") == "short.txt"
    long_name = "Andris-1159772-sb10.png"
    short = truncate_transfer_filename(long_name)
    assert short.endswith(".png")
    assert "…" in short
    assert len(short) <= 22
    assert long_name not in short or short == long_name
    assert truncate_transfer_filename("a" * 40) == ("a" * 21) + "…"


def test_bar_caption_truncates_long_filename() -> None:
    progress = TransferProgress(percent=0.0, name="Andris-1159772-sb10.png", size_label="306.45 KiB")
    bar_text, fraction = transfer_progress_bar_caption(progress, active_count=1, pending_count=0)
    assert fraction == 0.0
    assert bar_text is not None
    assert "0.0%" in bar_text
    assert "306.45 KiB" in bar_text
    assert "Andris-1159772-sb10.png" not in bar_text
    assert "…" in bar_text
    assert bar_text.endswith("— 0.0% (306.45 KiB)") or "— 0.0% (306.45 KiB)" in bar_text
    name_part = bar_text.split(" — ", 1)[0]
    assert len(name_part) <= 22


def test_multi_job_label_is_summary_only() -> None:
    """Multi-job strip summary stays short; percent lives on the file line only."""
    progress = TransferProgress(percent=10.0, name="a.bin", size_label="1 MiB")
    label = transfer_strip_label("2 running", progress=progress, active_count=2)
    assert label == "2 running"
    assert "10.00%" not in label
    assert "10.0%" not in label
    assert "a.bin" not in label
    bar_text, fraction = transfer_progress_bar_caption(progress, active_count=2, pending_count=0)
    assert fraction is not None
    assert bar_text is not None
    assert "a.bin" in bar_text
    assert "10.0%" in bar_text
    assert "running" not in bar_text


def test_summary_bar_caption() -> None:
    progress = TransferProgress(summary="Uploaded 1 | Queued 0")
    bar_text, fraction = transfer_progress_bar_caption(progress, pending_count=2)
    assert fraction == 1.0
    assert bar_text is not None
    assert "Uploaded 1" in bar_text
    assert "2 queued" in bar_text


def test_sidebar_transfer_stack_widgets() -> None:
    """Sidebar stack keeps summary → file line → ProgressBar → Cancel (no content strip)."""
    text = (ROOT / "proton_drive_desktop" / "app.py").read_text(encoding="utf-8")
    assert "self.transfer_file_label" in text
    assert "show_text=False" in text
    assert 'label=_("Cancel")' in text
    assert "sidebar_toolbar.add_bottom_bar(self.transfer_bar)" in text


if __name__ == "__main__":
    test_single_job_label_omits_percent()
    test_single_job_bar_owns_percent()
    test_truncate_transfer_filename()
    test_bar_caption_truncates_long_filename()
    test_multi_job_label_is_summary_only()
    test_summary_bar_caption()
    test_sidebar_transfer_stack_widgets()
    print("transfer progress UI checks passed")
