"""The overnight run: Windows wakes the PC and starts the app with --night; it uploads the queue, then sleeps
again or shuts down.

Night follows the run from the window's side; the uploading itself is the window's own queue run.
"""
import datetime as dt
import time
from pathlib import Path

from PySide6.QtCore import QObject, QTimer

import log
import win
import youtube

TASK = "Night Uploader"
SCRIPT = Path(__file__).resolve().parent.parent / "Night Uploader.pyw"
JUST_WOKE = 120       # seconds; longer ago than this means the PC was already on
SIGN_IN_TRIES = 600   # seconds to wait for the network after waking
SIGN_IN_EVERY = 15
GRACE = 10            # seconds after the start in which a nudged mouse doesn't count as someone being there
COUNTDOWN = 30        # seconds' warning before sleeping or shutting down


def schedule(on, at=""):
    """Set or remove the daily wake-up at "HH:mm". RuntimeError or OSError if Windows refuses."""
    if on:
        hour, minute = map(int, at.split(":"))
        when = dt.datetime.now().replace(hour=hour, minute=minute, second=0, microsecond=0)
        win.create_wake_task(TASK, when, SCRIPT, "--night", daily=True)
        if not win.task_exists(TASK):
            raise RuntimeError("the wake-up isn't in Windows' Task Scheduler.")
    else:
        win.remove_task(TASK)


def why_not(settings):
    """Why tonight's run shouldn't happen, or ""."""
    if not settings.value("overnight", False, type=bool):
        return "overnight uploading is off."
    if already_on() and not settings.value("even_if_on", False, type=bool):
        return "the PC was already on."
    return ""


def already_on():
    """Whether the PC was on before the set time, rather than woken for it."""
    woke = win.since_wake()
    return woke is None or woke >= JUST_WOKE


class Night(QObject):
    def __init__(self, window):
        super().__init__(window)
        self.window, self.settings = window, window.settings
        self.phase, self.stay = "", False   # "" (not running), "start", "run" or "sleep"
        self.was_on = False                 # the PC was already on, so someone may be using it
        self.timer = QTimer(self, interval=1000)
        self.timer.timeout.connect(self.tick)

    def start(self):
        was_on = already_on()
        why = "it's already running." if self.phase else why_not(self.settings) or (
            "the queue is already uploading." if was_on and self.window.run else "")
        if why:
            log.add(f"Overnight run skipped: {why}")
            return
        self.phase, self.stay, self.time_up, self.tried = "start", was_on, False, 0
        self.was_on = was_on
        self.began, self.clock = dt.datetime.now(), time.monotonic()
        self.finish_at = None
        if self.settings.value("finish", "queue") == "time":
            hour, minute = map(int, self.settings.value("finish_time", "06:00").split(":"))
            self.finish_at = self.began.replace(hour=hour, minute=minute, second=0, microsecond=0)
            if self.finish_at <= self.began:
                self.finish_at += dt.timedelta(days=1)
        log.add(("Overnight run: the PC was already on. Uploading the queue anyway." if was_on else
                 "Overnight run: the PC was woken to upload the queue.") +
                (f" Finishing by {self.finish_at:%H:%M}." if self.finish_at else ""))
        self.window.stay_awake()
        self.window.go("summary")
        self.timer.start()
        self.tick()

    def someone_there(self, since):
        """Whether the mouse or keyboard was used after `since` (as from time.monotonic)."""
        return time.monotonic() - win.idle() > since

    def tick(self):
        w = self.window
        if self.finish_at and not self.time_up and self.phase in ("start", "run") and dt.datetime.now() >= self.finish_at:
            self.time_up = True
            if self.phase == "start":
                self.wind_down("It was time to finish before anything could be uploaded.")
            elif w.run:
                w.run["stop"] = True
                if w.uploading and self.settings.value("pause_at_finish", True, type=bool):
                    w.worker.stop("pause")  # else the one uploading is finished first
        elif self.phase == "start":
            self.get_going()
        elif self.phase == "run" and not (w.run or w.worker or w.removing):
            if w.paused_run and not self.time_up:
                self.stay = True  # paused by hand
            self.wind_down(f"Reached {self.finish_at:%H:%M}. What's left carries on next time." if self.time_up
                           else w.run_text)
        elif self.phase == "sleep":
            self.count_down()
        w.show_night()

    def get_going(self):
        w = self.window
        if w.uploading:  # the PC was put to sleep during an upload
            if not w.run:
                w.all_clicked()
            self.going()
        elif w.worker:
            pass  # still checking the sign-in
        elif not w.folders_ready():
            self.wind_down("Stopped: the Queue or Done folder can't be found.")
        elif not w.anything_to_do():
            self.wind_down("Nothing to upload.")
        elif w.right_channel():
            w.all_clicked()
            self.going()
        elif w.channel:
            self.wind_down("Stopped: the sign-in isn't for the channel you confirmed.")
        elif not youtube.signed_in():
            self.wind_down("Stopped: sign in to YouTube again.")
        elif time.monotonic() - self.clock > SIGN_IN_TRIES:
            self.wind_down("Stopped: couldn't reach YouTube.")
        elif time.monotonic() - self.tried > SIGN_IN_EVERY:  # the network takes a moment to come back
            self.tried = time.monotonic()
            w.check_account()

    def going(self):
        self.phase = "run"
        if self.was_on and self.window.uploading:  # not if there was nothing ready to send
            self.window.tell_running()

    def wind_down(self, text):
        self.phase, self.sleep_from, self.text = "sleep", time.monotonic(), text
        self.settings.setValue("last_night", f"{self.began:%d %b, %H:%M} to {dt.datetime.now():%H:%M}. {text}")
        log.add(f"Overnight run: {text}")

    def count_down(self):
        if self.stay or self.settings.value("in_use", "stay") == "stay" and (
                self.someone_there(self.clock + GRACE) or self.someone_there(self.sleep_from)):
            self.end()
            log.add("Overnight run: over. The PC stays on, because " +
                    ("it was already on." if self.was_on else "you're using it."))
        elif self.left() <= 0:
            self.end()
            if self.shuts_down():
                log.add("Overnight run: over. Shutting the PC down.")
                if not win.shut_down():
                    log.problem("Windows refused to shut the PC down.")
                return
            log.add("Overnight run: over. Going back to sleep.")
            if win.sleep_pc():  # returns once the PC is awake again
                log.add("The PC is awake again.")
            else:
                log.problem("Windows refused to put the PC to sleep.")

    def shuts_down(self):
        return self.settings.value("after", "sleep") == "off"

    def left(self):
        return COUNTDOWN - (time.monotonic() - self.sleep_from)

    def end(self):
        self.timer.stop()
        self.phase = ""
        self.window.stay_awake()
        self.window.show_night()

    def status(self):
        if self.phase == "sleep":
            return f"{self.text} {'Shutting down' if self.shuts_down() else 'Going to sleep'} in {max(0, self.left()):.0f} s."
        if self.phase:
            return ("Waiting for the network…" if self.phase == "start" else "Uploading the queue.") + (
                " The PC stays on afterwards." if self.stay else " The PC shuts down afterwards." if self.shuts_down()
                else " The PC goes back to sleep afterwards.")
        last = self.settings.value("last_night", "")
        return f"Last run: {last}" if last else ""
