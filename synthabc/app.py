"""Start SynthABC: python SynthABC/run.py [sheet.abc] [--audio recording.opus ...]"""

import argparse
import os
import signal
import sys


def main(argv=None):
    from . import config as C

    C.apply_cuda_visible_devices()            # before anything can import torch
    parser = argparse.ArgumentParser(prog="SynthABC", description="Synthesizer V-style editor for YuE2 / SheetSage2 ABC sheets")
    parser.add_argument("sheet", nargs="?", help="an .abc sheet to open, or a minted track's folder (its score.abc, else its abc_tokens.npy)")
    parser.add_argument("--audio", nargs="*", default=[], help="recordings to add (otherwise found by the sheet's name)")
    args = parser.parse_args(argv)

    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication

    from .ui import icons, theme
    from .ui.main_window import MainWindow

    signal.signal(signal.SIGINT, signal.SIG_DFL)   # Ctrl+C in the terminal ends the app (Qt's loop never returns to Python's handler)
    theme.ignore_desktop_fonts()
    app = QApplication(sys.argv[:1])
    app.setApplicationName("SynthABC")
    app.setDesktopFileName("SynthABC")        # matches launcher/SynthABC.desktop, so the taskbar shows its icon
    app.setWindowIcon(QIcon(icons.app_pixmap()))
    theme.apply(app)
    window = MainWindow()
    window.show()
    if args.sheet:
        window.open(os.path.abspath(args.sheet))
    for path in args.audio:
        window.s.add_audio(os.path.abspath(path))
    return app.exec()
