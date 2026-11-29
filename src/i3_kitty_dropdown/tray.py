"""Launcher for the native X11 XEmbed tray helper."""

from __future__ import annotations

import os

from . import core


def run_tray() -> int:
    if os.environ.get("I3_KITTY_DROPDOWN_NO_TRAY"):
        core.log("tray disabled by I3_KITTY_DROPDOWN_NO_TRAY")
        return 0

    path = core.tray_binary()
    if not path:
        core.log("native tray helper not found; install it with ./install.sh")
        return 1

    try:
        os.execv(path, [path])
    except OSError as exc:
        core.log(f"could not run tray helper {path}: {exc}")
        return 1
    return 1  # unreachable
