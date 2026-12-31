"""The app's log: one line per event in night_uploader.log (private; .gitignore covers it).

Never pass it a key, a token, a web address with a code in it, or the text of an unexpected error.
"""
import datetime as dt
import threading
import traceback
from pathlib import Path

FILE = Path(__file__).resolve().parent.parent / "night_uploader.log"
MOST = 1_000_000  # bytes; past this the older half is dropped
OK, INFO, PROBLEM = "OK", "INFO", "PROBLEM"
_lock = threading.Lock()


def add(text, level=INFO):
    line = f"{dt.datetime.now():%Y-%m-%d %H:%M:%S}\t{level}\t{' '.join(str(text).split())}\n"
    try:
        with _lock:
            if FILE.exists() and FILE.stat().st_size > MOST:
                kept = FILE.read_bytes()[-MOST // 2:].partition(b"\n")[2]
                tmp = FILE.with_suffix(".tmp")
                tmp.write_bytes(kept)
                tmp.replace(FILE)
            with FILE.open("a", encoding="utf-8", newline="\n") as f:
                f.write(line)
    except OSError:
        pass  # logging must never stop an upload


def problem(text):
    add(text, PROBLEM)


def crash(kind, _error, trace):
    """For sys.excepthook: what and where, but not the message, which could hold something private."""
    last = traceback.extract_tb(trace)[-1:] or [None]
    where = f" at {Path(last[0].filename).name}:{last[0].lineno}" if last[0] else ""
    problem(f"Unexpected error: {kind.__name__}{where}")


def read(most=1000):
    """The latest entries, newest first: [(time, level, text)]"""
    try:
        lines = FILE.read_text(encoding="utf-8", errors="replace").splitlines()[-most:]
    except OSError:
        return []
    return [tuple(p) for p in (x.split("\t", 2) for x in reversed(lines)) if len(p) == 3]
