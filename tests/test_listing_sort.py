#!/usr/bin/env python3
"""Offline checks for client-side Name / Modified / Size listing sort."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from proton_drive_desktop.app import (  # noqa: E402
    compare_listing_items,
    normalize_list_sort_column,
    normalize_list_sort_direction,
)
from proton_drive_desktop import config  # noqa: E402


def test_normalize_list_sort_column() -> None:
    assert normalize_list_sort_column("name") == "name"
    assert normalize_list_sort_column("Modified") == "modified"
    assert normalize_list_sort_column("SIZE") == "size"
    assert normalize_list_sort_column("") == "name"
    assert normalize_list_sort_column(None) == "name"
    assert normalize_list_sort_column("owner") == "name"


def test_normalize_list_sort_direction() -> None:
    assert normalize_list_sort_direction("asc") == "asc"
    assert normalize_list_sort_direction("DESC") == "desc"
    assert normalize_list_sort_direction("descending") == "desc"
    assert normalize_list_sort_direction("") == "asc"
    assert normalize_list_sort_direction(None) == "asc"


def test_compare_folders_first() -> None:
    assert (
        compare_listing_items(
            a_kind="folder",
            a_name="Zoo",
            a_modified="2024-01-01T00:00:00Z",
            a_size=None,
            b_kind="file",
            b_name="alpha.txt",
            b_modified="2025-01-01T00:00:00Z",
            b_size=10,
            column="name",
        )
        < 0
    )
    assert (
        compare_listing_items(
            a_kind="file",
            a_name="alpha.txt",
            a_modified="",
            a_size=1,
            b_kind="album",
            b_name="Vacation",
            b_modified="2024-06-01T00:00:00Z",
            b_size=None,
            column="name",
        )
        > 0
    )


def test_compare_by_name_casefold() -> None:
    assert (
        compare_listing_items(
            a_kind="file",
            a_name="beta.txt",
            a_modified="",
            a_size=1,
            b_kind="file",
            b_name="Alpha.txt",
            b_modified="",
            b_size=2,
            column="name",
        )
        > 0
    )


def test_compare_by_size_and_modified() -> None:
    assert (
        compare_listing_items(
            a_kind="file",
            a_name="a.bin",
            a_modified="2024-01-01T00:00:00Z",
            a_size=100,
            b_kind="file",
            b_name="b.bin",
            b_modified="2024-01-01T00:00:00Z",
            b_size=200,
            column="size",
        )
        < 0
    )
    assert (
        compare_listing_items(
            a_kind="file",
            a_name="a.bin",
            a_modified="2025-01-01T00:00:00Z",
            a_size=100,
            b_kind="file",
            b_name="b.bin",
            b_modified="2024-01-01T00:00:00Z",
            b_size=200,
            column="modified",
        )
        > 0
    )
    assert (
        compare_listing_items(
            a_kind="file",
            a_name="a.bin",
            a_modified="",
            a_size=100,
            b_kind="file",
            b_name="b.bin",
            b_modified="2024-01-01T00:00:00Z",
            b_size=200,
            column="modified",
        )
        > 0
    )


def test_config_list_sort_defaults(tmp_path: Path | None = None) -> None:
    folder = tmp_path or Path("/tmp/proton-drive-desktop-sort-config-test")
    folder.mkdir(parents=True, exist_ok=True)
    original_dir, original_path = config.CONFIG_DIR, config.CONFIG_PATH
    config.CONFIG_DIR = folder
    config.CONFIG_PATH = folder / "gui.json"
    try:
        config.save(
            {
                "theme": "dark",
                "language": "en",
                "download_folder": str(folder),
                "cli_path": "",
                "autostart": False,
                "sync_folder": str(folder),
                "sync_enabled": False,
                "list_sort_column": "SIZE",
                "list_sort_direction": "DESC",
            }
        )
        loaded = config.load()
        assert loaded["list_sort_column"] == "size"
        assert loaded["list_sort_direction"] == "desc"
        config.save(
            {
                "theme": "dark",
                "language": "en",
                "download_folder": str(folder),
                "cli_path": "",
                "autostart": False,
                "sync_folder": str(folder),
                "sync_enabled": False,
                "list_sort_column": "owner",
                "list_sort_direction": "sideways",
            }
        )
        loaded = config.load()
        assert loaded["list_sort_column"] == "name"
        assert loaded["list_sort_direction"] == "asc"
    finally:
        config.CONFIG_DIR = original_dir
        config.CONFIG_PATH = original_path


if __name__ == "__main__":
    test_normalize_list_sort_column()
    test_normalize_list_sort_direction()
    test_compare_folders_first()
    test_compare_by_name_casefold()
    test_compare_by_size_and_modified()
    test_config_list_sort_defaults()
    print("listing sort checks passed")
