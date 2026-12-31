"""Moving an uploaded recording to the Done folder. Never replaces a file."""
import os
import shutil
import time
from pathlib import Path

BLOCK = 8 * 1024 * 1024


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
