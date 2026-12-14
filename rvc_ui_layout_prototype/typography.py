"""App-local text rendering; never changes Windows display/font settings."""
import os
import sys
from PySide6.QtGui import QFont


def configure_platform():
    # Run before QApplication. Explicit platform choices (e.g. offscreen QA)
    # remain usable. FreeType is bundled with the Qt Windows platform plugin.
    if sys.platform == 'win32':
        os.environ.setdefault('QT_QPA_PLATFORM', 'windows:fontengine=freetype')


def tune_font(font):
    # Light vertical hinting preserves letter spacing across fractional DPI.
    # Retain each control's existing size/weight instead of forcing bold text.
    font.setHintingPreference(QFont.PreferVerticalHinting)
    font.setStyleStrategy(QFont.PreferAntialias)
    return font
