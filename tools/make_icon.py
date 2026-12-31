"""Writes app/icon.ico from the logo drawn in app/theme.py.

Run again after changing the drawing:  python tools/make_icon.py
"""
import struct
import sys
from pathlib import Path

from PySide6.QtCore import QBuffer
from PySide6.QtGui import QGuiApplication

APP = Path(__file__).resolve().parent.parent / "app"
sys.path.insert(0, str(APP))
SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)


def png(picture):
    buffer = QBuffer()
    buffer.open(QBuffer.WriteOnly)
    picture.save(buffer, "PNG")
    return bytes(buffer.data())


if __name__ == "__main__":
    gui = QGuiApplication(sys.argv)
    import theme
    pictures = [png(theme.draw_logo(s)) for s in SIZES]
    out, offset = struct.pack("<HHH", 0, 1, len(SIZES)), 6 + 16 * len(SIZES)
    for size, data in zip(SIZES, pictures):
        out += struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(data), offset)  # 0 means 256
        offset += len(data)
    (APP / "icon.ico").write_bytes(out + b"".join(pictures))
