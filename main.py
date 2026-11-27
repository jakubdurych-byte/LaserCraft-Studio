#!/usr/bin/env python3
"""Entry point for LaserCraft Studio 2.0 — Professional Graphics, Vector & Laser Suite."""

import os
import sys

from PyQt6.QtGui import QIcon
from PyQt6.QtWidgets import QApplication

from lasercraft import APP_NAME, ORG_NAME, __version__
from lasercraft.ui.main_window import LaserCraftWindow


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(__version__)
    app.setOrganizationName(ORG_NAME)
    app.setDesktopFileName("lasercraft-studio")

    base_dir = os.path.dirname(os.path.abspath(__file__))
    for rel in ("assets/icon.svg", "assets/icon.png"):
        icon_path = os.path.join(base_dir, rel)
        if os.path.isfile(icon_path):
            app.setWindowIcon(QIcon(icon_path))
            break

    window = LaserCraftWindow()
    window.show()

    # Open any files passed on the command line (e.g. "Open With..." in file manager)
    for arg in sys.argv[1:]:
        if os.path.isfile(arg):
            window.open_path(os.path.abspath(arg))

    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
