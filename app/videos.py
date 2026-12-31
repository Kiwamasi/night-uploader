"""The Thumbnails page: every video on the channel, to number titles and set a thumbnail on many at once."""
import datetime as dt
import json
import time
from pathlib import Path

from PySide6.QtCore import QBuffer, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QImage, QPixmap
from PySide6.QtWidgets import (
    QApplication, QFileDialog, QHBoxLayout, QLineEdit, QMessageBox, QPlainTextEdit, QScrollArea, QSpinBox, QVBoxLayout,
    QWidget,
)

import log
import youtube
from upload_test import Worker
from widgets import Card, CardGrid, Dropdown, Thumb, button, label, panel, row

CHANGES = youtube.ROOT / "title_changes.json"  # the last batch, to undo it; private, .gitignore covers it
SHOWN = 60                 # cards added at a time
EDIT = 50                  # what YouTube charges for one change
DAILY = 9000               # of the 10,000 units a day; the rest is left for uploads
SMALL = 2_000_000          # bytes; bigger pictures are made smaller, because one is sent for every video
STOPS = (youtube.SignInNeeded, youtube.LimitReached, youtube.Temporary)


def new_title(mode, old, text, number):
    """The title with its number. {n} in text is where it goes; without one it goes at the end."""
    if mode == "keep":
        return old
    text = text if "{n}" in text else f"{text} {{n}}"
    text = text.replace("{n}", number)
    return " ".join((f"{old} {text}" if mode == "add" else text).replace("<", "").replace(">", "").split())


def load_picture(path):
    """-> (bytes to send, their type, QPixmap), or None if it isn't a picture"""
    image = QImage(str(path))
    if image.isNull():
        return None
    data, kind = Path(path).read_bytes(), {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg"}.get(
        Path(path).suffix.lower())
    if not kind or len(data) > SMALL:
        kind, smaller = "image/jpeg", image
        if image.width() > 3840 or image.height() > 2160:
            smaller = image.scaled(3840, 2160, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        for quality in (92, 85, 75, 60, 40):
            buffer = QBuffer()
            buffer.open(QBuffer.WriteOnly)
            smaller.convertToFormat(QImage.Format_RGB888).save(buffer, "JPEG", quality)
            data = bytes(buffer.data())
            if len(data) <= SMALL:
                break
    return data, kind, QPixmap.fromImage(image.scaled(640, 640, Qt.KeepAspectRatio, Qt.SmoothTransformation))


class Videos(QWidget):
    got_picture = Signal(str, bytes)      # video id, JPEG
    changed = Signal(str, str, bool)      # video id, its new title, whether it has the new thumbnail

    def __init__(self, window):
        super().__init__()
        self.setObjectName("page")
        self.window_, self.settings = window, window.settings
        self.videos, self.picked, self.cards, self.pictures = [], [], {}, {}
        self.asked, self.worker, self.loaded, self.picture, self.shown = set(), None, "", None, SHOWN
        self.last_click, self.editing = "", False
        self.got_picture.connect(self.on_picture)
        self.changed.connect(self.on_changed)

        self.info, self.note, self.warning = label("", "dim"), label("", "dim", wrap=True), label("", wrap=True)
        self.refresh_btn = button("Refresh", self.load, icon="refresh")
        self.privacy = self.choices((("", "Any visibility"), ("public", "Public"), ("unlisted", "Unlisted"),
                                     ("private", "Private")), self.refilter)
        self.age = self.choices(((0, "Any date"), (1, "Last 24 hours"), (7, "Last 7 days"), (30, "Last 30 days"),
                                 (365, "Last year")), self.refilter)
        self.sort = self.choices((("new", "Newest first"), ("old", "Oldest first"), ("title", "By title")), self.refilter)
        self.all_btn = button("Select all", self.pick_all)
        self.none_btn = button("Clear", self.pick_none)
        self.grid = CardGrid()
        self.more_btn = button("Show more", self.show_more)
        inside = QWidget()
        inside.setObjectName("page")
        cards = QVBoxLayout(inside)
        cards.setContentsMargins(0, 0, 8, 0)
        cards.addWidget(self.grid)
        cards.addWidget(self.more_btn, 0, Qt.AlignCenter)
        cards.addStretch()
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        area.setWidget(inside)

        self.count = label("", "h2")
        self.mode = self.choices((("add", "Add to the end of titles"), ("replace", "Replace titles with"),
                                  ("keep", "Leave titles alone")), self.show_state, 210)
        self.text = QLineEdit("- Part {n}", maxLength=100)
        self.text.setToolTip("{n} is where the number goes")
        self.text.textChanged.connect(self.show_state)
        self.start = QSpinBox(minimum=0, maximum=99999, value=1)
        self.start.setFixedWidth(64)
        self.start.setButtonSymbols(QSpinBox.NoButtons)
        self.start.valueChanged.connect(self.show_state)
        self.digits = self.choices(((1, "1, 2, 3"), (2, "01, 02, 03"), (3, "001, 002")), self.show_state, 115)
        self.order = self.choices((("old", "Number oldest first"), ("new", "Number newest first"),
                                   ("click", "Number as I clicked")), self.show_state, 200)
        self.thumb = Thumb()
        self.thumb.setFixedSize(160, 90)
        self.thumb_btn = button("Choose thumbnail", self.choose_picture, icon="picture")
        self.no_thumb_btn = button("Remove", self.drop_picture, "link")
        self.thumb_note = label("", "dim", wrap=True)
        self.preview = QPlainTextEdit(readOnly=True)
        self.preview.setFixedHeight(90)
        self.apply_btn = button("", self.apply, "primary")
        self.stop_btn = button("Stop", self.stop_clicked)
        self.undo_btn = button("Undo last title change", self.undo, "link")
        side = QVBoxLayout()
        side.addWidget(self.thumb_btn, 0, Qt.AlignLeft)
        side.addLayout(row(self.thumb_note, self.no_thumb_btn, stretch=0))
        bottom = QHBoxLayout()
        bottom.setSpacing(16)
        bottom.addWidget(self.thumb)
        bottom.addLayout(side, 2)
        bottom.addWidget(self.preview, 5)
        self.edit = panel(row(self.count, None, self.order),
                          row(self.mode, self.text, label("from", "dim"), self.start, self.digits, stretch=1), bottom)
        box = QVBoxLayout(self)
        box.setContentsMargins(24, 20, 16, 16)
        box.setSpacing(12)
        box.addLayout(row(label("Thumbnails", "h1"), self.info, None, self.undo_btn, self.refresh_btn))
        box.addLayout(row(self.privacy, self.age, self.sort, None, self.all_btn, self.none_btn))
        box.addWidget(area, 1)
        box.addWidget(self.edit)
        box.addWidget(self.warning)
        box.addLayout(row(self.note, self.stop_btn, self.apply_btn, stretch=0))
        self.setAcceptDrops(True)
        self.show_state()

    @staticmethod
    def choices(items, slot, width=140):
        c = Dropdown()
        c.setFixedWidth(width)
        for value, text in items:
            c.addItem(text, value)
        c.currentIndexChanged.connect(lambda _i: slot())
        return c

    # ------------------------------------------------------------ the list
    def opened(self):
        if self.loaded != self.settings.value("channel_id", "") and not self.worker:
            self.load()

    def load(self):
        if self.worker:
            return
        if not self.window_.right_channel():
            self.note.setText("Sign in and confirm your channel in Settings first.")
            return
        self.note.setText("Getting your videos from YouTube…")
        self.run(lambda worker: youtube.uploads(worker.cancelled), self.on_loaded)

    def run(self, job, finished):
        def done(result, error):
            self.worker.wait()
            self.worker.deleteLater()
            self.worker, self.editing = None, False
            if error:
                self.note.setText("Stopped." if error == "cancelled" else error)
            else:
                finished(result)
            self.show_state()

        self.worker = Worker(job, self)
        self.worker.note.connect(self.note.setText)
        self.worker.done.connect(done)
        self.worker.start()
        self.show_state()

    def on_loaded(self, videos):
        self.loaded, self.videos = self.settings.value("channel_id", ""), videos
        known = {v["id"] for v in videos}
        self.picked = [i for i in self.picked if i in known]
        self.pictures, self.asked = {}, set()
        self.note.setText("" if videos else "There are no videos on this channel yet.")
        self.show_cards()

    def matching(self):
        """The videos the filters and the search box leave."""
        words, privacy, days = self.window_.search.text().lower(), self.privacy.currentData(), self.age.currentData()
        since = f"{dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days):%Y-%m-%dT%H:%M:%S}" if days else ""
        found = [v for v in self.videos if words in v["title"].lower() and privacy in ("", v["privacy"])
                 and v["published"] >= since]
        if self.sort.currentData() == "old":
            found.reverse()
        elif self.sort.currentData() == "title":
            found.sort(key=lambda v: v["title"].lower())
        return found

    def refilter(self):
        self.shown = SHOWN
        self.show_cards()

    def show_more(self):
        self.shown += SHOWN
        self.show_cards()

    def show_cards(self):
        found = self.matching()
        self.cards, cards = {}, []
        for v in found[:self.shown]:
            when = dt.datetime.fromisoformat(v["published"].replace("Z", "+00:00")).astimezone()
            open_btn = button("Open", lambda v=v: QDesktopServices.openUrl(QUrl(f"https://youtu.be/{v['id']}")), "link",
                              "open")
            card = Card(v["title"], f"{v['privacy'].capitalize()}  ·  {when:%d %b %Y}",
                        f"{v['title']}\nClick to select it. Shift-click selects everything in between.",
                        controls=(open_btn,))
            m, s = divmod(v["seconds"], 60)
            card.thumb.set(self.pictures.get(v["id"]), f"{m // 60}:{m % 60:02}:{s:02}" if m >= 60 else f"{m}:{s:02}")
            card.clicked.connect(lambda i=v["id"]: self.clicked(i))
            self.cards[v["id"]] = card
            cards.append(card)
            self.want_picture(v)
        self.grid.set_cards(cards)
        self.more_btn.setVisible(len(found) > self.shown)
        self.info.setText(f"{len(found)} of {len(self.videos)} videos" if self.videos else "")
        self.show_state()

    def want_picture(self, video):
        if video["id"] in self.asked or not video["picture"]:
            return
        self.asked.add(video["id"])

        def job():
            data = youtube.picture(video["picture"])
            try:
                self.got_picture.emit(video["id"], data)
            except RuntimeError:  # the window has gone
                pass
        self.window_.pool.submit(job)

    def on_picture(self, video, data):
        picture = QPixmap()
        if picture.loadFromData(data) and video not in self.pictures:  # unless it has just been given a new one
            self.pictures[video] = picture
            if video in self.cards:
                self.cards[video].thumb.set(picture)

    # ------------------------------------------------------------ picking
    def clicked(self, video):
        if self.editing:
            return
        shown = [v["id"] for v in self.matching()]
        if QApplication.keyboardModifiers() & Qt.ShiftModifier and self.last_click in shown and video in shown:
            a, b = shown.index(self.last_click), shown.index(video)
            between = shown[a:b + 1] if a <= b else shown[b:a + 1][::-1]
            self.picked += [i for i in between if i not in self.picked]
        elif video in self.picked:
            self.picked.remove(video)
        else:
            self.picked.append(video)
        self.last_click = video
        self.show_state()

    def pick_all(self):
        self.picked += [v["id"] for v in self.matching() if v["id"] not in self.picked]
        self.show_state()

    def pick_none(self):
        self.picked = []
        self.show_state()

    # ------------------------------------------------------------ what will change
    def plan(self):
        """[(video, number, new title)] for the picked videos, in the order they're numbered"""
        by_id = {v["id"]: v for v in self.videos}
        videos = [by_id[i] for i in self.picked if i in by_id]
        if self.order.currentData() != "click":
            videos.sort(key=lambda v: v["published"], reverse=self.order.currentData() == "new")
        numbers = [str(self.start.value() + i).zfill(self.digits.currentData()) for i in range(len(videos))]
        return [(v, n, new_title(self.mode.currentData(), v["title"], self.text.text(), n))
                for v, n in zip(videos, numbers)]

    def spent(self):
        """Units used by this page since YouTube's day began (midnight Pacific Time, give or take summer time)."""
        day, used = (self.settings.value("edit_units", "") or " 0").split(" ")
        return int(used) if day == self.today() else 0

    @staticmethod
    def today():
        return f"{dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=8):%Y-%m-%d}"

    def cost(self, plan):
        return sum((EDIT + 1) * (title != v["title"]) + EDIT * bool(self.picture) for v, _, title in plan)

    def show_state(self):
        if not hasattr(self, "undo_btn"):
            return  # still being built
        plan, busy, keep = self.plan(), self.worker is not None, self.mode.currentData() == "keep"
        marks = {v["id"]: "✓" if keep else n for v, n, _ in plan}
        for i, card in self.cards.items():
            card.thumb.set_mark(marks.get(i, ""))
        long = [t for _, _, t in plan if len(t) > 100]
        changes = [(v, t) for v, _, t in plan if t != v["title"] or self.picture]
        over = self.spent() + self.cost(plan) > DAILY
        self.edit.setVisible(bool(plan))
        self.edit.setEnabled(not busy)
        self.count.setText(f"{len(plan)} selected")
        for w in (self.text, self.start, self.digits, self.order):
            w.setEnabled(not keep)
        self.preview.setPlainText("\n".join(
            f"{v['title']}   →   {t}{'   (too long)' if len(t) > 100 else ''}" if t != v["title"] else v["title"]
            for v, _, t in plan))
        self.no_thumb_btn.setVisible(bool(self.picture))
        n = len(changes)
        self.apply_btn.setText(f"Change {n} video{'s' if n != 1 else ''}")
        self.apply_btn.setVisible(bool(plan) and not self.editing)
        self.apply_btn.setEnabled(bool(changes) and not busy and not long and not over and self.window_.right_channel())
        self.stop_btn.setVisible(self.editing)
        self.refresh_btn.setEnabled(not busy)
        self.none_btn.setEnabled(bool(plan) and not busy)
        self.all_btn.setEnabled(bool(self.videos) and not busy)
        self.undo_btn.setVisible(CHANGES.exists())
        self.undo_btn.setEnabled(not busy)
        self.warning.setText(
            "" if not plan or busy else
            f"{len(long)} title{'s are' if len(long) != 1 else ' is'} over YouTube's 100 characters." if long else
            f"Too many for one day: YouTube allows about {(DAILY - self.spent()) // EDIT} more changes today. "
            "A title and a thumbnail count as two." if over else "")
        self.warning.setVisible(bool(self.warning.text()))

    # ------------------------------------------------------------ the thumbnail
    def choose_picture(self):
        path, _ = QFileDialog.getOpenFileName(self, "Choose a thumbnail", self.settings.value("thumb_dir", ""),
                                              "Pictures (*.png *.jpg *.jpeg *.webp *.bmp)")
        if path:
            self.set_picture(path)

    def set_picture(self, path):
        self.settings.setValue("thumb_dir", str(Path(path).parent))
        try:
            self.picture = load_picture(path)
        except OSError:
            self.picture = None
        if self.picture:
            size = QImage(str(path)).size()
            wide = abs(size.width() / size.height() - 16 / 9) < .02
            self.thumb.set(self.picture[2])
            self.thumb_note.setText(f"{Path(path).name}  ·  {size.width()}×{size.height()}" + (
                "" if wide else "  ·  Not 16:9, so it won't fill the frame"))
        else:
            self.thumb.set(QPixmap())
            self.thumb_note.setText("That isn't a picture this app can read.")
        self.show_state()

    def drop_picture(self):
        self.picture = None
        self.thumb.set(QPixmap())
        self.thumb_note.setText("")
        self.show_state()

    def dragEnterEvent(self, e):
        if self.picked and not self.worker and e.mimeData().hasUrls() and e.mimeData().urls()[0].isLocalFile():
            e.acceptProposedAction()

    def dropEvent(self, e):
        self.set_picture(e.mimeData().urls()[0].toLocalFile())

    # ------------------------------------------------------------ changing them
    def apply(self):
        plan = [(v["id"], v["title"], t, n) for v, n, t in self.plan() if t != v["title"] or self.picture]
        titles, picture = [p for p in plan if p[1] != p[2]], self.picture
        what = " and ".join(filter(None, (f"{len(titles)} title{'s' if len(titles) != 1 else ''}" if titles else "",
                                          f"{len(plan)} thumbnail{'s' if len(plan) != 1 else ''}" if picture else "")))
        example = f"\n\nThe first one becomes:\n{titles[0][2]}" if titles else ""
        if QMessageBox.question(
                self, "Night Uploader", f"Change {what} on YouTube?{example}\n\n" + (
                    "Titles can be undone here. " if titles else "") + (
                    "The old thumbnails can't be brought back by this app." if picture else ""),
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        changes = [{"id": i, "old": old, "new": new} for i, old, new, _ in titles]
        if changes:
            self.save_changes(changes)  # all of them first, in case the app is closed half way
        log.add(f"Thumbnails: changing {what}.")
        self.change([(i, old, new) for i, old, new, _ in plan], picture,
                    lambda result: self.on_applied(result, changes))

    @staticmethod
    def save_changes(changes):
        if not changes:
            CHANGES.unlink(missing_ok=True)
            return
        tmp = CHANGES.with_suffix(".tmp")
        tmp.write_text(json.dumps(changes), encoding="utf-8")
        tmp.replace(CHANGES)

    def change(self, plan, picture, finished):
        """Change titles (id, old, new) and, with picture, thumbnails. One video at a time, so it can be stopped."""
        confirmed = self.settings.value("channel_id", "")

        def patiently(worker, step):
            for wait in (2, 5, 0):
                try:
                    return step()
                except youtube.Temporary:
                    if not wait:
                        raise
                    end = time.monotonic() + wait
                    while time.monotonic() < end and not worker.cancelled():
                        time.sleep(.1)

        def job(worker):
            result = {"done": [], "problems": [], "stopped": "", "units": 1, "titled": []}
            if patiently(worker, youtube.channel)["id"] != confirmed:
                raise youtube.YouTubeError("Stopped: the sign-in isn't for the channel you confirmed.")
            for at, (video, old, new) in enumerate(plan):
                if worker.cancelled():
                    result["stopped"] = "You stopped it."
                    break
                worker.note.emit(f"Changing {at + 1} of {len(plan)}: {new}")
                titled = False
                try:
                    if new != old:
                        result["units"] += EDIT + 1
                        patiently(worker, lambda: youtube.set_title(video, new, old))
                        titled = True
                        result["titled"].append(video)
                        self.changed.emit(video, new, False)
                    if picture:
                        result["units"] += EDIT
                        patiently(worker, lambda: youtube.set_thumbnail(video, picture[0], picture[1]))
                        self.changed.emit(video, new, True)
                    result["done"].append(video)
                except youtube.YouTubeError as e:
                    half = "The title was changed, but not the thumbnail: " if titled else ""
                    result["problems"].append((video, new if titled else old, f"{half}{e}", titled))
                    if isinstance(e, youtube.Temporary) and new != old and not titled:
                        result["titled"].append(video)  # it may have gone through, so undo has to look at it
                    if isinstance(e, STOPS):
                        result["stopped"] = str(e)
                        break
            return result

        self.editing = True
        self.run(job, finished)

    def on_changed(self, video, title, thumbnail):
        for v in self.videos:
            if v["id"] == video:
                v["title"] = title
        if thumbnail and self.picture:
            self.pictures[video] = self.picture[2]
        if video in self.cards:
            card = self.cards[video]
            card.title = title
            card.show_details()
            card.set_width(card.width())
            if thumbnail and self.picture:
                card.thumb.set(self.picture[2])

    def on_applied(self, result, titles):
        if titles:  # undo only what was really changed
            self.save_changes([c for c in titles if c["id"] in result["titled"]])
        plan = [v["id"] for v, _, _ in self.plan()]
        # one whose title is already changed isn't left selected: changing it again would number it twice
        gone = {*result["done"], *(video for video, _, _, titled in result["problems"] if titled)}
        left = [i for i in plan if i not in gone]
        if left and self.mode.currentData() != "keep":
            self.start.setValue(self.start.value() + plan.index(left[0]))  # so the rest keeps its numbers
        self.picked = [i for i in self.picked if i in left]
        self.report(result, "changed", f" {len(left)} still selected." if left else "")

    def report(self, result, word, more=""):
        self.settings.setValue("edit_units", f"{self.today()} {self.spent() + result['units']}")
        n = len(result["done"])
        text = f"{n} video{'s' if n != 1 else ''} {word}."
        for _, title, why, _ in result["problems"]:
            log.problem(f"Thumbnails: \"{title}\": {why}")
        if result["stopped"]:
            text += f" Stopped: {result['stopped']}"
        elif result["problems"]:
            text += f" {len(result['problems'])} couldn't be: {result['problems'][0][2]}"
        log.add(f"Thumbnails: {text}", log.OK if not result["problems"] and not result["stopped"] else log.INFO)
        self.show_state()
        self.note.setText(text + more)

    def undo(self):
        try:
            changes = json.loads(CHANGES.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            changes = []
        n = len(changes)
        if self.spent() + n * (EDIT + 1) > DAILY:
            self.note.setText("That's too many changes for today. Try again tomorrow.")
            return
        if not n or QMessageBox.question(
                self, "Night Uploader", f"Put back {n} title{'s' if n != 1 else ''}?\n\nThe first one becomes:\n"
                f"{changes[0]['old']}\n\nTitles changed since then are left alone.",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return

        def finished(result):
            back = set(result["done"])
            left = [c for c in changes if c["id"] not in back] if result["stopped"] else []
            self.save_changes(left)
            self.report(result, "put back")
        log.add(f"Thumbnails: putting back {n} titles.")
        self.change([(c["id"], c["new"], c["old"]) for c in changes], None, finished)

    def stop_clicked(self):
        if self.worker:
            self.worker.stop()
            self.note.setText("Stopping after this one…")

    def stop(self):
        """The window is closing."""
        if self.worker:
            self.worker.stop("close", force=True)
            self.worker.done.disconnect()
            self.worker.wait(60000)
