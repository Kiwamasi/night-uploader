"""The Upload speed page: a speed test, and how long uploads should take at the last speed measured."""
import datetime as dt
import http.client
import json
import os
import time

from PySide6.QtWidgets import QProgressBar, QVBoxLayout, QWidget

import log
import youtube
from upload_test import Worker, fmt_size
from widgets import button, label, panel, row, scroll_page

HOST, PATH = "speed.cloudflare.com", "/__up"  # throws away what it's sent, and says how much it got
SECONDS = 10               # how long to measure for
GIVE_UP = 30               # a very slow line is judged on what it managed in this time
MOST = 300_000_000         # bytes a test may send
BIGGEST = 50_000_000       # in one request
WORTH = 10                 # seconds an upload has to take before its speed says anything
LINES = (1080, 720)


def connect():
    return http.client.HTTPSConnection(HOST, timeout=15)


def measure(progress, cancelled):
    """-> bits a second, sending to Cloudflare over one connection, like an upload does. progress(0 to 1)"""
    block, began = os.urandom(65536), time.monotonic()
    results, total, size, sent = [], 0, 200_000, 0
    connection = connect()

    def body(size):
        nonlocal sent
        sent = 0
        while sent < size:
            now = time.monotonic()
            if cancelled():
                raise youtube.Cancelled
            if now - began > GIVE_UP:
                raise TimeoutError
            progress(min(.99, (now - began) / (SECONDS + 3)))
            part = block[:size - sent]
            yield part
            sent += len(part)

    try:
        connection.connect()
        while True:
            start = time.monotonic()
            try:
                connection.request("POST", PATH, body(size), {
                    "Content-Type": "application/octet-stream", "Content-Length": str(size)})
                reply = connection.getresponse()
                reply.read()
            except TimeoutError:
                if time.monotonic() - began <= GIVE_UP or not sent:
                    raise
                results.append((sent, time.monotonic() - start))
                break
            if reply.status != 200:
                raise youtube.YouTubeError(f"The speed test service said no ({reply.status}). Try again later.")
            now = time.monotonic()
            results.append((size, now - start))
            total += size
            left = SECONDS + 3 - (now - began)
            if left < 1 or total >= MOST:
                break
            # two short ones to get up to speed, then the longest that fits
            size = int(size / (now - start) * (2 if len(results) == 1 else left))
            size = max(200_000, min(size, BIGGEST, MOST - total + 200_000))
    except (OSError, http.client.HTTPException):
        raise youtube.YouTubeError("Couldn't reach the speed test. Check the internet connection.") from None
    finally:
        connection.close()
    counted = results[2:] or results[-1:]
    return sum(b for b, _ in counted) * 8 / sum(t for _, t in counted)


def averages(videos):
    """{1080: (how many, average bytes, average seconds), …} from [(lines, bytes, seconds)]"""
    found = {}
    for lines in LINES:
        same = [v for v in videos if v[0] == lines and v[1]]
        if same:
            found[lines] = (len(same), sum(v[1] for v in same) / len(same), sum(v[2] for v in same) / len(same))
    return found


def fmt_about(seconds):
    m = round(seconds / 60)
    return "under a minute" if seconds < 60 else f"{m} min" if m < 60 else f"{m // 60} h {m % 60} min" if m % 60 else (
        f"{m // 60} h")


class Speed(QWidget):
    def __init__(self, window):
        super().__init__()
        self.setObjectName("page")
        self.window_, self.settings = window, window.settings
        self.worker = self.reader = None
        self.channel_videos, self.read_for = [], ""  # what YouTube says about uploaded files, and whose they are
        self.result, self.about = label("", "h1"), label("", "dim", wrap=True)
        self.bar = QProgressBar(maximum=1000)
        self.bar.setTextVisible(False)
        self.note = label("", "dim", wrap=True)
        self.test_btn = button("Test upload speed", self.test_clicked, "primary")
        self.rows, average = {}, []
        for lines in LINES:
            self.rows[lines] = [label("", "dim", wrap=True), label("", "h2")]
            text = QVBoxLayout()
            text.setSpacing(2)
            text.addWidget(label(f"Your average {lines}p video"))
            text.addWidget(self.rows[lines][0])
            line = row(None, self.rows[lines][1])
            line.insertLayout(0, text, 1)
            average.append(line)
        self.average_note = label("", "dim", wrap=True)
        self.queue_time, self.queue_note = label("", "h2"), label("", "dim", wrap=True)
        area, box = scroll_page()
        box.addWidget(label("Upload speed", "h1"))
        box.addWidget(panel(row(self.result, None, self.test_btn), self.about, self.bar, self.note))
        box.addWidget(panel(label("How long uploads take", "h2"), *average, self.average_note))
        box.addWidget(panel(row(label("The queue", "h2"), None, self.queue_time), self.queue_note))
        box.addWidget(label(f"The test sends random data to Cloudflare for about {SECONDS} seconds, "
                            f"{MOST // 1_000_000} MB at most. No videos or account details are sent.", "dim", wrap=True))
        box.addStretch()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(area)
        self.bar.hide()

    # ------------------------------------------------------------ the last speed measured
    def last(self):
        """{"bps", "when", "by": "test" or "upload"}, or None if nothing has been measured yet"""
        try:
            found = json.loads(self.settings.value("speed", ""))
            return found if found["bps"] > 0 else None
        except (TypeError, ValueError, KeyError):
            return None

    def save(self, bps, by):
        self.settings.setValue("speed", json.dumps(
            {"bps": bps, "when": dt.datetime.now().isoformat(timespec="seconds"), "by": by}))
        self.window_.load_queue()  # its estimates
        self.show_state()

    def uploaded(self, sent, seconds):
        """A real upload is done: the best measurement there is."""
        if seconds >= WORTH and sent > 0:
            self.save(sent * 8 / seconds, "upload")

    def time_for(self, size):
        """How long size bytes should take, like "1 h 45 min"; "" if no speed is known"""
        last = self.last()
        return fmt_about(size * 8 / last["bps"]) if last and size > 0 else ""

    # ------------------------------------------------------------ the test
    def test_clicked(self):
        if self.worker:
            self.stop_test()
            return
        if self.window_.uploading:
            return
        self.note.setText("")
        self.bar.setValue(0)

        def done(bps, error):
            self.worker.wait()
            self.worker.deleteLater()
            self.worker = None
            if error:
                self.note.setText("Stopped." if error == "cancelled" else error)
                if error != "cancelled":
                    log.problem(f"Speed test: {error}")
            else:
                log.add(f"Speed test: {bps / 1e6:.1f} Mbps upload.", log.OK)
                self.save(bps, "test")
            self.show_state()

        self.worker = Worker(lambda w: measure(lambda part: w.progress.emit(int(part * 1000), 1000), w.cancelled), self)
        self.worker.progress.connect(lambda at, _of: self.bar.setValue(at))
        self.worker.done.connect(done)
        self.worker.start()
        self.show_state()

    def stop_test(self):
        if self.worker:
            self.worker.stop()

    # ------------------------------------------------------------ average videos
    def opened(self):
        """Ask YouTube about the channel's files, once per channel and after new uploads."""
        channel = self.settings.value("channel_id", "")
        if self.window_.right_channel() and not self.reader and self.read_for != channel:
            def done(videos, error):
                self.reader.wait()
                self.reader.deleteLater()
                self.reader = None
                if error:
                    log.problem(f"Couldn't get your videos' sizes: {error}")
                else:
                    self.channel_videos, self.read_for = videos, channel
                self.show_state()
            self.reader = Worker(lambda w: youtube.file_sizes(w.cancelled), self)
            self.reader.done.connect(done)
            self.reader.start()
        self.show_state()

    def queue_videos(self):
        """[(lines, bytes, seconds)] of the videos in the queue that have been looked at"""
        found = []
        for f, _ in self.window_.queue_files:
            length, _, res = self.window_.seen.get(str(f), (0, None, ""))
            try:
                w, _, h = res.partition("×")
                found.append((min(int(w), int(h)) if h else int(res.rstrip("p") or 0), f.stat().st_size, length))
            except (OSError, ValueError):
                pass
        return found

    # ------------------------------------------------------------ showing it all
    def show_state(self):
        window, last = self.window_, self.last()
        self.result.setText(f"{last['bps'] / 1e6:.1f} Mbps" if last else "Not measured yet")
        self.about.setText(
            f"About {fmt_size(last['bps'] / 8 * 3600)} an hour. Measured "
            f"{'by a test' if last['by'] == 'test' else 'during your last upload'}, "
            f"{dt.datetime.fromisoformat(last['when']):%d %b %Y, %H:%M}." if last else
            "Run a test, or upload a video, to see how long uploads will take.")
        self.bar.setVisible(bool(self.worker))
        self.note.setVisible(bool(self.note.text()))
        self.test_btn.setText("Stop" if self.worker else "Test upload speed")
        self.test_btn.setEnabled(bool(self.worker) or not window.uploading)
        self.test_btn.setToolTip("Not while a video is uploading: each would slow the other down" if window.uploading
                                 else "")
        self.show_averages()
        self.show_queue()

    def show_averages(self):
        channel, queue = averages(self.channel_videos), averages(self.queue_videos())
        for lines, (details, took) in self.rows.items():
            count, size, seconds = channel.get(lines) or queue.get(lines) or (0, 0, 0)
            where = "on your channel" if lines in channel else "in the queue"
            length = f"  ·  {fmt_about(seconds)} long" if seconds else ""
            details.setText(f"{fmt_size(size)}{length}  ·  from {count} video{'s' if count != 1 else ''} {where}"
                            if count else f"No {lines}p videos on your channel or in the queue yet.")
            took.setText(self.time_for(size).capitalize() or ("Test the speed first" if count else "–"))
        self.average_note.setText(
            "Getting your videos' sizes from YouTube…" if self.reader else
            "" if self.window_.right_channel() else
            "Sign in and confirm your channel in Settings to include the videos on it.")
        self.average_note.setVisible(bool(self.average_note.text()))

    def show_queue(self):
        window, last = self.window_, self.last()
        sizes = [window.left_to_send(f) for f, _ in window.waiting()]
        self.queue_time.setText(self.time_for(sum(sizes)).capitalize())
        text = f"{len(sizes)} video{'s' if len(sizes) != 1 else ''}, {fmt_size(sum(sizes))} to send." if sizes else (
            "Nothing is waiting.")
        if sizes and last and window.night.isChecked() and window.finish.currentData() == "time":
            span = window.wake_time.time().secsTo(window.finish_time.time()) % 86400 or 86400
            fits = sum(sizes) * 8 / last["bps"] < span
            text += (f" The overnight run has {fmt_about(span)}, so it should "
                     f"{'all fit in one night' if fits else 'take more than one night'}.")
        self.queue_note.setText(text)

    def stop(self):
        """The window is closing."""
        for worker in (self.worker, self.reader):
            if worker:
                worker.stop("close", force=True)
                worker.done.disconnect()
                worker.wait(20000)
