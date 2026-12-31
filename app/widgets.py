"""Building blocks for the window: video cards, the card grid, switches, setting rows."""
from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (
    QAbstractButton, QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QScrollArea, QSizePolicy, QTimeEdit,
    QVBoxLayout, QWidget,
)

import theme


def label(text="", name="", wrap=False):
    w = QLabel(text)
    w.setObjectName(name)
    w.setWordWrap(wrap)
    return w


def button(text, slot, name="", icon="", tip=""):
    b = QPushButton(f"  {text}" if icon and text and name != "nav" else text)
    b.setFocusPolicy(Qt.TabFocus)  # a click shouldn't leave the focus ring behind
    b.setObjectName(name)
    b.setCursor(Qt.PointingHandCursor)
    b.setToolTip(tip)
    if icon:
        b.setIcon(theme.icon(icon, theme.BG if name == "primary" else theme.BLUE if name == "link" else theme.TEXT))
        b.setIconSize(QSize(18, 18))
    b.clicked.connect(lambda _checked=False: slot())
    return b


def line():
    f = QFrame()
    f.setObjectName("line")
    f.setFixedHeight(1)
    return f


def panel(*items, spacing=12):
    """A rounded box holding widgets and layouts, top to bottom."""
    f = QFrame()
    f.setObjectName("panel")
    box = QVBoxLayout(f)
    box.setContentsMargins(20, 16, 20, 16)
    box.setSpacing(spacing)
    for item in items:
        box.addWidget(item) if isinstance(item, QWidget) else box.addLayout(item)
    return f


def row(*items, stretch=None):
    """Widgets side by side; None adds a gap that takes the spare room."""
    r = QHBoxLayout()
    r.setSpacing(12)
    for i, item in enumerate(items):
        if item is None:
            r.addStretch()
        else:
            r.addWidget(item, 1 if i == stretch else 0,
                        Qt.AlignVCenter if item.objectName() in ("soon", "badge") else Qt.Alignment())
    return r


def setting(title, hint, control):
    """A line of settings: what it is on the left, the control on the right."""
    w = QWidget()
    r = QHBoxLayout(w)
    r.setContentsMargins(0, 4, 0, 4)
    r.setSpacing(24)
    text = QVBoxLayout()
    text.setSpacing(2)
    text.addWidget(label(title))
    if hint:
        text.addWidget(label(hint, "dim", wrap=True))
    r.addLayout(text, 1)
    r.addWidget(control, 0, Qt.AlignVCenter)
    return w


def scroll_page():
    """-> (page, layout): a page that scrolls, with its content kept to a readable margin"""
    area, inside = QScrollArea(), QWidget()
    inside.setObjectName("page")
    area.setWidgetResizable(True)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    area.setWidget(inside)
    box = QVBoxLayout(inside)
    box.setContentsMargins(24, 20, 24, 24)
    box.setSpacing(16)
    return area, box


class Switch(QAbstractButton):
    def __init__(self, on=False):
        super().__init__()
        self.setCheckable(True)
        self.setChecked(on)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(40, 24)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#2a2a2a" if not self.isEnabled() else "#1f5b8d" if self.isChecked() else "#4a4a4a"))
        p.drawRoundedRect(QRectF(2, 5, 36, 14), 7, 7)
        p.setBrush(QColor("#5c5c5c" if not self.isEnabled() else theme.BLUE if self.isChecked() else "#bdbdbd"))
        p.drawEllipse(QRectF(19 if self.isChecked() else 1, 2, 20, 20))


class Dropdown(QComboBox):
    """A combo box with an arrow (style sheets can only draw one from a picture file)."""

    def paintEvent(self, e):
        super().paintEvent(e)
        p = QPainter(self)
        p.setFont(theme.icon_font(12))
        p.setPen(QColor(theme.DIM))
        p.drawText(self.rect().adjusted(0, 0, -12, 0), Qt.AlignRight | Qt.AlignVCenter, chr(theme.ICONS["down"]))

    def wheelEvent(self, e):  # scrolling the page shouldn't change a setting
        e.ignore()


class TimeBox(QTimeEdit):
    """A time as HH:mm. Typing over the whole time starts again from the hours (Qt ignores the keys)."""

    def __init__(self, time):
        super().__init__(time)
        self.setDisplayFormat("HH:mm")
        self.setButtonSymbols(QTimeEdit.NoButtons)
        self.setFixedWidth(90)

    def keyPressEvent(self, e):
        if e.text().isdigit() and ":" in self.lineEdit().selectedText():
            self.setSelectedSection(QTimeEdit.HourSection)
        super().keyPressEvent(e)


class Thumb(QWidget):
    """A 16:9 picture with rounded corners, and the length in the corner like YouTube's."""

    def __init__(self):
        super().__init__()
        self.picture, self.badge, self.progress = QPixmap(), "", None  # progress: 0 to 1, None = no bar
        self.mark = ""  # shown in a blue corner, with a blue frame: the picture is picked
        policy = QSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)
        self.setMinimumSize(160, 90)

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, w):
        return w * 9 // 16

    def sizeHint(self):
        return QSize(320, 180)

    def set_progress(self, progress):
        self.progress = progress
        self.update()

    def set_mark(self, text):
        if text != self.mark:
            self.mark = text
            self.update()

    def set(self, picture=None, badge=None):
        if picture is not None:
            self.picture = picture
        if badge is not None:
            self.badge = badge
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        w, h = self.width(), self.width() * 9 / 16
        area = QRectF(0, max(0, (self.height() - h) / 2), w, h)
        clip = QPainterPath()
        clip.addRoundedRect(area, 12, 12)
        p.setClipPath(clip)
        p.fillRect(area, QColor(theme.CHIP))
        if self.picture.isNull():
            p.setPen(QColor("#5a5a5a"))
            p.setFont(theme.icon_font(36))
            p.drawText(area, Qt.AlignCenter, chr(theme.ICONS["video"]))
        else:
            size = self.picture.size().scaled(area.size().toSize(), Qt.KeepAspectRatio)
            p.fillRect(area, QColor("black"))
            p.drawPixmap(QRectF(area.center().x() - size.width() / 2, area.center().y() - size.height() / 2,
                                size.width(), size.height()), self.picture, QRectF(self.picture.rect()))
        if self.badge:
            font = QFont("Segoe UI")
            font.setPixelSize(12)
            font.setBold(True)
            bw = QFontMetrics(font).horizontalAdvance(self.badge) + 10
            box = QRectF(area.right() - bw - 8, area.bottom() - 28, bw, 20)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(0, 0, 0, 205))
            p.drawRoundedRect(box, 4, 4)
            p.setPen(QColor("white"))
            p.setFont(font)
            p.drawText(box, Qt.AlignCenter, self.badge)
        if self.mark:
            p.setPen(QPen(QColor(theme.BLUE), 8))  # half of it is cut off by the rounded corners
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(area, 12, 12)
            font = QFont("Segoe UI")
            font.setPixelSize(15)
            font.setBold(True)
            box = QRectF(area.left(), area.top(), QFontMetrics(font).horizontalAdvance(self.mark) + 24, 30)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(theme.BLUE))
            p.drawRoundedRect(box, 6, 6)
            p.setPen(QColor(theme.BG))
            p.setFont(font)
            p.drawText(box, Qt.AlignCenter, self.mark)
        if self.progress is not None:
            bar = QRectF(area.left(), area.bottom() - 5, area.width(), 5)
            p.fillRect(bar, QColor(255, 255, 255, 90))
            bar.setWidth(area.width() * min(1, max(0, self.progress)))
            p.fillRect(bar, QColor(theme.RED))


class Card(QWidget):
    """A video: picture, title (two lines at most) and a line or two of details."""
    clicked = Signal()

    def __init__(self, title, details, tip="", state="", controls=()):
        super().__init__()
        self.title, self.about, self.resolution, self.state = title, details, "", state
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(tip or title)
        self.thumb = Thumb()
        self.name = label("", "cardTitle", wrap=True)
        self.name.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.details = label("", "dim", wrap=True)
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 8)
        box.setSpacing(6)
        box.addWidget(self.thumb)
        box.addWidget(self.name)
        box.addWidget(self.details)
        if controls:
            box.addLayout(row(*controls, None))
        self.show_details()

    def show_details(self):
        first = f"{self.resolution}  ·  {self.about}" if self.resolution else self.about
        self.details.setText(first + (f"\n{self.state}" if self.state else ""))
        self.words = f"{self.title} {self.details.text()}".lower()  # what search looks through

    def set_resolution(self, text):
        self.resolution = text
        self.show_details()

    def set_state(self, text, progress=None):
        self.state = text
        self.thumb.set_progress(progress)
        self.show_details()

    def set_width(self, w):
        self.setFixedWidth(w)
        self.thumb.setFixedHeight(w * 9 // 16)
        metrics = QFontMetrics(self.name.font())
        lines, rest = [], self.title
        while rest and len(lines) < 2:  # file names often have no spaces, so break anywhere
            n = next((i for i in range(len(rest), 0, -1) if metrics.horizontalAdvance(rest[:i]) <= w - 8), 1)
            if n < len(rest) and " " in rest[:n].strip():
                n = rest[:n].rstrip().rfind(" ") + 1 or n
            lines.append(rest[:n])
            rest = rest[n:].lstrip()
        if rest:
            lines[-1] = metrics.elidedText(lines[-1] + rest, Qt.ElideRight, w - 8)
        self.name.setTextFormat(Qt.PlainText)
        self.name.setText("\n".join(lines))
        self.name.setFixedHeight(metrics.lineSpacing() * max(1, len(lines)) + 4)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton and self.rect().contains(e.position().toPoint()):
            self.clicked.emit()


class ListRow(QWidget):
    """A video on one line: number, small picture, title and details."""
    clicked = Signal()

    def __init__(self, number, title, details, controls=()):
        super().__init__()
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("Click to upload it now")
        self.thumb = Thumb()
        self.thumb.setFixedSize(160, 90)
        name = label(title, "cardTitle", wrap=True)
        name.setTextFormat(Qt.PlainText)
        text = QVBoxLayout()
        text.setSpacing(2)
        text.addStretch()
        text.addWidget(name)
        self.about, self.details = details, label(details, "dim", wrap=True)
        text.addWidget(self.details)
        text.addStretch()
        r = QHBoxLayout(self)
        r.setContentsMargins(0, 0, 0, 0)
        r.setSpacing(16)
        position = label(str(number), "dim")
        position.setMinimumWidth(24)
        r.addWidget(position)
        r.addWidget(self.thumb)
        r.addLayout(text, 1)
        for b in controls:
            r.addWidget(b, 0, Qt.AlignVCenter)

    def set_resolution(self, text):
        self.details.setText(f"{text}  ·  {self.about}" if text else self.about)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton and self.rect().contains(e.position().toPoint()):
            self.clicked.emit()


class CardGrid(QWidget):
    """Cards in as many equal columns as fit."""
    GAP, CARD = 16, 270

    def __init__(self):
        super().__init__()
        self.cards, self.search, self.columns = [], "", 0
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setHorizontalSpacing(self.GAP)
        self.grid.setVerticalSpacing(20)
        self.setMinimumWidth(self.CARD)

    def set_cards(self, cards):
        for c in self.cards:
            self.grid.removeWidget(c)
            c.hide()
            c.deleteLater()
        self.cards = cards
        self.arrange()

    def filter(self, text):
        self.search = text.lower()
        self.arrange()

    def shown(self):
        return [c for c in self.cards if self.search in c.words]

    def arrange(self):
        for c in self.cards:
            self.grid.removeWidget(c)
        for i in range(self.columns + 1):
            self.grid.setColumnStretch(i, 0)
        self.columns = max(1, (self.width() + self.GAP) // (self.CARD + self.GAP))
        width = (self.width() - self.GAP * (self.columns - 1)) // self.columns
        shown = self.shown()
        for c in self.cards:
            c.setParent(self)  # first: showing a card without a parent opens it as a window of its own
            c.setVisible(c in shown)
        for i, c in enumerate(shown):
            c.set_width(max(160, width))
            self.grid.addWidget(c, i // self.columns, i % self.columns, Qt.AlignTop | Qt.AlignLeft)
        self.grid.setColumnStretch(self.columns, 1)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if e.oldSize().width() != e.size().width():
            self.arrange()


class DropArea(QFrame):
    """Drop a video here, or click the button."""
    dropped = Signal(str)

    def __init__(self, choose):
        super().__init__()
        self.setObjectName("drop")
        self.setAcceptDrops(True)
        self.setMinimumHeight(260)
        picture = QLabel(alignment=Qt.AlignCenter)
        picture.setPixmap(theme.icon("upload", theme.DIM, 48).pixmap(48, 48))
        self.text = label("Drag and drop a video to upload", "h2")
        hint = label("It uploads as unlisted. Videos from your Queue folder move to Done afterwards; others stay where "
                     "they are.", "dim")
        box = QVBoxLayout(self)
        box.setSpacing(10)
        box.addStretch()
        for w in (picture, self.text, hint):
            box.addWidget(w, 0, Qt.AlignCenter)
        box.addSpacing(8)
        box.addWidget(button("Select file", choose, "primary"), 0, Qt.AlignCenter)
        box.addStretch()

    def _over(self, on):
        self.setProperty("over", on)
        self.style().unpolish(self)
        self.style().polish(self)

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls() and e.mimeData().urls()[0].isLocalFile():
            e.acceptProposedAction()
            self._over(True)

    def dragLeaveEvent(self, _):
        self._over(False)

    def dropEvent(self, e):
        self._over(False)
        self.dropped.emit(e.mimeData().urls()[0].toLocalFile())
