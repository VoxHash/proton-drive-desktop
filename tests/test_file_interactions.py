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
    BrowseLocation,
    NavigationHistory,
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
    assert mouse_button_action(_GDK_BUTTON_BACK) == "history-back"
    assert mouse_button_action(_GDK_BUTTON_FORWARD) == "history-forward"
    assert mouse_button_action(Gdk.BUTTON_MIDDLE) == "open"
    assert mouse_button_action(Gdk.BUTTON_PRIMARY) is None
    assert mouse_button_action(Gdk.BUTTON_SECONDARY) is None


def _loc(path: str, *crumb_paths: str) -> BrowseLocation:
    crumbs = tuple((p.rsplit("/", 1)[-1] or p, p) for p in crumb_paths) or (
        ("My files", "/my-files"),
    )
    section = "/my-files"
    if path.startswith("/photos") or path.startswith("/albums"):
        section = "/photos"
    elif path.startswith("/shared"):
        section = "/shared-with-me"
    elif path.startswith("/trash"):
        section = "/trash"
    return BrowseLocation(section=section, path=path, crumbs=crumbs)


def test_navigation_history_browser_semantics() -> None:
    hist = NavigationHistory(max_entries=8)
    a = _loc("/my-files", "/my-files")
    b = _loc("/my-files/Docs", "/my-files", "/my-files/Docs")
    c = _loc("/my-files/Docs/Work", "/my-files", "/my-files/Docs", "/my-files/Docs/Work")
    assert not hist.can_go_back()
    assert not hist.can_go_forward()
    hist.record_navigation(a)
    hist.record_navigation(b)
    assert hist.can_go_back()
    assert not hist.can_go_forward()
    back_to_b = hist.go_back(c)
    assert back_to_b == b
    assert hist.can_go_forward()
    forward_to_c = hist.go_forward(b)
    assert forward_to_c == c
    assert not hist.can_go_forward()
    # New branch clears forward
    hist.go_back(c)
    hist.record_navigation(b)
    assert not hist.can_go_forward()


def test_navigation_history_bounded() -> None:
    hist = NavigationHistory(max_entries=3)
    for index in range(6):
        hist.record_navigation(_loc(f"/my-files/{index}", "/my-files", f"/my-files/{index}"))
    assert hist.can_go_back()
    # Only last 3 previous locations retained
    seen: list[str] = []
    current = _loc("/my-files/current", "/my-files", "/my-files/current")
    while hist.can_go_back():
        current = hist.go_back(current)  # type: ignore[assignment]
        assert current is not None
        seen.append(current.path)
    assert seen == ["/my-files/5", "/my-files/4", "/my-files/3"]


def test_window_shortcut_accels_documented() -> None:
    text = (ROOT / "proton_drive_desktop" / "app.py").read_text(encoding="utf-8")
    for needle in (
        'set_accels_for_action("win.find", ["<Primary>f"])',
        'set_accels_for_action("win.refresh", ["F5", "<Primary>r"])',
        'set_accels_for_action("win.history-back", ["<Alt>Left"])',
        'set_accels_for_action("win.history-forward", ["<Alt>Right"])',
        'set_accels_for_action("win.go-up", ["<Alt>Up"])',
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
    test_navigation_history_browser_semantics()
    test_navigation_history_bounded()
    test_window_shortcut_accels_documented()
    print("file interaction checks passed")
