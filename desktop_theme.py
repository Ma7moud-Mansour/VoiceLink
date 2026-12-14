"""VoiceLink widgets, palette and data graphics."""
import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QComboBox, QFrame, QLabel, QPushButton, QSizePolicy, QWidget

INK = "#f4f4fb"
MUTED = "#989ab8"
QUIET = "#686a88"
MINT = "#38bdf8"
LILAC = "#c084fc"
AMBER = "#fbbf24"
ROSE = "#fb7185"
BG = "#09090f"
SURFACE = "#121220"
STROKE = "#262642"

STYLE = """
QMainWindow, QDialog { background: #09090f; }
QWidget { color: #f4f4fb; font-size: 14px; }
QWidget#topbar { background: #0d0d1a; border-bottom: 1px solid #262645; }
QFrame#navCapsule { background: #090912; border: 1px solid #252542; border-radius: 14px; }
QWidget#statusbar { background: #0b0b16; border-top: 1px solid #22233d; }
QFrame#panel, QFrame#journeyPanel {
    background: #121220; border: 1px solid #262642; border-radius: 16px;
}
QFrame#journeyPanel { background: #151326; border-color: #322a54; }
QFrame#inset {
    background: #0b0b14; border: 1px solid #212138; border-radius: 12px;
}
QFrame#rule { background: #262642; min-height: 1px; max-height: 1px; border: 0; }
QLabel[look=brand] { font-size: 22px; font-weight: 800; color: #ffffff; }
QLabel[look=title] { font-size: 30px; font-weight: 800; color: #ffffff; }
QLabel[look=heading] { font-size: 19px; font-weight: 700; color: #f0f0ff; }
QLabel[look=subheading] { font-size: 14px; font-weight: 700; color: #e2e4f8; }
QLabel[look=muted] { color: #989ab8; }
QLabel[look=hint] { color: #989ab8; font-size: 12px; }
QLabel[look=error] { color: #fb7185; font-size: 12px; }
QLabel[look=warm] { color: #fbbf24; font-size: 12px; }
QLabel[look=caption] { color: #8c8eb2; font-size: 11px; font-weight: 700; letter-spacing: 0.6px; }
QLabel[look=mono] { color: #c7d2fe; font-family: 'Cascadia Mono', Consolas, monospace; font-size: 12px; }
QLabel[look=number] { font-family: 'Cascadia Mono', Consolas, monospace; font-size: 25px; font-weight: 700; color: #e0f2fe; }
QLabel[look=metric] { font-size: 23px; font-weight: 800; color: #f8fafc; }
QLabel[tone] { border: 1px solid #2f3152; border-radius: 12px; background: #18182b;
    color: #b4b6d4; padding: 3px 11px; font-size: 12px; font-weight: 700; }
QLabel[tone=good] { color: #7dd3fc; background: #0d273a; border-color: #1d5377; }
QLabel[tone=warm] { color: #fde68a; background: #33250c; border-color: #6b4b12; }
QLabel[tone=bad] { color: #fda4af; background: #381423; border-color: #7c2444; }
QLabel[tone=accent] { color: #e9d5ff; background: #2c1646; border-color: #6b21a8; }
QPushButton {
    padding: 0 14px; min-height: 36px; font-size: 13px; font-weight: 650;
    border-radius: 10px; border: 1px solid #2f3152; background: #1a1b2e; color: #eef0ff;
}
QPushButton:hover { background: #242640; border-color: #535687; }
QPushButton:pressed { background: #141524; }
QPushButton:focus { border: 1px solid #38bdf8; }
QPushButton:disabled { background: #131321; border-color: #212238; color: #676985; }
QPushButton[variant=primary] {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #38bdf8, stop:1 #818cf8);
    border: 0; color: #070a14; font-weight: 750;
}
QPushButton[variant=primary]:hover {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #7dd3fc, stop:1 #a5b4fc);
}
QPushButton[variant=primary]:pressed {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #0ea5e9, stop:1 #6366f1);
}
QPushButton[variant=primary]:focus { border: 2px solid #e0f2fe; }
QPushButton[variant=primary]:disabled { background: #1c2238; border: 1px solid #2c3454; color: #717999; }
QPushButton[variant=danger] { color: #fecdd3; background: #3b1525; border-color: #7f1d3d; }
QPushButton[variant=danger]:hover { background: #521c33; border-color: #be123c; }
QPushButton[variant=quiet] { background: transparent; border-color: transparent; color: #a5a8c8; }
QPushButton[variant=quiet]:hover { background: #1c1d33; color: #ffffff; }
QPushButton[variant=quiet]:disabled { background: transparent; color: #5f617d; }
QPushButton[variant=nav] { background: transparent; color: #9ea0c0; text-align: center;
    padding: 0 14px; border: 1px solid transparent; border-radius: 10px; min-height: 36px; font-size: 13px; font-weight: 650; }
QPushButton[variant=nav]:hover { background: #18182e; color: #f4f4fb; }
QPushButton[variant=nav]:checked {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #2a1f52, stop:1 #162e4a);
    color: #ffffff; border: 1px solid #6366f1;
}
QPushButton[variant=nav]:focus { border-color: #818cf8; }
QPushButton[variant=small] { min-height: 28px; font-size: 12px; padding: 0 10px; border-radius: 8px; }
QPushButton::menu-indicator { width: 11px; subcontrol-position: right center; right: 5px; }
QPushButton[hasMenu=true] { padding-right: 20px; }
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox {
    color: #f4f4fb; background: #0a0a13; border: 1px solid #2d2f4d; border-radius: 9px;
    min-height: 35px; padding: 0 10px; selection-background-color: #4f46e5;
}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus { border-color: #818cf8; }
QLineEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled, QComboBox:disabled { color: #676985; }
QSpinBox QLineEdit, QDoubleSpinBox QLineEdit { background: transparent; border: none; padding: 0; min-height: 0; }
QComboBox::drop-down { width: 22px; border: 0; }
QComboBox QAbstractItemView { background: #141426; border: 1px solid #35375c;
    alternate-background-color: #191930; selection-background-color: #3730a3; outline: 0; }
QListWidget, QTableWidget { background: transparent; border: 0; outline: 0; }
QListWidget:focus, QTableWidget:focus { border: 1px solid #6366f1; border-radius: 10px; }
QListWidget::item { border: 0; }
QTableWidget { gridline-color: #21223a; alternate-background-color: #10101e; }
QTableWidget::item { padding: 6px; }
QTableWidget::item:selected { background: #261e4a; color: #ffffff; }
QHeaderView::section { background: #16162a; color: #9ea0c2; padding: 8px;
    font-size: 12px; font-weight: 700; border: 0; border-bottom: 1px solid #2a2c4a; }
QScrollArea { border: 0; background: transparent; }
QScrollBar:vertical { background: transparent; width: 8px; margin: 1px; }
QScrollBar::handle:vertical { background: #343659; border-radius: 4px; min-height: 24px; }
QScrollBar::handle:vertical:hover { background: #5a5d94; }
QScrollBar::add-line, QScrollBar::sub-line { height: 0; width: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
QMenu { background: #151528; border: 1px solid #35375c; border-radius: 9px; padding: 4px; }
QMenu::item { padding: 8px 17px; border-radius: 6px; }
QMenu::item:selected { background: #2d2559; }
QToolTip { background: #1e1e38; color: #f4f4fb; border: 1px solid #4c4f82; padding: 6px; border-radius: 6px; }
"""


def variant(widget, name, value):
    if widget.property(name) != value:
        widget.setProperty(name, value)
        widget.style().unpolish(widget)
        widget.style().polish(widget)
        widget.update()


def label(text="", look="", wrap=False):
    widget = QLabel(text)
    if look:
        widget.setProperty("look", look)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setWordWrap(wrap)
    return widget


def panel(kind="panel"):
    frame = QFrame()
    frame.setObjectName(kind)
    return frame


def badge(text, tone="neutral"):
    result = label(text)
    result.setProperty("tone", tone)
    result.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
    return result


def set_badge(widget, text, tone="neutral"):
    widget.setText(text)
    variant(widget, "tone", tone)


def action(text, style="secondary", symbol=None):
    button = QPushButton(text)
    button.setProperty("variant", style)
    if symbol:
        button.setIcon(icon(symbol, "#070a14" if style == "primary" else MUTED))
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    return button


def duration(seconds):
    minutes, remainder = divmod(max(0, int(seconds)), 60)
    return f"{minutes}:{remainder:02}"


def icon(name, color=MINT, size=18):
    pixmap = QPixmap(size * 2, size * 2)
    pixmap.setDevicePixelRatio(2)
    pixmap.fill(Qt.GlobalColor.transparent)
    p = QPainter(pixmap)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.scale(size / 24, size / 24)
    p.setPen(QPen(QColor(color), 1.65, Qt.PenStyle.SolidLine,
                  Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))

    def path(*points):
        line = QPainterPath(QPointF(*points[0]))
        for point in points[1:]:
            line.lineTo(*point)
        p.drawPath(line)

    if name == "brand":
        p.setPen(Qt.PenStyle.NoPen)
        grad = QLinearGradient(0, 0, 24, 24)
        grad.setColorAt(0, QColor("#38bdf8"))
        grad.setColorAt(1, QColor("#a855f7"))
        p.setBrush(grad)
        p.drawRoundedRect(QRectF(0, 0, 24, 24), 7, 7)
        p.setPen(QPen(QColor("#ffffff"), 1.9, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        for x, height in zip((5.5, 8.75, 12, 15.25, 18.5), (3.5, 8, 13, 9.5, 5)):
            p.drawLine(QPointF(x, 12 - height / 2), QPointF(x, 12 + height / 2))
    elif name == "wave":
        path((2, 12), (5.5, 12), (8.5, 6), (11.5, 18), (15, 8), (18, 12), (22, 12))
    elif name == "relay":
        p.drawRoundedRect(QRectF(3, 4, 18, 6), 2, 2)
        p.drawRoundedRect(QRectF(3, 14, 18, 6), 2, 2)
        for y in (7, 17):
            p.drawPoint(QPointF(7, y))
            path((12, y), (17, y))
    elif name == "lab":
        path((9, 4), (15, 4))
        path((10, 4), (10, 10), (4, 19), (6, 21), (18, 21), (20, 19), (14, 10), (14, 4))
        path((8, 15), (16, 15))
    elif name == "folder":
        path((3, 19), (3, 6), (9, 6), (11, 9), (21, 9), (21, 19), (3, 19))
    elif name == "record":
        p.drawEllipse(QRectF(5, 5, 14, 14))
        p.setBrush(QColor(color))
        p.drawEllipse(QRectF(9, 9, 6, 6))
    elif name == "mic":
        p.drawRoundedRect(QRectF(9, 3.5, 6, 10.5), 3, 3)
        p.drawArc(QRectF(6, 7.5, 12, 10), 180 * 16, 180 * 16)
        path((12, 17.5), (12, 20.5))
        path((8.5, 20.5), (15.5, 20.5))
    elif name == "play":
        path((8, 5), (19, 12), (8, 19), (8, 5))
    elif name == "stop":
        p.drawRoundedRect(QRectF(6, 6, 12, 12), 1.2, 1.2)
    elif name == "send":
        path((5, 19), (19, 5), (19, 14))
        path((10, 5), (19, 5))
    elif name == "shield":
        path((12, 3), (20, 6), (19, 14), (16, 18), (12, 21), (8, 18),
             (5, 14), (4, 6), (12, 3))
        path((8.5, 12), (11, 14.5), (15.5, 9.5))
    elif name == "link":
        path((9, 13), (14, 8))
        path((11, 7), (15, 3), (19, 3), (21, 5), (21, 9), (17, 13))
        path((13, 17), (9, 21), (5, 21), (3, 19), (3, 15), (7, 11))
    elif name == "export":
        path((12, 3), (12, 15), (8, 11))
        path((12, 15), (16, 11))
        path((4, 15), (4, 20), (20, 20), (20, 15))
    elif name == "note":
        p.drawRoundedRect(QRectF(4, 5, 16, 12), 3, 3)
        path((8, 17), (8, 20), (12, 17))
        path((7, 11), (9, 11), (10.5, 8.5), (13, 13.5), (14.5, 11), (17, 11))
    elif name == "wifi":
        p.drawArc(QRectF(2.5, 5.5, 19, 19), 40 * 16, 100 * 16)
        p.drawArc(QRectF(6, 9, 12, 12), 40 * 16, 100 * 16)
        p.drawArc(QRectF(9.5, 12.5, 5, 5), 40 * 16, 100 * 16)
        p.setBrush(QColor(color))
        p.drawEllipse(QRectF(10.8, 17.5, 2.4, 2.4))
    p.end()
    return QIcon(pixmap)


class ComboBox(QComboBox):
    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        # Use the same chevron on Windows and Linux even with native dark palettes.
        x, y = self.width() - 13, self.height() / 2
        painter.fillRect(QRectF(x - 6, y - 4, 12, 10), QColor("#0a0a13"))
        painter.setPen(QPen(QColor(MUTED if self.isEnabled() else QUIET), 1.35,
                            Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawLine(QPointF(x - 3, y - 1), QPointF(x, y + 2))
        painter.drawLine(QPointF(x, y + 2), QPointF(x + 3, y - 1))
        painter.end()


class Waveform(QWidget):
    def __init__(self):
        super().__init__()
        self.setMinimumHeight(112)
        self.setAccessibleName("Audio waveform")
        self.peaks = ()
        self.progress = None
        self.recording = False

    def set_audio(self, peaks, progress=None, recording=False):
        self.peaks = peaks
        self.progress = progress
        self.recording = recording
        self.update()

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        canvas = QRectF(self.rect()).adjusted(.5, .5, -.5, -.5)
        gradient = QLinearGradient(canvas.topLeft(), canvas.bottomRight())
        gradient.setColorAt(0, QColor("#171330"))
        gradient.setColorAt(1, QColor("#0a0b16"))
        p.setPen(QPen(QColor("#2f2a54"), 1))
        p.setBrush(gradient)
        p.drawRoundedRect(canvas, 12, 12)
        plot = canvas.adjusted(15, 12, -15, -12)
        mid = plot.center().y()
        p.setPen(QPen(QColor("#221f3d"), 1))
        for column in range(13):
            x = plot.left() + column * plot.width() / 12
            p.drawLine(QPointF(x, plot.top()), QPointF(x, plot.bottom()))
        for fraction in (0, .25, .5, .75, 1):
            y = plot.top() + fraction * plot.height()
            p.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
        color = ROSE if self.recording else MINT
        if self.peaks:
            step = plot.width() / len(self.peaks)
            for i, level in enumerate(self.peaks):
                amplitude = max(1.2, math.sqrt(level) * plot.height() * .46)
                x = plot.left() + (i + .5) * step
                tint = "#3f3d66" if self.progress is not None and i / len(self.peaks) > self.progress else color
                p.setPen(QPen(QColor(tint), max(1.55, min(3, step * .49)),
                              Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                p.drawLine(QPointF(x, mid - amplitude), QPointF(x, mid + amplitude))
        else:
            p.setPen(QPen(QColor("#4f4685"), 1.2))
            p.drawLine(QPointF(plot.left(), mid), QPointF(plot.right(), mid))
        if self.progress is not None:
            x = plot.left() + self.progress * plot.width()
            p.setPen(QPen(QColor("#e0f2fe"), 1.4))
            p.drawLine(QPointF(x, plot.top()), QPointF(x, plot.bottom()))
        p.end()


class Route(QWidget):
    """Shows the selected note's direction, or the lab's three roles."""
    def __init__(self, big=False):
        super().__init__()
        self.big = big
        self.setMinimumHeight(123 if big else 86)
        self.sender = "A"
        self.status = "idle"
        self.bilateral = False
        self.set_route()

    def set_route(self, sender="A", status="idle", bilateral=False):
        self.sender = sender
        self.status = status
        self.bilateral = bilateral
        receiver = "B" if sender == "A" else "A"
        description = f"Endpoint {sender}, keyless relay M, endpoint {receiver}"
        if bilateral:
            description += ", both directions"
        self.setAccessibleName(description)
        self.update()

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w = self.width()
        h = self.height()
        cy = h * (.42 if self.big else .39)
        radius = 24 if self.big else 17
        centers = (w * .165, w * .5, w * .835)
        receiver = "B" if self.sender == "A" else "A"
        note_color = {"good": MINT, "warm": AMBER, "bad": ROSE}.get(self.status, QUIET)
        for left, right in zip(centers, centers[1:]):
            x1, x2 = left + radius + 8, right - radius - 8
            midpoint = (x1 + x2) / 2
            lanes = ((cy - 4, 1), (cy + 4, -1)) if self.bilateral else ((cy, 1),)
            for y, direction in lanes:
                p.setPen(QPen(QColor(note_color), 1.3, Qt.PenStyle.DotLine))
                p.drawLine(QPointF(x1, y), QPointF(x2, y))
                p.setPen(QPen(QColor(note_color), 1.45))
                arrow = QPointF(midpoint + direction * 2, y)
                p.drawLine(QPointF(midpoint - direction * 3, y - 3), arrow)
                p.drawLine(arrow, QPointF(midpoint - direction * 3, y + 3))
        for index, (center, role) in enumerate(zip(centers, (self.sender, "M", receiver))):
            tint = LILAC if index == 1 else note_color
            fill = "#271745" if index == 1 else "#0e293d" if self.status == "good" else "#16162b"
            p.setBrush(QColor(fill))
            p.setPen(QPen(QColor(tint), 1.3))
            rect = QRectF(center - radius, cy - radius, radius * 2, radius * 2)
            p.drawRoundedRect(rect, 14 if self.big else 10, 14 if self.big else 10)
            p.setPen(QColor(tint))
            p.setFont(QFont("Consolas", 16 if self.big else 11, QFont.Weight.DemiBold))
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, role)
            p.setPen(QColor(MUTED))
            p.setFont(QFont("Segoe UI", 10 if self.big else 8))
            below = QRectF(center - 56, cy + radius + 5, 112, 21)
            p.drawText(below, Qt.AlignmentFlag.AlignCenter, "Keyless relay" if index == 1 else f"Endpoint {role}")
        p.end()
