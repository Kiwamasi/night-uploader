"""Night Uploader upload test: sign in once, upload one short clip as unlisted, check it and show the link."""
import sys
import threading
import time
from pathlib import Path

from PySide6.QtCore import QSettings, Qt, QThread, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QProgressBar, QPushButton, QVBoxLayout, QWidget,
)

import theme
import win
import youtube

APP_NAME = "Night Uploader – Upload Test"
VIDEOS = "Videos (*.mp4 *.mkv *.mov *.m4v *.ts *.flv *.avi *.webm)"


def fmt_size(b):
    return f"{b / 1024 ** 3:.2f} GB" if b >= 1024 ** 3 else f"{b / 1024 ** 2:.1f} MB"


def fmt_left(seconds):
    m, s = divmod(int(seconds), 60)
    return f"{m // 60} h {m % 60} min" if m >= 60 else f"{m} min {s} s" if m else f"{s} s"


class Worker(QThread):
    """Runs one job off the window's thread. The job is called with this worker."""
    progress = Signal(object, object)  # bytes; too big for a plain int signal
    note = Signal(str)
    open_url = Signal(str)
    done = Signal(object, str)         # result, error ("" if fine, "cancelled" if cancelled)

    def __init__(self, job, parent):
        super().__init__(parent)
        self.job, self.stopped, self.why, self.final, self.asking = job, False, "", False, False
        self.turn = threading.Condition()

    def cancelled(self):
        return self.stopped

    def stop(self, why="cancel", force=False):
        """Stop as soon as possible. False if it's past the point where it can be, unless forced."""
        with self.turn:
            if self.final and not force:
                return False
            self.why = self.why or why
            self.stopped = True
        return True

    def ask(self, asking):
        """While the user is deciding whether to cancel, the job may not pass commit()."""
        with self.turn:
            self.asking = asking
            self.turn.notify_all()

    def commit(self):
        """Called by the job: from here on it can't be paused or cancelled."""
        with self.turn:
            self.turn.wait_for(lambda: not self.asking)
            if self.stopped:
                raise youtube.Cancelled
            self.final = True

    def run(self):
        try:
            self.done.emit(self.job(self), "")
        except youtube.Cancelled:
            self.done.emit(None, "cancelled")
        except youtube.YouTubeError as e:
            self.done.emit(None, str(e))
        except Exception as e:  # keep details out: they could hold private addresses
            self.done.emit(None, f"Something went wrong ({type(e).__name__}).")


class UploadWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.resize(620, 360)
        self.settings = QSettings("NightUploader", "NightUploader")
        self.worker, self.path, self.link, self.ready = None, None, "", False

        self.account = QLabel()
        self.sign_btn = QPushButton("Sign in")
        self.sign_btn.clicked.connect(self.sign_in)
        self.clip = QLabel("No clip chosen. Pick a short one, a minute or less.")
        self.clip.setWordWrap(True)
        self.clip_btn = QPushButton("Choose clip…")
        self.clip_btn.clicked.connect(self.choose)
        self.title = QLineEdit(maxLength=100)
        self.title.textChanged.connect(self.refresh)
        self.main_btn = QPushButton("Upload as unlisted")
        self.main_btn.setMinimumHeight(40)
        self.main_btn.clicked.connect(self.main_clicked)
        self.bar = QProgressBar(maximum=1000)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.link_label = QLabel(textInteractionFlags=Qt.TextSelectableByMouse)
        self.copy_btn = QPushButton("Copy link")
        self.copy_btn.clicked.connect(self.copy)

        def row(*widgets, stretch=0):
            r = QHBoxLayout()
            for i, w in enumerate(widgets):
                r.addWidget(w, 1 if i == stretch else 0)
            return r

        box = QVBoxLayout(self)
        box.addLayout(row(self.account, self.sign_btn))
        box.addLayout(row(self.clip, self.clip_btn))
        box.addLayout(row(QLabel("Title"), self.title, stretch=1))
        box.addWidget(self.main_btn)
        box.addWidget(self.bar)
        box.addWidget(self.status)
        box.addLayout(row(self.link_label, self.copy_btn))
        box.addStretch()
        self.refresh()
        if youtube.signed_in():
            self.check_account()

    def refresh(self):
        busy = self.worker is not None
        self.sign_btn.setText("Switch account" if self.ready else "Sign in")
        for w in (self.sign_btn, self.clip_btn, self.title):
            w.setEnabled(not busy)
        self.main_btn.setText("Cancel" if busy else "Upload as unlisted")
        self.main_btn.setEnabled(busy or bool(self.ready and self.path and youtube.clean_title(self.title.text())))
        if not self.ready and not busy:
            self.account.setText("Not signed in to YouTube")
        self.link_label.setVisible(bool(self.link))
        self.copy_btn.setVisible(bool(self.link))

    def start(self, job, finished):
        def done(result, error):
            self.worker.wait()
            self.worker.deleteLater()
            self.worker = None
            win.keep_awake(False)
            if error:
                self.status.setText("Cancelled." if error == "cancelled" else error)
            else:
                finished(result)
            self.refresh()

        self.worker = Worker(job, self)
        self.worker.progress.connect(self.on_progress)
        self.worker.note.connect(self.status.setText)
        self.worker.open_url.connect(lambda url: QDesktopServices.openUrl(QUrl(url)))
        self.worker.done.connect(done)
        self.worker.start()
        self.refresh()

    # signing in
    def sign_in(self):
        def job(worker):
            youtube.sign_in(worker.open_url.emit, worker.cancelled)
            return youtube.channel()

        self.status.setText("Finish signing in in your browser. Google will warn that the app isn't verified: that's "
                            "expected, because it's your own app.")
        self.start(job, self.on_account)

    def check_account(self):
        self.account.setText("Checking the sign-in…")
        self.ready = False
        self.start(lambda _worker: youtube.channel(), self.on_account)

    def on_account(self, channel):
        self.ready = True
        self.account.setText(f"Channel: {channel['name']}")
        self.status.setText("Signed in." if channel["long_uploads"] else
                            "Signed in. This channel can't upload videos over 15 minutes yet: verify it with a phone "
                            "number at youtube.com/verify before the full app.")

    # uploading
    def choose(self):
        path, _ = QFileDialog.getOpenFileName(self, "Choose a short clip", self.settings.value("clip_dir", ""), VIDEOS)
        if path:
            self.settings.setValue("clip_dir", str(Path(path).parent))
            self.set_clip(path)

    def set_clip(self, path):
        self.path, self.link = Path(path), ""
        self.clip.setText(f"{self.path.name}  ·  {fmt_size(self.path.stat().st_size)}")
        self.title.setText(youtube.clean_title(f"Night Uploader test - {self.path.stem}"))
        self.bar.setValue(0)
        self.refresh()

    def main_clicked(self):
        if self.worker:
            self.worker.stop()
            self.status.setText("Cancelling…")
            return
        path, title = self.path, youtube.clean_title(self.title.text())
        channel_id = self.settings.value("channel_id", "") or ""  # the one confirmed in the main app, if any

        def job(worker):
            try:
                video = youtube.upload(
                    path, title, channel_id=channel_id, progress=worker.progress.emit, cancelled=worker.cancelled,
                    waiting=lambda s: worker.note.emit(f"Connection problem. Trying again in {s:.0f} s…"))
                worker.commit()
            except youtube.Cancelled:
                if worker.why == "cancel":  # not when the window is just being closed
                    youtube.discard(path)
                raise
            youtube.finished(path)
            worker.note.emit("Uploaded. Checking it with YouTube…")
            status = None
            try:
                for _ in range(5):  # a new video can take a moment to show up
                    status = youtube.video_status(video)
                    if status:
                        break
                    time.sleep(2)
            except youtube.YouTubeError:
                pass  # the upload itself worked, so still show the link
            return video, status

        self.link, self.first = "", None
        self.bar.setValue(0)
        self.status.setText("Starting…")
        win.keep_awake(True)
        self.start(job, self.on_uploaded)

    def on_progress(self, sent, size):
        now = time.monotonic()
        if not self.first:
            self.first = (now, sent)
        self.bar.setValue(int(sent / size * 1000))
        text, took = f"{fmt_size(sent)} of {fmt_size(size)}", now - self.first[0]
        if took > 3 and sent > self.first[1]:
            speed = (sent - self.first[1]) / took
            text += f"  ·  {speed * 8 / 1e6:.1f} Mbps  ·  {fmt_left((size - sent) / speed)} left"
        self.status.setText(text)

    def on_uploaded(self, result):
        video, status = result
        self.link = f"https://youtu.be/{video}"
        self.link_label.setText(self.link)
        privacy = (status or {}).get("privacyStatus")
        if privacy == "unlisted":
            self.status.setText("Uploaded, and YouTube confirms it's UNLISTED. Now open the link in a private browser "
                                "window. If it plays, the test passed. It may need a few minutes to process first.")
        elif privacy:
            self.status.setText(f"FAILED: uploaded, but YouTube made it {privacy.upper()} instead of unlisted. "
                                "Change it in YouTube Studio.")
        else:
            self.status.setText("Uploaded, but YouTube couldn't confirm its visibility. Check it in YouTube Studio.")

    def copy(self):
        QApplication.clipboard().setText(self.link)
        self.copy_btn.setText("Copied")

    def closeEvent(self, e):
        if self.worker:
            self.worker.stop("close", force=True)
            self.worker.done.disconnect()
            self.hide()
            self.worker.wait(60000)  # out of sight; usually well under a second
        win.keep_awake(False)
        e.accept()


def main():
    app = QApplication(sys.argv)
    theme.apply(app)
    window = UploadWindow()
    window.show()
    app.exec()


if __name__ == "__main__":
    main()
