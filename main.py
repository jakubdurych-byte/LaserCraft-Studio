#!/usr/bin/env python3
"""Entry point for LaserCraft Studio — Converter, Background Remover & Laser SVG Editor."""

import os
import sys

from PyQt6.QtGui import QIcon
from PyQt6.QtWidgets import QApplication

from converter_app.ui import ConverterMainWindow


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("LaserCraft Studio")
    app.setDesktopFileName("lasercraft-studio")

    base_dir = os.path.dirname(os.path.abspath(__file__))
    icon_svg = os.path.join(base_dir, "assets", "icon.svg")
    icon_png = os.path.join(base_dir, "assets", "icon.png")
    if os.path.isfile(icon_svg):
        app.setWindowIcon(QIcon(icon_svg))
    elif os.path.isfile(icon_png):
        app.setWindowIcon(QIcon(icon_png))

    window = ConverterMainWindow()
    window.show()

    # Load file if passed as a command-line argument (e.g. via "Open With..." in file manager)
    if len(sys.argv) > 1 and os.path.isfile(sys.argv[1]):
        window.load_file(os.path.abspath(sys.argv[1]))

    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
