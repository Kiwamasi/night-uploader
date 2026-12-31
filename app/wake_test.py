"""Night Uploader wake test: sleep, wake on a timer, click a button.

Opened normally it shows the setup window. The scheduled task opens it with --woke.
"""
import datetime as dt
import json
import sys
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import (
    QApplication, QHBoxLayout, QLabel, QMessageBox, QPlainTextEdit, QPushButton, QSpinBox, QVBoxLayout, QWidget,
)

import win

APP_NAME = "Night Uploader – Wake Test"
TASK = "Night Uploader Wake Test"
ROOT = Path(__file__).resolve().parent.parent
STATE, LOG = ROOT / "wake_test_state.json", ROOT / "wake_test_log.txt"
SLEEP_DELAY = 2       # seconds' warning before the PC is put to sleep
CLICK_TRIES = 5
LATE_LIMIT = 90       # a wake this many seconds late counts as a fail


def now():
    return dt.datetime.now()


def log(text):
    with LOG.open("a", encoding="utf-8") as f:
        f.write(f"{now():%Y-%m-%d %H:%M:%S}  {text}\n")


def load():
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save(**changes):
    state = {**load(), **changes}
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2), encoding="utf-8")
    tmp.replace(STATE)


def judge(state, slept, late, clicked):
    """-> (passed, message)"""
    if slept < 20:
        return False, "The PC never went to sleep, so this didn't test the wake-up. Try again."
    if state.get("woke_early"):
        return False, "The PC woke before the set time (a key, the mouse or another program). Try again."
    if late > LATE_LIMIT:
        return False, f"The PC woke {late:.0f} seconds late, so the timer didn't wake it."
    if not clicked:
        return False, "The PC woke on time, but the click didn't land. It may have been on the lock screen."
    return True, "The PC slept, woke itself on time and clicked the button."


class SetupWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.resize(560, 420)
        self.countdown, self.wake_at, self.slept0, self.shown = None, None, 0, None
        self.seconds = QSpinBox(minimum=30, maximum=3600, singleStep=30, value=30, suffix=" sec")
        self.start_btn = QPushButton("Start test")
        self.start_btn.setMinimumHeight(40)
        self.start_btn.clicked.connect(self.toggle)
        self.status = QLabel("Save your work first. The PC goes to sleep, wakes itself, then clicks a test button.")
        self.status.setWordWrap(True)
        self.view = QPlainTextEdit(readOnly=True)
        row = QHBoxLayout()
        row.addWidget(QLabel("Wake the PC after"))
        row.addWidget(self.seconds)
        row.addStretch()
        self.logon_label = QLabel()
        self.logon_btn = QPushButton()
        self.logon_btn.clicked.connect(self.toggle_logon)
        logon_row = QHBoxLayout()
        logon_row.addWidget(self.logon_label)
        logon_row.addStretch()
        logon_row.addWidget(self.logon_btn)
        box = QVBoxLayout(self)
        box.addLayout(logon_row)
        box.addLayout(row)
        box.addWidget(self.start_btn)
        box.addWidget(self.status)
        box.addWidget(QLabel("Log"))
        box.addWidget(self.view)
        self.timer = QTimer(self, interval=1000)
        self.timer.timeout.connect(self.tick)
        self.timer.start()
        self.refresh()
        self.refresh_logon()

    def refresh(self):
        text = LOG.read_text(encoding="utf-8") if LOG.exists() else ""
        if text != self.shown:
            self.shown = text
            self.view.setPlainText(text)
            self.view.verticalScrollBar().setValue(self.view.verticalScrollBar().maximum())

    def refresh_logon(self):
        self.logon = win.logon_after_sleep()
        state, color = {True: ("ON", "#e0a030"), False: ("OFF", "#50c070"), None: ("unknown", "#a0a0a8")}[self.logon]
        self.logon_label.setText(f'Logon screen after sleep: <b style="color:{color}">{state}</b>')
        self.logon_btn.setText("Turn on" if self.logon is False else "Turn off")

    def toggle_logon(self):
        on = self.logon is False
        if not win.set_logon_after_sleep(on):
            self.status.setText("Not changed: Windows needs you to click Yes on the administrator prompt.")
            return
        log(f"Asked Windows to turn the logon screen after sleep {'on' if on else 'off'}.")

    def toggle(self):
        if self.wake_at:
            self.stop("Test cancelled.")
            win.delete_task(TASK)
            log("Cancelled.")
            return
        try:
            if win.wake_timers_state() in (0, 2):
                if QMessageBox.question(
                        self, APP_NAME, "Windows is set to ignore wake timers, so the PC can't wake itself.\n\n"
                        "Turn on \"Allow wake timers\" in your power plan (plugged in)?") != QMessageBox.Yes:
                    return
                if not win.enable_wake_timers():
                    raise RuntimeError("Couldn't turn on wake timers. Search Windows for \"Edit power plan\" > "
                                       "Change advanced power settings > Sleep > Allow wake timers.")
                log("Turned on \"Allow wake timers\" in the power plan.")
            # The time counts from when the PC goes to sleep, so the countdown is added on top.
            wake_at = (now() + dt.timedelta(seconds=self.seconds.value() + SLEEP_DELAY)).replace(microsecond=0)
            STATE.unlink(missing_ok=True)
            self.slept0 = win.slept_total()
            save(wake_at=wake_at.isoformat(), slept0=self.slept0)
            win.create_wake_task(TASK, wake_at, Path(__file__).resolve(), "--woke")
        except Exception as e:
            log(f"Couldn't start: {e}")
            QMessageBox.critical(self, APP_NAME, str(e))
            return
        self.wake_at, self.countdown = wake_at, SLEEP_DELAY
        self.start_btn.setText("Cancel")
        self.seconds.setEnabled(False)
        log(f"Test started. Wake-up set for {wake_at:%H:%M:%S}.")
        self.tick()

    def stop(self, message):
        self.wake_at = self.countdown = None
        self.start_btn.setText("Start test")
        self.seconds.setEnabled(True)
        self.status.setText(message)

    def tick(self):
        self.refresh()
        self.refresh_logon()
        if not self.wake_at:
            return
        if self.countdown is not None:
            if self.countdown > 0:
                self.status.setText(f"Going to sleep in {self.countdown}… Don't touch anything until it wakes itself.")
                self.countdown -= 1
                return
            self.countdown = None
            self.status.setText(f"Waiting for {self.wake_at:%H:%M:%S}…")
            log("Going to sleep.")
            if not win.sleep_pc():
                log("Windows refused to sleep.")
                win.delete_task(TASK)
                self.stop("Windows refused to put the PC to sleep.")
                return
            log("PC is awake again.")
            self.status.setText(f"Awake. Don't touch anything, the click happens just after {self.wake_at:%H:%M:%S}.")
            return
        state = load()
        if "message" in state:
            self.stop(("PASSED: " if state["passed"] else "FAILED: ") + state["message"])
            self.refresh()
        elif now() > self.wake_at + dt.timedelta(minutes=2):
            log("FAILED: the PC is awake but the scheduled task never ran.")
            win.delete_task(TASK)
            self.stop("FAILED: Windows never ran the scheduled task.")
        elif not state.get("woke_early") and win.slept_total() - self.slept0 > 5 \
                and now() < self.wake_at - dt.timedelta(seconds=15):
            save(woke_early=True)
            log("The PC woke before the set time.")

    def closeEvent(self, e):
        if self.wake_at:
            win.delete_task(TASK)
            log("Window closed, test cancelled.")
        e.accept()


class WokeWindow(QWidget):
    """Shown after the timed wake. Clicks its own button with the real mouse."""

    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.setWindowFlag(Qt.WindowStaysOnTopHint)
        self.resize(640, 360)
        self.clicked, self.tries = False, 0
        self.state = load()
        self.late = (now() - dt.datetime.fromisoformat(self.state["wake_at"])).total_seconds()
        self.slept = win.slept_total() - self.state["slept0"]
        self.label = QLabel("Awake. Turning the screen on…", alignment=Qt.AlignCenter)
        self.label.setWordWrap(True)
        self.button = QPushButton("Test button")
        self.button.setMinimumHeight(110)
        self.button.setAttribute(Qt.WA_NativeWindow)
        self.button.clicked.connect(self.on_click)
        box = QVBoxLayout(self)
        box.addWidget(self.label)
        box.addWidget(self.button)
        log(f"Task ran. Asleep for {self.slept:.0f}s, started {self.late:.0f}s after the set time.")
        win.keep_awake(True)
        win.wake_screen()
        QTimer.singleShot(6000, self.try_click)  # let the monitor and desktop come back

    def on_click(self):
        self.clicked = True

    def try_click(self):
        if self.clicked or self.tries >= CLICK_TRIES:
            self.finish()
            return
        self.tries += 1
        self.raise_()
        win.wake_screen()
        win.click_window(int(self.button.winId()))
        QTimer.singleShot(1500, self.try_click)

    def finish(self):
        self.state = load()
        passed, message = judge(self.state, self.slept, self.late, self.clicked)
        log(("PASSED: " if passed else "FAILED: ") + message)
        save(passed=passed, message=message)
        self.label.setText(("PASSED\n\n" if passed else "FAILED\n\n") + message)
        self.button.clicked.disconnect()
        self.button.clicked.connect(self.close)
        self.button.setText("Close")
        win.keep_awake(False)

    def closeEvent(self, e):
        win.keep_awake(False)
        e.accept()


def apply_dark_theme(app):
    app.setStyle("Fusion")
    pal = QPalette()
    for role, c in ((QPalette.Window, (40, 40, 45)), (QPalette.WindowText, (225, 225, 230)),
                    (QPalette.Base, (30, 30, 34)), (QPalette.Text, (225, 225, 230)),
                    (QPalette.Button, (55, 55, 62)), (QPalette.ButtonText, (225, 225, 230)),
                    (QPalette.Highlight, (70, 130, 220)), (QPalette.HighlightedText, (255, 255, 255))):
        pal.setColor(role, QColor(*c))
    app.setPalette(pal)
    app.setStyleSheet("QLabel, QPushButton { font-size: 14px; }")


def main():
    app = QApplication(sys.argv)
    apply_dark_theme(app)
    if "--woke" in sys.argv:
        try:
            win.delete_task(TASK)
            window = WokeWindow()
        except Exception as e:
            log(f"FAILED: error after waking: {e!r}")
            raise
    else:
        window = SetupWindow()
    window.show()
    app.exec()


if __name__ == "__main__":
    main()
