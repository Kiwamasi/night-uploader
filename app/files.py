"""When a recording was made, and moving it to the Done folder once it's uploaded. Never replaces a file."""
import datetime as dt
import os
import re
import shutil
import time
from pathlib import Path

BLOCK = 8 * 1024 * 1024
OLDEST = 946684800  # 1 Jan 2000: a creation date before this isn't a real one
NAME_TIMES = (      # "CoD 19-07-26 19-51" (day first, Video Cutter's names), then OBS's "2026-07-19 19-51-03"
    re.compile(r"(?<!\d)(?P<d>\d\d)-(?P<m>\d\d)-(?P<y>\d\d) (?P<H>\d\d)-(?P<M>\d\d)(?P<S>)(?!\d)"),
    re.compile(r"(?<!\d)20(?P<y>\d\d)-(?P<m>\d\d)-(?P<d>\d\d)[ _](?P<H>\d\d)-(?P<M>\d\d)(?:-(?P<S>\d\d))?(?!\d)"),
)


def name_time(name):
    """The date and time in a file name, by this PC's clock, as a timestamp; None if there isn't one."""
    for pattern in NAME_TIMES:
        found = pattern.search(name)
        if found:
            try:
                return dt.datetime(2000 + int(found["y"]), *(int(found[k] or 0) for k in "mdHMS")).timestamp()
            except (ValueError, OSError):
                pass
    return None


def made_on(path, info):
    """When a video was made: its creation date, or if it has no real one, the date in its name."""
    created = getattr(info, "st_birthtime", info.st_ctime)
    if OLDEST < created < time.time() + 86400:
        return created
    return name_time(Path(path).stem) or info.st_mtime


def upload_order(made, path):
    """Sort key, oldest first. Files created in the same second go by the date in their names."""
    return int(made), name_time(path.stem) or made, path.name.lower()


def inside(path, folder):
    return Path(path).resolve().is_relative_to(Path(folder).resolve())


def _free_name(path):
    n, free = 2, path
    while free.exists():
        free, n = path.with_name(f"{path.stem} ({n}){path.suffix}"), n + 1
    return free


def move_to_done(path, queue, done, size, cancelled=lambda: False):
    """Move path from the queue folder to the same place in the done folder -> its new path.

    On another drive it is copied, checked and only then removed from the queue. Raises OSError, leaving the
    original where it is, if anything isn't right.
    """
    path = Path(path).resolve()
    if path.stat().st_size != size:
        raise OSError("the file changed since it was uploaded")
    folder = Path(done) / path.parent.relative_to(Path(queue).resolve())
    folder.mkdir(parents=True, exist_ok=True)
    same_drive = path.stat().st_dev == folder.stat().st_dev
    for attempt in range(5):  # something may have the file open for a moment, e.g. to make its picture
        target = _free_name(folder / path.name)
        try:
            if same_drive:
                os.rename(path, target)  # on Windows this fails rather than replace a file
            else:
                _copy_over(path, target, size, cancelled)
            return target
        except PermissionError:
            if attempt == 4:
                raise OSError("another program is using it") from None
            time.sleep(1)


def _copy_over(path, target, size, cancelled):
    part = target.with_name(target.name + ".part")
    with path.open("rb") as source, part.open("xb") as copy:
        try:
            while data := source.read(BLOCK):
                if cancelled():
                    raise OSError("the move was cancelled")
                copy.write(data)
            copy.flush()
            os.fsync(copy.fileno())
        except OSError:
            copy.close()
            part.unlink()
            raise
    if part.stat().st_size != size:
        part.unlink()
        raise OSError("the copy didn't match the original")
    shutil.copystat(path, part)
    os.rename(part, target)
    path.unlink()
