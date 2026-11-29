"""Command line entry point."""

from __future__ import annotations

import argparse
import os

from . import __version__, core


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="i3-kitty-dropdown",
        description="Tray-aware dropdown terminal for i3 and kitty.",
    )
    action = parser.add_mutually_exclusive_group()
    action.add_argument(
        "--toggle",
        action="store_true",
        help="toggle the dropdown (the hotkey wrapper uses this)",
    )
    action.add_argument(
        "--show", action="store_true", help="show and focus the dropdown"
    )
    action.add_argument("--hide", action="store_true", help="hide the dropdown")
    action.add_argument(
        "--close-terminal",
        action="store_true",
        help="close the kitty terminal and its server",
    )
    action.add_argument(
        "--status",
        action="store_true",
        help="print visible, hidden or stopped",
    )
    action.add_argument(
        "--tray",
        action="store_true",
        help="run the native X11 tray helper",
    )
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {__version__}"
    )
    args = parser.parse_args(argv)

    if args.status:
        print(core.current_state())
        return 0

    if args.tray:
        from .tray import run_tray

        return run_tray()

    if not any((args.toggle, args.show, args.hide, args.close_terminal)):
        # No action means "run the tray", matching niri-kitty-dropdown.
        from .tray import run_tray

        return run_tray()

    fd = core.acquire_lock(core.TOGGLE_LOCK)
    if fd is None:
        # Another invocation is already toggling; drop this press.
        return 0
    try:
        if args.show:
            core.show()
        elif args.hide:
            core.hide()
        elif args.close_terminal:
            core.close_terminal()
        else:
            core.toggle()
    except Exception as exc:
        core.log(f"error: {exc}")
        return 1
    finally:
        os.close(fd)

    if args.toggle or args.show:
        core.ensure_tray_running()
    return 0
