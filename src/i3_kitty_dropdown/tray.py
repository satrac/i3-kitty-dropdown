"""Qt tray front-end.

On X11 QSystemTrayIcon normally docks into an XEmbed tray such as i3bar.  If
the active Qt platform theme provides a StatusNotifierItem implementation
(the KDE theme does), Qt uses D-Bus instead; ``snixembed`` bridges that back
into i3bar's XEmbed tray.
"""

from __future__ import annotations

import os
import sys
from typing import Callable

from . import core


def run_tray() -> int:
    lock_fd = core.acquire_lock(core.TRAY_LOCK)
    if lock_fd is None:
        core.log("tray service already running; exiting")
        return 0
    try:
        return _run_tray_locked()
    finally:
        os.close(lock_fd)


def _run_tray_locked() -> int:
    try:
        from PySide6.QtCore import QTimer, Qt
        from PySide6.QtGui import QAction, QColor, QFont, QIcon, QPainter, QPixmap
        from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon
    except Exception as exc:  # pragma: no cover - depends on the host
        core.log(f"cannot load PySide6: {exc}")
        return 1

    app = QApplication([sys.argv[0]])
    app.setApplicationName("i3-kitty-dropdown")
    app.setQuitOnLastWindowClosed(False)

    def make_icon(state: str) -> QIcon:
        pixmap = QPixmap(64, 64)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#1f2430"))
        painter.drawRoundedRect(2, 2, 60, 60, 14, 14)
        painter.setPen(QColor("#f3f4f6"))
        font = QFont("monospace")
        font.setPixelSize(28)
        font.setBold(True)
        painter.setFont(font)
        painter.drawText(pixmap.rect(), Qt.AlignmentFlag.AlignCenter, ">_")
        dot_color = {
            "visible": "#22c55e",
            "hidden": "#94a3b8",
            "stopped": "#f59e0b",
        }[state]
        painter.setPen(QColor("#1f2430"))
        painter.setBrush(QColor(dot_color))
        painter.drawEllipse(43, 43, 17, 17)
        painter.end()
        return QIcon(pixmap)

    icons = {state: make_icon(state) for state in ("visible", "hidden", "stopped")}

    tray = QSystemTrayIcon(icons["stopped"])
    tray.setToolTip("i3 Kitty Dropdown: starting")

    menu = QMenu()
    toggle_action = QAction("Toggle dropdown", menu)
    close_action = QAction("Close terminal", menu)
    quit_action = QAction("Quit tray", menu)
    menu.addAction(toggle_action)
    menu.addAction(close_action)
    menu.addSeparator()
    menu.addAction(quit_action)
    tray.setContextMenu(menu)

    state_holder: dict[str, str | None] = {"state": None}
    error_holder: dict[str, str | None] = {"error": None}
    host_ready = QSystemTrayIcon.isSystemTrayAvailable()

    def refresh() -> None:
        nonlocal host_ready
        try:
            state = core.current_state()
            error = None
        except Exception as exc:
            core.log(f"state check failed: {exc}")
            state = "stopped"
            error = str(exc)

        if error != error_holder["error"]:
            if error:
                core.log(f"state check failed: {error}")
            error_holder["error"] = error

        if state != state_holder["state"]:
            state_holder["state"] = state
            tray.setIcon(icons[state])
            tray.setToolTip(f"i3 Kitty Dropdown: {state}")
            core.log(f"state: {state}")

        now_ready = QSystemTrayIcon.isSystemTrayAvailable()
        if now_ready and not host_ready:
            tray.hide()
            tray.show()
            core.log("tray host is available; re-registered")
        host_ready = now_ready

    def run_locked(callback: Callable[[], None]) -> None:
        fd = core.acquire_lock(core.TOGGLE_LOCK)
        if fd is None:
            return
        try:
            callback()
        except Exception as exc:
            core.log(f"{callback.__name__} failed: {exc}")
        finally:
            os.close(fd)
        refresh()

    def on_toggle() -> None:
        run_locked(core.toggle)

    def on_close() -> None:
        run_locked(core.close_terminal)

    def on_quit() -> None:
        run_locked(core.hide)
        tray.hide()
        app.quit()

    def on_activated(reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.MiddleClick,
        ):
            on_toggle()

    toggle_action.triggered.connect(on_toggle)
    close_action.triggered.connect(on_close)
    quit_action.triggered.connect(on_quit)
    tray.activated.connect(on_activated)

    tray.show()
    refresh()
    core.log("tray service ready")

    timer = QTimer(app)
    timer.setInterval(1000)
    timer.timeout.connect(refresh)
    timer.start()

    return app.exec()
