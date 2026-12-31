"""The look: YouTube-like dark colours, fonts, icons and the logo (our own, not YouTube's)."""
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor, QFont, QFontDatabase, QIcon, QLinearGradient, QPainter, QPainterPath, QPalette, QPixmap, QPolygonF,
)

BG, RAISED, CHIP, HOVER = "#0f0f0f", "#181818", "#272727", "#3f3f3f"
LINE, TEXT, DIM = "#303030", "#f1f1f1", "#aaaaaa"
RED, BLUE, GREEN, AMBER = "#ff2d46", "#3ea6ff", "#2ba640", "#e0a030"

# Characters in Windows' own icon font
ICONS = {
    "menu": 0xE700, "search": 0xE721, "home": 0xE80F, "upload": 0xE898, "schedule": 0xE787, "history": 0xE81C,
    "playlist": 0xE8FD, "power": 0xE7E8, "settings": 0xE713, "folder": 0xE8B7, "refresh": 0xE72C, "link": 0xE71B,
    "copy": 0xE8C8, "open": 0xE8A7, "video": 0xE714, "add": 0xE710, "person": 0xE77B, "moon": 0xE708, "lock": 0xE72E,
    "check": 0xE73E, "down": 0xE70D, "summary": 0xE9D2, "log": 0xE8A5,
}

QSS = f"""
* {{ font-family: "Roboto", "Segoe UI"; font-size: 14px; color: {TEXT}; }}
QWidget#root, QWidget#page, QScrollArea, QDialog, QMessageBox {{ background: {BG}; border: none; }}
QLabel {{ background: transparent; }}
QLabel:disabled, QLabel#dim:disabled {{ color: #5c5c5c; }}
QLabel#h1 {{ font-size: 24px; font-weight: 700; }}
QLabel#h2 {{ font-size: 16px; font-weight: 600; }}
QLabel#dim {{ color: {DIM}; font-size: 13px; }}
QLabel#cardTitle {{ font-weight: 600; }}
QLabel#badge {{ background: {CHIP}; color: {DIM}; border-radius: 10px; padding: 2px 10px; font-size: 12px; }}
QLabel#soon {{ background: #3a2c0c; color: #ffc861; border-radius: 10px; padding: 2px 10px; font-size: 12px; }}
QFrame#panel {{ background: {RAISED}; border: 1px solid {LINE}; border-radius: 12px; }}
QFrame#line {{ background: {LINE}; border: none; }}
QFrame#drop {{ background: {RAISED}; border: 2px dashed {HOVER}; border-radius: 12px; }}
QFrame#drop[over="true"] {{ border-color: {BLUE}; background: #14202b; }}

QPushButton {{ background: {CHIP}; border: none; border-radius: 18px; padding: 0 16px; min-height: 36px;
               font-weight: 600; }}
QPushButton:hover {{ background: {HOVER}; }}
QPushButton:pressed {{ background: #535353; }}
QPushButton:focus {{ outline: none; border: 1px solid {BLUE}; }}
QPushButton:disabled {{ background: #1d1d1d; color: #6a6a6a; }}
QPushButton#primary {{ background: {TEXT}; color: {BG}; }}
QPushButton#primary:hover {{ background: #d9d9d9; }}
QPushButton#primary:disabled {{ background: #1d1d1d; color: #6a6a6a; }}
QPushButton#round {{ background: transparent; border-radius: 20px; padding: 0; min-width: 40px; max-width: 40px;
                     min-height: 40px; max-height: 40px; }}
QPushButton#round:hover {{ background: {CHIP}; }}
QPushButton#link {{ background: transparent; color: {BLUE}; padding: 0 12px; }}
QPushButton#link:hover {{ background: #14283a; }}
QPushButton#chip {{ border-radius: 8px; padding: 0 12px; min-height: 32px; font-weight: 500; }}
QPushButton#chip:checked {{ background: {TEXT}; color: {BG}; }}
QPushButton#nav {{ background: transparent; border-radius: 10px; text-align: left; padding: 0 12px; min-height: 40px;
                   font-weight: 400; }}
QPushButton#nav:hover {{ background: {CHIP}; }}
QPushButton#nav:checked {{ background: {CHIP}; font-weight: 600; }}

QLineEdit, QPlainTextEdit, QComboBox, QSpinBox, QTimeEdit {{ background: #121212; border: 1px solid {LINE};
    border-radius: 8px; padding: 0 12px; min-height: 36px; selection-background-color: {BLUE}; }}
QPlainTextEdit {{ padding: 8px; }}
QTextEdit#log {{ background: {RAISED}; border: 1px solid {LINE}; border-radius: 12px; padding: 12px; }}
QLineEdit:focus, QPlainTextEdit:focus, QComboBox:focus, QSpinBox:focus, QTimeEdit:focus {{ border-color: {BLUE}; }}
QLineEdit:disabled, QPlainTextEdit:disabled, QComboBox:disabled, QTimeEdit:disabled {{ color: #6a6a6a; }}
QLineEdit#search {{ border-radius: 19px; padding-left: 18px; }}
QComboBox::drop-down {{ border: none; width: 28px; }}
QComboBox QAbstractItemView {{ background: {CHIP}; border: 1px solid {HOVER}; selection-background-color: {HOVER};
                               outline: none; padding: 4px; }}
QProgressBar {{ background: {HOVER}; border: none; border-radius: 2px; max-height: 4px; min-height: 4px; }}
QProgressBar::chunk {{ background: {RED}; border-radius: 2px; }}
QScrollBar:vertical {{ background: transparent; width: 12px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {HOVER}; border-radius: 4px; min-height: 40px; }}
QScrollBar::handle:vertical:hover {{ background: #717171; }}
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{ background: none; height: 0; }}
QToolTip {{ background: {HOVER}; color: {TEXT}; border: none; padding: 6px; }}
"""


def icon_font(size):
    families = QFontDatabase.families()
    font = QFont("Segoe Fluent Icons" if "Segoe Fluent Icons" in families else "Segoe MDL2 Assets")
    font.setPixelSize(size)
    return font


def icon(name, color=TEXT, size=20):
    """A Windows icon as a QIcon, drawn at 2x so it stays sharp when the screen is scaled."""
    picture = QPixmap(size * 2, size * 2)
    picture.fill(Qt.transparent)
    p = QPainter(picture)
    p.setFont(icon_font(size * 2))
    p.setPen(QColor(color))
    p.drawText(picture.rect(), Qt.AlignCenter, chr(ICONS[name]))
    p.end()
    picture.setDevicePixelRatio(2)
    return QIcon(picture)


def logo(size=28):
    """A crescent moon with an upload arrow on a rounded square."""
    s = size * 4
    picture = QPixmap(s, s)
    picture.fill(Qt.transparent)
    p = QPainter(picture)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    shade = QLinearGradient(0, 0, s, s)
    shade.setColorAt(0, QColor("#ff4d5e"))
    shade.setColorAt(1, QColor("#a3123f"))
    p.setBrush(shade)
    p.drawRoundedRect(QRectF(0, 0, s, s), s * .28, s * .28)
    moon, bite = QPainterPath(), QPainterPath()
    moon.addEllipse(QRectF(s * .16, s * .16, s * .68, s * .68))
    bite.addEllipse(QRectF(s * .36, s * .08, s * .60, s * .60))
    p.setBrush(QColor("white"))
    p.drawPath(moon.subtracted(bite))
    p.drawPolygon(QPolygonF([QPointF(s * .66, s * .20), QPointF(s * .82, s * .39), QPointF(s * .50, s * .39)]))
    p.drawRect(QRectF(s * .61, s * .37, s * .10, s * .19))
    p.end()
    picture.setDevicePixelRatio(4)
    return picture


def apply(app):
    app.setStyle("Fusion")
    pal = QPalette()
    for role, c in ((QPalette.Window, BG), (QPalette.WindowText, TEXT), (QPalette.Base, "#121212"),
                    (QPalette.Text, TEXT), (QPalette.Button, CHIP), (QPalette.ButtonText, TEXT),
                    (QPalette.Highlight, BLUE), (QPalette.HighlightedText, BG), (QPalette.PlaceholderText, "#888888")):
        pal.setColor(role, QColor(c))
    app.setPalette(pal)
    app.setStyleSheet(QSS)
    app.setWindowIcon(QIcon(logo(64)))
