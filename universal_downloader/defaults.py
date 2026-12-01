"""Shared user-facing defaults for the Universal Downloader."""
from __future__ import annotations

import os
from pathlib import Path

DEFAULT_CAPTURE_DIR = Path(
    os.environ.get(
        "UNIVERSAL_DOWNLOADER_CAPTURE_DIR",
        r"D:\江湖有旅人\03-生产车间\01-原料库\02-图文原料\_-正在采集",
    )
).expanduser()


def default_output_dir() -> Path:
    """Return the canonical first landing zone for newly collected media."""
    return DEFAULT_CAPTURE_DIR
