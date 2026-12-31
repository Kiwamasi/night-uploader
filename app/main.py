"""Night Uploader's window.

Working: the queue view, uploading one video, the summary, the account, and the PC check. The nightly run isn't
built: its choices are saved for when it is, and the pages say so.
"""
import concurrent.futures
import datetime as dt
import html
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

from PySide6.QtCore import QSettings, QSize, Qt, QTime, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import (
    QApplication, QButtonGroup, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QMainWindow, QMessageBox,
    QPlainTextEdit, QProgressBar, QStackedWidget, QTextEdit, QTimeEdit, QVBoxLayout, QWidget,
)

import files
import log
import theme
import wake_test
import win
import youtube
from upload_test import Worker, fmt_left, fmt_size
from widgets import (
    Card, CardGrid, Dropdown, DropArea, ListRow, Switch, Thumb, button, label, line, panel, row, scroll_page, setting,
)

APP_NAME = "Night Uploader"
HISTORY = youtube.ROOT / "history.json"  # private; .gitignore covers it
VIDEO_EXTS = (".mp4", ".mkv", ".mov", ".m4v", ".ts", ".flv", ".avi", ".webm")
NIGHT_SOON = "Not running yet"
NEXT_SHOWN = 5  # videos listed under Up next
ASLEEP = "The PC must be asleep to be woken. It can't be woken if it's shut down."


def fmt_length(seconds):
    m, s = divmod(int(seconds), 60)
    return f"{m // 60}:{m % 60:02}:{s:02}" if m >= 60 else f"{m}:{s:02}"


def load_history():
    try:
        return json.loads(HISTORY.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


def save_history(entry):
    """Add entry, or replace the one for the same video."""
    entries = load_history()
    if any(e["id"] == entry["id"] for e in entries):
        entries = [entry if e["id"] == entry["id"] else e for e in entries]
    else:
        entries.insert(0, entry)
    tmp = HISTORY.with_suffix(".tmp")
    tmp.write_text(json.dumps(entries, indent=1), encoding="utf-8")
    tmp.replace(HISTORY)


def look_at(path):
    """-> (length in seconds or 0, JPEG bytes or b"") for a video. Only reads it; needs ffmpeg on PATH."""
    length, picture = 0.0, b""
    try:
        r = subprocess.run([shutil.which("ffprobe") or "ffprobe", "-v", "error", "-show_entries", "format=duration",
                            "-of", "csv=p=0", str(path)], capture_output=True, text=True, timeout=30,
                           creationflags=win.NO_WINDOW)
        length = float(r.stdout.strip() or 0)
        picture = subprocess.run(
            [shutil.which("ffmpeg") or "ffmpeg", "-v", "error", "-ss", f"{length * .1:.2f}", "-i", str(path),
             "-frames:v", "1", "-an", "-vf", "scale=640:-2", "-f", "image2pipe", "-c:v", "mjpeg", "pipe:1"],
            capture_output=True, timeout=30, creationflags=win.NO_WINDOW).stdout
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass
    return length, picture


def round_picture(data, size):
    source = QPixmap()
    if not source.loadFromData(data):
        return None
    out = QPixmap(size * 2, size * 2)
    out.fill(Qt.transparent)
    p = QPainter(out)
    p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
    circle = QPainterPath()
    circle.addEllipse(0, 0, size * 2, size * 2)
    p.setClipPath(circle)
    p.drawPixmap(out.rect(), source)
    p.end()
    out.setDevicePixelRatio(2)
    return out


class Window(QMainWindow):
    looked = Signal(str, float, bytes)  # path, length, picture

    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.resize(1280, 820)
        self.setMinimumSize(900, 600)
        self.settings = QSettings("NightUploader", "NightUploader")
        self.worker = self.path = self.first = None
        self.channel, self.link = None, ""
        self.uploading = ""     # path of the video being uploaded
        self.setups = []        # the "choose your folders" boxes
        self.queue_files, self.next_rows, self.last_queue = [], {}, []
        self.seen = {}  # path -> (length, QPixmap), so nothing is looked at twice
        self.pool = concurrent.futures.ThreadPoolExecutor(max_workers=3)
        self.looked.connect(self.on_looked)

        self.pages, self.nav = QStackedWidget(), QButtonGroup(self)
        root = QWidget()
        root.setObjectName("root")
        self.setCentralWidget(root)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(self.top_bar())
        body = QHBoxLayout()
        body.setSpacing(0)
        body.addWidget(self.side_bar())
        body.addWidget(self.pages, 1)
        outer.addLayout(body, 1)
        self.page = {}
        for key, build in (("queue", self.queue_page), ("upload", self.upload_page), ("summary", self.summary_page),
                           ("schedule", self.schedule_page), ("check", self.check_page),
                           ("log", self.log_page),
                           ("settings", self.settings_page)):
            self.page[key] = build()
            self.pages.addWidget(self.page[key])
        self.go("queue")
        root.setFocusPolicy(Qt.ClickFocus)
        root.setFocus()
        self.refresh()
        log.add("Night Uploader opened.")
        self.load_queue()
        self.show_history()
        self.log_timer = QTimer(self, interval=1500)  # the PC check writes to the log from another process too
        self.log_timer.timeout.connect(self.show_log)
        self.log_timer.start()
        if youtube.signed_in():
            self.check_account()

    # ------------------------------------------------------------ frame
    def top_bar(self):
        bar = QWidget()
        bar.setFixedHeight(56)
        self.search = QLineEdit(placeholderText="Search your videos")
        self.search.setObjectName("search")
        self.search.setMaximumWidth(520)
        self.search.setClearButtonEnabled(True)
        self.search.addAction(theme.icon("search", theme.DIM), QLineEdit.TrailingPosition)
        self.search.textChanged.connect(self.on_search)
        picture = QLabel()
        picture.setPixmap(theme.logo(28))
        self.avatar = button("", lambda: self.go("settings"), "round", tip="Account")
        self.avatar.setIconSize(QSize(32, 32))
        r = QHBoxLayout(bar)
        r.setContentsMargins(16, 0, 16, 0)
        r.setSpacing(12)
        r.addWidget(button("", self.toggle_side, "round", "menu", "Menu"))
        r.addWidget(picture)
        r.addWidget(label(APP_NAME, "h2"))
        r.addStretch(1)
        r.addWidget(self.search, 4)
        r.addStretch(1)
        self.top_upload = button("Upload", lambda: self.go("upload"), icon="add")
        r.addWidget(self.top_upload)
        r.addWidget(self.avatar)
        return bar

    def side_bar(self):
        self.side = QWidget()
        box = QVBoxLayout(self.side)
        box.setContentsMargins(12, 8, 12, 12)
        box.setSpacing(2)
        self.nav_buttons = {}
        for i, (key, text, icon) in enumerate((
                ("queue", "Queue", "home"), ("summary", "Summary", "summary"), ("schedule", "Schedule", "moon"),
                ("check", "PC check", "power"), ("log", "Log", "log"), ("settings", "Settings", "settings"))):
            if i in (2, 5):
                box.addSpacing(8)
                box.addWidget(line())
                box.addSpacing(8)
            b = button("   " + text, lambda k=key: self.go(k), "nav", icon, text)
            b.setCheckable(True)
            b.setProperty("text_", "   " + text)
            self.nav.addButton(b, i)
            self.nav_buttons[key] = b
            box.addWidget(b)
        box.addStretch()
        self.side.setFixedWidth(220)
        return self.side

    def toggle_side(self):
        small = self.side.width() > 100
        self.side.setFixedWidth(68 if small else 220)
        for b in self.nav_buttons.values():
            b.setText("" if small else b.property("text_"))

    def go(self, key):
        if key == "upload" and not self.folders_ready():
            key = "queue"  # which says what's missing
        self.nav_buttons["queue" if key == "upload" else key].setChecked(True)  # uploading starts from the queue
        self.pages.setCurrentWidget(self.page[key])
        self.show_log()

    def on_search(self, text):
        self.queue_grid.filter(text)
        self.history_grid.filter(text)
        self.show_log(True)
        if text and self.pages.currentWidget() not in (
                self.page["queue"], self.page["summary"], self.page["log"]):
            self.go("queue")

    # ------------------------------------------------------------ what must be right before uploading
    def right_channel(self):
        """Signed in to the channel the user confirmed."""
        return bool(self.channel and self.channel["id"] and self.channel["id"] == self.settings.value("channel_id", ""))

    def confirm_channel(self):
        old = self.settings.value("channel_name", "")
        if old and QMessageBox.question(self, APP_NAME, f"Upload to {self.channel['name']} from now on, instead of "
                                        f"{old}?") != QMessageBox.Yes:
            return
        self.settings.setValue("channel_id", self.channel["id"])
        self.settings.setValue("channel_name", self.channel["name"])
        log.add(f"Channel confirmed for uploads: {self.channel['name']} {self.channel['handle']}", log.OK)
        self.status.setText("")
        self.refresh()

    def folder(self, key):
        """The "queue" or "done" folder, or None if it isn't chosen or can't be found."""
        path = self.settings.value(key, "")
        return Path(path) if path and Path(path).is_dir() else None

    def folders_ready(self):
        return bool(self.folder("queue") and self.folder("done"))

    def choose_folder(self, key):
        name, other = ("Queue", "done") if key == "queue" else ("Done", "queue")
        d = QFileDialog.getExistingDirectory(self, f"{name} folder", self.settings.value(key, ""))
        if not d:
            return
        if self.folder(other) and Path(d).resolve() == self.folder(other).resolve():
            QMessageBox.information(self, APP_NAME, "Queue and Done have to be two different folders.")
            return
        self.settings.setValue(key, d)
        log.add(f"{name} folder set to {d}")
        self.load_queue()
        self.refresh()

    def setup_box(self):
        """What to show until both folders are chosen."""
        rows = {}
        box = panel(label("Choose your folders first", "h2"),
                    label("Uploading and the schedule stay off until both are set.", "dim", wrap=True))
        for key, name, hint in (("queue", "Queue folder", "Recordings waiting to be uploaded."),
                                ("done", "Done folder", "Where recordings go once they're uploaded.")):
            b = button("Choose", lambda k=key: self.choose_folder(k), icon="folder")
            rows[key] = b
            box.layout().addWidget(setting(name, hint, b))
        self.setups.append((box, rows))
        return box

    # ------------------------------------------------------------ queue
    def queue_page(self):
        area, box = scroll_page()
        self.queue_info = label("", "dim")
        box.addLayout(row(label("Queue", "h1"), self.queue_info, None,
                          button("Refresh", self.load_queue, icon="refresh"),
                          button("Choose folder", lambda: self.choose_folder("queue"), icon="folder")))
        self.tonight = label("", wrap=True)
        box.addWidget(self.setup_box())
        box.addWidget(panel(row(label("Tonight", "h2"), label(NIGHT_SOON, "soon"), None,
                                button("Schedule", lambda: self.go("schedule"), "link")), self.tonight, label(ASLEEP, "dim", wrap=True),
                            spacing=4))
        self.queue_empty = label("", "dim", wrap=True)
        self.queue_grid = CardGrid()
        box.addWidget(self.queue_empty)
        box.addWidget(self.queue_grid)
        box.addStretch()
        return area

    def load_queue(self):
        """List the queue folder and one level of folders inside it, whose names are shown as the game."""
        folder, done = self.settings.value("queue", ""), self.folder("done")
        uploaded = {(e.get("path"), e.get("size")) for e in load_history()}
        files = []
        try:
            for p in (Path(folder).iterdir() if folder else ()):
                if done and p.resolve() == done.resolve():
                    continue  # a Done folder kept inside the queue folder isn't a game
                for f in (p.iterdir() if p.is_dir() else (p,)):
                    if f.suffix.lower() in VIDEO_EXTS and f.is_file():
                        info = f.stat()
                        files.append((getattr(info, "st_birthtime", info.st_ctime), info.st_size, f))
        except OSError as e:
            self.queue_empty.setText(f"Couldn't read the queue folder: {e.strerror or 'unknown problem'}.")
            log.problem(self.queue_empty.text())
        else:
            self.queue_empty.setText("Choose the folder your recordings wait in." if not folder else
                                     "Nothing is waiting in the queue folder.")
        files.sort(key=lambda f: (f[0], f[2].name.lower()))
        cards, self.queue_cards, self.queue_files = [], {}, []
        for made, size, f in files:
            game = f"{f.parent.name}  ·  " if f.parent != Path(folder) else ""
            details = f"{game}{fmt_size(size)}  ·  {dt.datetime.fromtimestamp(made):%d %b %Y}"
            sent = (str(f), size) in uploaded
            if not sent:
                self.queue_files.append((f, details))
            card = Card(f.stem, details + ("\nAlready uploaded" if sent else ""),
                        f"{f.name}\nClick to upload it now")
            card.clicked.connect(lambda f=f: self.set_clip(f))
            self.queue_cards[str(f)] = card
            cards.append(card)
        self.queue_grid.set_cards(cards)
        for f in self.queue_cards:
            self.look(f)
        self.queue_empty.setVisible(not files)
        n = len(files)
        self.queue_info.setText(f"{n} video{'s' if n != 1 else ''}  ·  {fmt_size(sum(f[1] for f in files))}" if n else "")
        if [f for f, _ in self.queue_files] != self.last_queue:
            self.last_queue = [f for f, _ in self.queue_files]
            log.add(f"Queue: {len(self.last_queue)} waiting to be uploaded.")
        self.show_next()

    def look(self, path):
        """Get a video's length and picture in the background."""
        if path in self.seen:
            self.show_look(path)
            return

        def job():
            result = look_at(path)
            try:
                self.looked.emit(path, *result)
            except RuntimeError:  # the window has gone
                pass
        self.pool.submit(job)

    def on_looked(self, path, length, data):
        picture = QPixmap()
        picture.loadFromData(data)
        self.seen[path] = (length, picture)
        self.show_look(path)

    def show_look(self, path):
        length, picture = self.seen[path]
        thumbs = [c.thumb for c in (self.queue_cards.get(path),) if c]
        thumbs += [c.thumb for c in self.history_cards if c.path == path]
        if path in self.next_rows:
            thumbs.append(self.next_rows[path].thumb)
        if self.path and str(self.path) == path:
            thumbs += [self.preview, self.now_thumb]
        for t in thumbs:
            t.set(picture, fmt_length(length) if length else "")

    # ------------------------------------------------------------ upload
    def upload_page(self):
        area, box = scroll_page()
        box.addWidget(label("Upload", "h1"))
        self.drop = DropArea(self.choose_clip)
        self.drop.dropped.connect(self.set_clip)
        box.addWidget(self.drop, 1)

        self.title = QLineEdit(maxLength=100)
        self.title.textChanged.connect(self.refresh)
        self.title_count = label("", "dim")
        self.description = QPlainTextEdit()
        self.description.setFixedHeight(130)
        left = panel(label("Details", "h2"), row(label("Title", "dim"), None, self.title_count), self.title,
                     label("Description", "dim"), self.description, line(),
                     setting("Visibility", "Only people with the link can see it.", label("Unlisted", "badge")))
        self.preview = Thumb()
        self.file_label = label("", wrap=True)
        self.file_info = label("", "dim")
        self.link_label = label("", wrap=True)
        self.link_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.copy_btn = button("Copy", self.copy_link, "link", "copy")
        self.open_btn = button("Open", lambda: QDesktopServices.openUrl(QUrl(self.link)), "link", "open")
        self.link_box = QWidget()
        links = QVBoxLayout(self.link_box)
        links.setContentsMargins(0, 0, 0, 0)
        links.addWidget(label("Video link", "dim"))
        links.addWidget(self.link_label)
        links.addLayout(row(self.copy_btn, self.open_btn, None))
        self.change_btn = button("Choose another", self.choose_clip, icon="folder")
        right = panel(self.preview, label("Filename", "dim"), self.file_label, self.file_info, self.link_box,
                      self.change_btn)
        right.setFixedWidth(340)
        columns = QHBoxLayout()
        columns.setSpacing(16)
        columns.addWidget(left, 1, Qt.AlignTop)
        columns.addWidget(right, 0, Qt.AlignTop)

        self.bar = QProgressBar(maximum=1000)
        self.bar.setTextVisible(False)
        self.status = label("", wrap=True)
        self.upload_btn = button("Upload", self.upload_clicked, "primary")
        self.details = QWidget()
        inside = QVBoxLayout(self.details)
        inside.setContentsMargins(0, 0, 0, 0)
        inside.setSpacing(16)
        inside.addLayout(columns)
        inside.addWidget(panel(self.bar, row(self.status, self.upload_btn, stretch=0)))
        box.addWidget(self.details)
        box.addStretch()
        self.details.hide()
        return area

    def choose_clip(self):
        path, _ = QFileDialog.getOpenFileName(self, "Choose a video", self.settings.value("clip_dir", ""),
                                              f"Videos ({' '.join('*' + e for e in VIDEO_EXTS)})")
        if path:
            self.settings.setValue("clip_dir", str(Path(path).parent))
            self.set_clip(path)

    def set_clip(self, path):
        path = Path(path)
        self.go("upload")
        if not self.folders_ready():
            return
        if self.worker:
            self.status.setText("Wait for this to finish first.")
            return
        if path.suffix.lower() not in VIDEO_EXTS or not path.is_file():
            self.drop.text.setText("That isn't a video file. Try another.")
            return
        self.path, self.link = path, ""
        self.drop.text.setText("Drag and drop a video to upload")
        self.drop.hide()
        self.details.show()
        self.file_label.setText(path.name)
        self.file_info.setText(fmt_size(path.stat().st_size))
        self.title.setText(youtube.clean_title(path.stem))
        self.description.clear()
        self.preview.set(QPixmap(), "")
        self.bar.setValue(0)
        self.status.setText("" if self.right_channel() else "Confirm your channel first." if self.channel else
                            "Sign in first.")
        self.look(str(path))
        self.refresh()

    def upload_clicked(self):
        if self.worker:
            self.worker.stopped = True
            self.say_upload("Cancelling…")
            return
        if not self.right_channel():
            self.go("settings")
            return
        if not self.folders_ready():
            self.refresh()
            return
        path, title = self.path, youtube.clean_title(self.title.text())
        description = self.description.toPlainText().replace("<", "").replace(">", "")[:5000]

        channel = self.settings.value("channel_id", "")
        size, queue, done = path.stat().st_size, self.folder("queue"), self.folder("done")

        def waiting(seconds, worker):
            log.problem(f"Upload interrupted. Trying again in {seconds:.0f} s.")
            worker.note.emit(f"Connection problem. Trying again in {seconds:.0f} s…")

        def job(worker):
            began = time.monotonic()
            video = youtube.upload(path, title, description, worker.progress.emit, worker.cancelled,
                                   lambda s: waiting(s, worker), channel)
            entry = {"id": video, "title": title, "path": str(path), "size": size, "privacy": "",
                     "when": dt.datetime.now().isoformat(timespec="seconds"), "channel": self.channel["name"]}
            log.add(f"Uploaded \"{title}\" in {fmt_left(time.monotonic() - began)}: https://youtu.be/{video}", log.OK)
            self.remember(entry)  # straight away, so it can't be uploaded twice if something below goes wrong
            worker.note.emit("Uploaded. Checking it with YouTube…")
            try:
                for _ in range(5):  # a new video can take a moment to show up
                    status = youtube.video_status(video)
                    if status:
                        entry["privacy"] = status.get("privacyStatus", "")
                        break
                    time.sleep(2)
            except youtube.YouTubeError as e:
                log.problem(f"Couldn't check the video's visibility: {e}")
            self.remember(entry)
            moved = ""
            if entry["privacy"] != "unlisted":
                log.problem(f"Visibility is {entry['privacy'] or 'not confirmed'}, expected unlisted. "
                            "The file stays where it is.")
            else:
                log.add("YouTube confirms it's unlisted.", log.OK)
                if files.inside(path, queue):  # videos picked from elsewhere are left alone
                    worker.note.emit("Moving the file to Done…")
                    try:
                        entry["path"] = str(files.move_to_done(path, queue, done, size, worker.cancelled))
                        moved = "Moved to Done."
                        log.add(f"Moved {path.name} to {entry['path']}", log.OK)
                        self.remember(entry)
                    except OSError as e:
                        moved = f"It couldn't be moved to Done: {e.strerror or e}."
                        log.problem(f"Couldn't move {path.name} to Done: {e.strerror or e}")
            return entry, moved

        self.link, self.first = "", None
        self.bar.setValue(0)
        self.say_upload("Starting…")
        log.add(f"Uploading {path.name} ({fmt_size(size)}) as \"{title}\"")
        self.uploading = str(path)
        self.now_title.setText(title)
        self.now_bar.setValue(0)
        self.show_next()
        self.look(str(path))
        win.keep_awake(True)
        self.start(job, self.on_uploaded, self.say_upload)

    @staticmethod
    def remember(entry):
        try:
            save_history(entry)
        except OSError:
            log.problem("Couldn't save the upload to History.")

    def say_upload(self, text):
        self.status.setText(text)
        self.now_status.setText(text)

    def on_progress(self, sent, size):
        now = time.monotonic()
        if not self.first:
            self.first = (now, sent)
            if sent:
                log.add(f"Carrying on an earlier upload from {fmt_size(sent)}.")
        for bar in (self.bar, self.now_bar):
            bar.setValue(int(sent / size * 1000))
        text, took = f"Uploading {sent * 100 // size}%  ·  {fmt_size(sent)} of {fmt_size(size)}", now - self.first[0]
        if took > 3 and sent > self.first[1]:
            speed = (sent - self.first[1]) / took
            text += f"  ·  {speed * 8 / 1e6:.1f} Mbps  ·  {fmt_left((size - sent) / speed)} left"
        self.say_upload(text)

    def on_uploaded(self, result):
        entry, moved = result
        self.link = f"https://youtu.be/{entry['id']}"
        self.link_label.setText(self.link)
        privacy = entry["privacy"]
        self.status.setText(
            f"Done. YouTube confirms it's unlisted. {moved} It may need a few minutes to process before it plays."
            if privacy == "unlisted" else
            f"Uploaded, but YouTube made it {privacy.upper()} instead of unlisted. Change it in YouTube Studio."
            if privacy else "Uploaded, but YouTube couldn't confirm its visibility. Check it in YouTube Studio.")
        if str(self.path) in self.seen:  # keep the picture for the file's new place
            self.seen[entry["path"]] = self.seen[str(self.path)]
        self.show_history()
        self.load_queue()

    def copy_link(self):
        QApplication.clipboard().setText(self.link)
        self.copy_btn.setText("Copied")

    # ------------------------------------------------------------ summary
    def summary_page(self):
        area, box = scroll_page()
        box.addWidget(label("Summary", "h1"))
        self.now_idle = label("Nothing is uploading.", "dim")
        self.now_thumb = Thumb()
        self.now_thumb.setFixedSize(240, 135)
        self.now_title, self.now_status = label("", "h2", wrap=True), label("", "dim", wrap=True)
        self.now_title.setTextFormat(Qt.PlainText)
        self.now_bar = QProgressBar(maximum=1000)
        self.now_bar.setTextVisible(False)
        text = QVBoxLayout()
        text.setSpacing(12)
        text.addStretch()
        for w in (self.now_title, self.now_bar, self.now_status):
            text.addWidget(w)
        text.addStretch()
        self.now_box = QWidget()
        now = QHBoxLayout(self.now_box)
        now.setContentsMargins(0, 0, 0, 0)
        now.setSpacing(20)
        now.addWidget(self.now_thumb)
        now.addLayout(text, 1)
        now.addWidget(button("Cancel", self.upload_clicked))
        box.addWidget(panel(label("Uploading now", "h2"), self.now_idle, self.now_box))

        self.next_info = label("", "dim", wrap=True)
        self.next_list = QVBoxLayout()
        self.next_list.setSpacing(12)
        box.addWidget(panel(row(label("Up next", "h2"), None), self.next_list, self.next_info))

        box.addWidget(label("History", "h2"))
        self.history_empty = label("Videos you upload with this app will show here.", "dim")
        self.history_grid, self.history_cards = CardGrid(), []
        box.addWidget(self.history_empty)
        box.addWidget(self.history_grid)
        box.addStretch()
        return area

    def show_next(self):
        """List the videos the queue would upload next, oldest first."""
        for w in self.next_rows.values():
            self.next_list.removeWidget(w)
            w.hide()
            w.deleteLater()
        self.next_rows = {}
        waiting = [(f, d) for f, d in self.queue_files if str(f) != self.uploading]
        for i, (f, details) in enumerate(waiting[:NEXT_SHOWN]):
            w = ListRow(i + 1, f.stem, details)
            w.clicked.connect(lambda f=f: self.set_clip(f))
            self.next_rows[str(f)] = w
            self.next_list.addWidget(w)
            if str(f) in self.seen:
                self.show_look(str(f))
        more = len(waiting) - NEXT_SHOWN
        self.next_info.setText((f"And {more} more.  " if more > 0 else "") + (
            "The next one doesn't start by itself yet. Click a video to upload it." if waiting else
            "Nothing is waiting in the queue."))

    def show_history(self):
        self.history_cards = []
        for e in load_history():
            when = dt.datetime.fromisoformat(e["when"])
            state = e.get("privacy", "").capitalize() or "Visibility not confirmed"
            card = Card(e["title"], f"{state}  ·  {fmt_size(e['size'])}\n{when:%d %b %Y, %H:%M}  ·  {e.get('channel', '')}",
                        "Click to open it on YouTube")
            card.path = e.get("path", "")
            card.clicked.connect(lambda v=e["id"]: QDesktopServices.openUrl(QUrl(f"https://youtu.be/{v}")))
            self.history_cards.append(card)
        self.history_grid.set_cards(self.history_cards)
        self.history_empty.setVisible(not self.history_cards)
        for path in {c.path for c in self.history_cards}:
            if path in self.seen or Path(path).is_file():
                self.look(path)

    # ------------------------------------------------------------ schedule
    def combo(self, key, choices, default):
        """A dropdown whose choice is remembered under key."""
        c = Dropdown()
        c.setFixedWidth(280)
        for value, text in choices:
            c.addItem(text, value)
        c.setCurrentIndex(max(0, c.findData(self.settings.value(key, default))))
        c.currentIndexChanged.connect(lambda _i: (self.settings.setValue(key, c.currentData()), self.refresh(),
                                                  log.add(f"Schedule: {key.replace(chr(95), chr(32))} set to \"{c.currentText()}\"")))
        return c

    def time(self, key, default):
        t = QTimeEdit(QTime.fromString(self.settings.value(key, default), "HH:mm"))
        t.setDisplayFormat("HH:mm")
        t.setButtonSymbols(QTimeEdit.NoButtons)
        t.setFixedWidth(90)
        t.timeChanged.connect(lambda v: (self.settings.setValue(key, v.toString("HH:mm")), self.refresh()))
        t.editingFinished.connect(lambda: log.add(f"Schedule: {key.replace(chr(95), chr(32))} is {t.text()}"))
        return t

    def schedule_page(self):
        area, box = scroll_page()
        box.addLayout(row(label("Schedule", "h1"), label(NIGHT_SOON, "soon"), None))
        box.addWidget(label("The nightly run isn't built yet, so nothing here wakes your PC or uploads anything. "
                            "Your choices are saved and will be used when it is.", "dim", wrap=True))
        box.addWidget(self.setup_box())
        self.night = Switch(self.settings.value("night_on", False, type=bool))
        self.night.toggled.connect(lambda on: (self.settings.setValue("night_on", on), self.refresh(),
                                           log.add(f"Schedule: overnight uploading switched {'on' if on else 'off'}")))
        self.wake_time = self.time("wake_time", "02:00")
        self.finish = self.combo("finish", (("queue", "When the queue is empty"), ("time", "At a set time")), "queue")
        self.finish_time = self.time("finish_time", "06:00")
        when = panel(
            label("When", "h2"),
            setting("Upload overnight", "Wake the PC from sleep, upload the queue, then sleep again.", self.night),
            setting("Wake at", ASLEEP + " If it's already on, that night is skipped.", self.wake_time),
            setting("Finish", "", self.finish), setting("Finish by", "Only used with a set time.", self.finish_time))
        what = panel(
            label("What happens", "h2"),
            setting("Shrink to 720p", "Video Cutter can already export 720p, so those files don't need it.",
                    self.combo("shrink", (("needed", "Only videos above 720p"), ("never", "Never")), "needed")),
            setting("Originals after upload", "", self.combo(
                "originals", (("keep", "Move to the Done folder"), ("recycle", "Send to the Recycle Bin")), "keep")),
            setting("If you use the PC during a run", "", self.combo(
                "in_use", (("stay", "Keep uploading, don't sleep after"), ("sleep", "Sleep when done anyway")), "stay")),
            setting("Copyright claims", "", self.combo(
                "claims", (("flag", "Leave the video up and flag it"), ("ignore", "Do nothing")), "flag")))
        self.plan = (when, what)
        for w in self.plan:
            box.addWidget(w)
        box.addStretch()
        return area

    # ------------------------------------------------------------ PC check
    def check_page(self):
        area, box = scroll_page()
        box.addWidget(label("PC check", "h1"))
        box.addWidget(label("Checks that this PC can put itself to sleep and wake itself up again.", "dim", wrap=True))
        self.check = wake_test.SetupWindow()
        self.check.start_btn.setObjectName("primary")
        self.check.layout().setContentsMargins(0, 0, 0, 0)
        self.check.layout().setSpacing(12)
        self.check.view.setMinimumHeight(260)
        self.check.seconds.setButtonSymbols(QTimeEdit.NoButtons)
        box.addWidget(panel(self.check))
        box.addStretch()
        return area

    # ------------------------------------------------------------ log
    def log_page(self):
        page = QWidget()
        page.setObjectName("page")
        box = QVBoxLayout(page)
        box.setContentsMargins(24, 20, 24, 24)
        box.setSpacing(16)
        self.log_problems = button("Problems only", lambda: self.show_log(True), "chip")
        self.log_problems.setCheckable(True)
        self.log_view = QTextEdit(readOnly=True)
        self.log_view.setObjectName("log")
        self.log_seen = None
        box.addLayout(row(label("Log", "h1"), label("Newest first. Kept on this PC only.", "dim"), None,
                          self.log_problems, button("Open file", self.open_log, icon="open")))
        box.addWidget(self.log_view, 1)
        return page

    def open_log(self):
        if log.FILE.exists():
            subprocess.Popen(["notepad.exe", str(log.FILE)])

    def show_log(self, again=False):
        """Refill the Log page if it's showing and there is something new."""
        if self.pages.currentWidget() is not self.page.get("log"):
            return
        try:
            info = log.FILE.stat()
            now = (info.st_mtime_ns, info.st_size)
        except OSError:
            now = None
        if now == self.log_seen and not again:
            return
        self.log_seen = now
        colours, words, day, out = {log.OK: theme.GREEN, log.PROBLEM: theme.RED}, self.search.text().lower(), "", []
        for when, level, text in log.read():
            if words not in text.lower() or (self.log_problems.isChecked() and level != log.PROBLEM):
                continue
            if when[:10] != day:
                day = when[:10]
                out.append(f"<p style='margin:14px 0 6px 0'><b>{html.escape(day)}</b></p>")
            out.append(f"<p style='margin:3px 0'><span style='color:{theme.DIM}'>{html.escape(when[11:])}</span>&nbsp;&nbsp;"
                       f"<span style='color:{colours.get(level, theme.TEXT)}'>{html.escape(text)}</span></p>")
        place = self.log_view.verticalScrollBar().value()
        self.log_view.setHtml("".join(out) or f"<p style='color:{theme.DIM}'>Nothing to show.</p>")
        self.log_view.verticalScrollBar().setValue(place)

    # ------------------------------------------------------------ settings, account
    def settings_page(self):
        area, box = scroll_page()
        box.addWidget(label("Settings", "h1"))
        self.big_avatar = QLabel()
        self.big_avatar.setFixedSize(64, 64)
        self.account, self.account_info = label("", "h2"), label("", "dim", wrap=True)
        names = QVBoxLayout()
        names.setSpacing(2)
        names.addStretch()
        names.addWidget(self.account)
        names.addWidget(self.account_info)
        names.addStretch()
        self.sign_btn = button("Sign in", self.sign_in)
        top = QHBoxLayout()
        top.setSpacing(16)
        top.addWidget(self.big_avatar)
        top.addLayout(names, 1)
        top.addWidget(self.sign_btn)
        self.channel_note = label("", wrap=True)
        self.confirm_btn = button("Use this channel", self.confirm_channel, "primary", "check")
        box.addWidget(panel(label("YouTube channel", "h2"), top, row(self.channel_note, self.confirm_btn, stretch=0)))
        self.folder_labels = {"queue": label("", "dim", wrap=True), "done": label("", "dim", wrap=True)}
        box.addWidget(panel(
            label("Folders", "h2"),
            setting("Queue folder", "Recordings waiting to be uploaded. A folder inside it counts as a game.",
                    button("Change", lambda: self.choose_folder("queue"), icon="folder")), self.folder_labels["queue"],
            line(),
            setting("Done folder", "Where recordings go once they're uploaded.",
                    button("Change", lambda: self.choose_folder("done"), icon="folder")), self.folder_labels["done"]))
        box.addWidget(panel(label("About", "h2"), label(
            "Night Uploader is a personal project in development. It isn't affiliated with or endorsed by YouTube or "
            "Google.", "dim", wrap=True), row(
            button("Privacy policy", lambda: QDesktopServices.openUrl(
                QUrl("https://kiwamasi.github.io/night-uploader/privacy.html")), "link", "open"),
            button("Google permissions", lambda: QDesktopServices.openUrl(
                QUrl("https://myaccount.google.com/permissions")), "link", "open"), None)))
        box.addStretch()
        return area

    def sign_in(self):
        if self.worker:
            self.worker.stopped = True
            return

        def job(worker):
            youtube.sign_in(worker.open_url.emit, worker.cancelled)
            return self.get_channel()
        self.account_info.setText("Finish signing in in your browser. If your channel is a Brand Account, pick it "
                                  "there. Google will warn that the app isn't verified: that's expected.")
        self.start(job, self.on_account, self.account_info.setText)
        self.sign_btn.setEnabled(True)
        self.sign_btn.setText("Cancel")

    @staticmethod
    def get_channel():
        channel = youtube.channel()
        return channel, youtube.picture(channel["avatar"])

    def check_account(self):
        self.account_info.setText("Checking the sign-in…")
        self.start(lambda _worker: self.get_channel(), self.on_account, self.account_info.setText)

    def on_account(self, result):
        self.channel, data = result
        log.add(f"Signed in to YouTube as {self.channel['name']} {self.channel['handle']}", log.OK)
        if self.settings.value("channel_id", "") and not self.right_channel():
            log.problem(f"That isn't the confirmed channel ({self.settings.value('channel_name', '')}). Uploads are off.")
        self.account_info.setText("  ·  ".join(filter(None, (
            self.channel["handle"], "" if self.channel["long_uploads"] else
            "can't upload over 15 minutes yet: verify it at youtube.com/verify"))) or "Signed in")
        if self.path and not self.link:
            self.status.setText("" if self.right_channel() else "Confirm your channel first.")
        for w, size in ((self.big_avatar, 64), (self.avatar, 32)):
            picture = round_picture(data, size)
            if picture:
                w.setPixmap(picture) if w is self.big_avatar else w.setIcon(picture)

    # ------------------------------------------------------------ shared
    def start(self, job, finished, says):
        """Run job in the background; problems and notes are passed to says."""
        def done(result, error):
            self.worker.wait()
            self.worker.deleteLater()
            uploading = self.uploading
            self.worker, self.uploading = None, ""
            win.keep_awake(False)
            if error:
                says("Cancelled." if error == "cancelled" else error)
                what = "Upload" if uploading else "Sign-in"
                log.add(f"{what} cancelled.") if error == "cancelled" else log.problem(f"{what} problem: {error}")
            else:
                finished(result)
            self.show_next()
            self.refresh()

        self.worker = Worker(job, self)
        self.worker.progress.connect(self.on_progress)
        self.worker.note.connect(says)
        self.worker.open_url.connect(lambda url: QDesktopServices.openUrl(QUrl(url)))
        self.worker.done.connect(done)
        self.worker.start()
        self.refresh()

    def refresh(self):
        busy, title = self.worker is not None, youtube.clean_title(self.title.text())
        ready = self.folders_ready()
        for box, buttons in self.setups:
            box.setVisible(not ready)
            for key, b in buttons.items():
                b.setText("  Chosen" if self.folder(key) else "  Choose")
        for w in (*self.plan, self.top_upload, self.queue_grid):
            w.setEnabled(ready)
        for key, w in self.folder_labels.items():
            path = self.settings.value(key, "")
            w.setText("Not chosen" if not path else path if self.folder(key) else f"{path} (can't be found)")
        self.now_box.setVisible(bool(self.uploading))
        self.now_idle.setVisible(not self.uploading)
        for w in (self.title, self.description, self.change_btn, self.sign_btn):
            w.setEnabled(not busy)
        self.check.start_btn.setEnabled(not busy)  # sleeping would cut an upload off
        self.title_count.setText(f"{len(self.title.text())}/100")
        self.upload_btn.setText("Cancel" if busy else "Upload" if self.right_channel() else "Confirm channel" if self.channel
                                else "Sign in")
        self.upload_btn.setVisible(busy or not self.link)
        self.upload_btn.setEnabled(busy or bool(ready and self.path and title))
        self.link_box.setVisible(bool(self.link))
        self.copy_btn.setText("Copy")
        self.account.setText(self.channel["name"] if self.channel else "Not signed in")
        self.sign_btn.setText("Switch account" if self.channel else "Sign in")
        chosen = self.settings.value("channel_name", "")
        self.confirm_btn.setVisible(bool(self.channel) and not self.right_channel())
        self.confirm_btn.setEnabled(not busy)
        self.channel_note.setText(
            f"Uploads only ever go to {chosen}." if self.right_channel() else
            f"Uploads are off: this isn't {chosen}, the channel you confirmed. Switch account, or use this one instead."
            if self.channel and chosen else "Is this the right channel? Uploads stay off until you confirm it."
            if self.channel else "")
        if not self.channel:
            self.avatar.setIcon(theme.icon("person", theme.TEXT, 32))
            self.big_avatar.setPixmap(theme.icon("person", theme.DIM, 64).pixmap(64, 64))
        self.finish_time.setEnabled(self.finish.currentData() == "time")
        end = f"by {self.finish_time.text()}" if self.finish.currentData() == "time" else "once the queue is empty"
        self.tonight.setText("Choose your Queue and Done folders first." if not ready else f"Planned: wake at {self.wake_time.text()}, finish {end}." if self.night.isChecked() else
                             "Overnight uploading is off. Click a video below to upload it now.")

    def closeEvent(self, e):
        if self.worker and self.path and not self.link and self.first and QMessageBox.question(
                self, APP_NAME, "An upload is running. Stop it and close?\n\nUploading the same file with the same "
                "title later carries on from where it stopped.") != QMessageBox.Yes:
            e.ignore()
            return
        if self.worker:
            self.worker.stopped = True
            self.worker.done.disconnect()
            self.worker.wait(5000)
        self.pool.shutdown(wait=False, cancel_futures=True)
        self.check.close()  # cancels a wake test that hasn't finished
        win.keep_awake(False)
        log.add("Night Uploader closed." if not self.uploading else "Night Uploader closed during an upload.")
        e.accept()


def main():
    if sys.platform == "win32":  # our own taskbar icon instead of Python's
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("NightUploader.App")
    sys.excepthook = log.crash
    app = QApplication(sys.argv)
    theme.apply(app)
    window = Window()
    window.show()
    app.exec()


if __name__ == "__main__":
    main()
