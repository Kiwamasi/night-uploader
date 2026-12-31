"""Double-click to open the Night Uploader upload test."""
import runpy
import sys
import traceback
from pathlib import Path

APP = Path(__file__).resolve().parent / "app"
sys.path.insert(0, str(APP))
try:
    runpy.run_path(str(APP / "upload_test.py"), run_name="__main__")
except Exception:  # no console window, so show the error instead of failing silently
    import ctypes
    ctypes.windll.user32.MessageBoxW(None, traceback.format_exc()[-1500:], "Night Uploader upload test", 0x10)
