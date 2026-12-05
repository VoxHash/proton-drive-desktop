#!/usr/bin/env python3
"""Offline checks that a single transfer does not duplicate progress captions."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from proton_drive_desktop.app import (  # noqa: E402
    transfer_progress_bar_caption,
    transfer_strip_label,
)
from proton_drive_desktop.cli import TransferProgress  # noqa: E402


def test_single_job_label_omits_percent() -> None:
    progress = TransferProgress(percent=29.42, name="clip.mp4", size_label="1.61 GiB")
    # Single active job: left strip stays empty so it does not stack under footer "{n} items".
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
    # Bar uses one-decimal percent; status_text uses two — only one UI surface should show it.
    assert "29.42%" not in bar_text


def test_multi_job_label_includes_detail() -> None:
    progress = TransferProgress(percent=10.0, name="a.bin", size_label="1 MiB")
    label = transfer_strip_label("2 transfers running", progress=progress, active_count=2)
    assert "2 transfers running" in label
    assert "10.00%" in label
    assert "a.bin" in label


def test_summary_bar_caption() -> None:
    progress = TransferProgress(summary="Uploaded 1 | Queued 0")
    bar_text, fraction = transfer_progress_bar_caption(progress, pending_count=2)
    assert fraction == 1.0
    assert bar_text is not None
    assert "Uploaded 1" in bar_text
    assert "2 queued" in bar_text


if __name__ == "__main__":
    test_single_job_label_omits_percent()
    test_single_job_bar_owns_percent()
    test_multi_job_label_includes_detail()
    test_summary_bar_caption()
    print("transfer progress UI checks passed")
