#!/usr/bin/env python3
"""Offline checks for Delete/Backspace trash keys and context-click selection."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import gi

gi.require_version("Gdk", "4.0")
from gi.repository import Gdk  # noqa: E402

from proton_drive_desktop.app import (  # noqa: E402
    _GDK_BUTTON_BACK,
    _GDK_BUTTON_FORWARD,
    context_click_selection_action,
    key_requests_trash,
    mouse_button_action,
)


def test_key_requests_trash() -> None:
    assert key_requests_trash(Gdk.KEY_Delete)
    assert key_requests_trash(Gdk.KEY_KP_Delete)
    assert key_requests_trash(Gdk.KEY_BackSpace)
    assert not key_requests_trash(Gdk.KEY_Return)
    assert not key_requests_trash(Gdk.KEY_F2)
    assert not key_requests_trash(Gdk.KEY_Escape)
    assert not key_requests_trash(Gdk.KEY_a)


def test_context_click_selection_action() -> None:
    assert (
        context_click_selection_action(already_selected=False, ctrl_held=False) == "exclusive"
    )
    assert context_click_selection_action(already_selected=True, ctrl_held=False) == "keep"
    assert context_click_selection_action(already_selected=False, ctrl_held=True) == "additive"
    assert context_click_selection_action(already_selected=True, ctrl_held=True) == "additive"


def test_mouse_button_action() -> None:
    assert mouse_button_action(_GDK_BUTTON_BACK) == "go-up"
    assert mouse_button_action(Gdk.BUTTON_MIDDLE) == "open"
    assert mouse_button_action(_GDK_BUTTON_FORWARD) is None
    assert mouse_button_action(Gdk.BUTTON_PRIMARY) is None
    assert mouse_button_action(Gdk.BUTTON_SECONDARY) is None


def test_window_shortcut_accels_documented() -> None:
    text = (ROOT / "proton_drive_desktop" / "app.py").read_text(encoding="utf-8")
    for needle in (
        'set_accels_for_action("win.find", ["<Primary>f"])',
        'set_accels_for_action("win.refresh", ["F5", "<Primary>r"])',
        'set_accels_for_action("win.go-up", ["<Alt>Left", "<Alt>Up"])',
        'set_accels_for_action("win.new-folder", ["<Primary><Shift>n"])',
        'set_accels_for_action("win.upload", ["<Primary>u"])',
        'set_accels_for_action("win.download", ["<Primary><Shift>s"])',
        'set_accels_for_action("win.view-list", ["<Primary>1"])',
        'set_accels_for_action("win.view-grid", ["<Primary>2"])',
        'set_accels_for_action("win.cancel-transfer", ["<Primary><Shift>Escape"])',
        'set_accels_for_action("win.select-all", ["<Primary>a"])',
    ):
        assert needle in text


if __name__ == "__main__":
    test_key_requests_trash()
    test_context_click_selection_action()
    test_mouse_button_action()
    test_window_shortcut_accels_documented()
    print("file interaction checks passed")
