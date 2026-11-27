#!/usr/bin/env python3
"""Entry point for LaserCraft Studio 2.0 — Professional Graphics, Vector & Laser Suite."""

import multiprocessing
import os
import sys

from PyQt6.QtGui import QIcon
from PyQt6.QtWidgets import QApplication

from lasercraft import APP_NAME, ORG_NAME, __version__
from lasercraft.core.paths import app_icon_path
from lasercraft.ui.main_window import LaserCraftWindow


def _configure_windows_taskbar_id() -> None:
    """Ensure Windows pins our custom icon in the taskbar instead of python.exe."""
    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                f"{ORG_NAME}.LaserCraftStudio.{__version__}"
            )
        except Exception:
            pass


def main() -> int:
    multiprocessing.freeze_support()
    _configure_windows_taskbar_id()

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(__version__)
    app.setOrganizationName(ORG_NAME)
    app.setDesktopFileName("lasercraft-studio")

    icon_file = app_icon_path()
    if icon_file:
        app.setWindowIcon(QIcon(icon_file))

    window = LaserCraftWindow()
    window.show()

    # Open any files passed on the command line (e.g. "Open With..." or double-clicking .lcproj)
    for arg in sys.argv[1:]:
        if os.path.isfile(arg):
            window.open_path(os.path.abspath(arg))

    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
