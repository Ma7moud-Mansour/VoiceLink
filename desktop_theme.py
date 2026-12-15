"""VoiceLink widgets, palette and data graphics."""
import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QComboBox, QFrame, QLabel, QPushButton, QSizePolicy, QWidget

INK = "#111827"
MUTED = "#5b6478"
QUIET = "#8b95a9"
MINT = "#2563eb"
LILAC = "#7c3aed"
AMBER = "#d97706"
ROSE = "#e11d48"
BG = "#f3f4f8"
SURFACE = "#ffffff"
STROKE = "#dce1ec"

STYLE = """
QMainWindow, QDialog { background: #f3f4f8; }
QWidget { color: #111827; font-size: 13px; }
QWidget#topbar { background: #ffffff; border-bottom: 1px solid #dfe4ef; }
QWidget#dockWrap { background: transparent; }
QFrame#dockCapsule {
    background: #ffffff; border: 1px solid #d5dce9; border-radius: 18px;
}
QFrame#panel, QFrame#journeyPanel {
    background: #ffffff; border: 1px solid #dfe4ef; border-radius: 10px;
}
QFrame#journeyPanel { background: #fafbff; border-color: #d6dcf0; }
QFrame#inset {
    background: #f6f8fc; border: 1px solid #e2e7f2; border-radius: 8px;
}
QFrame#rule { background: #e2e7f2; min-height: 1px; max-height: 1px; border: 0; }
QLabel[look=brand] { font-size: 18px; font-weight: 800; color: #0f172a; }
QLabel[look=title] { font-size: 22px; font-weight: 800; color: #0f172a; }
QLabel[look=heading] { font-size: 16px; font-weight: 700; color: #111827; }
QLabel[look=subheading] { font-size: 13px; font-weight: 700; color: #1f2937; }
QLabel[look=muted] { color: #5b6478; }
QLabel[look=hint] { color: #64748b; font-size: 12px; }
QLabel[look=error] { color: #dc2626; font-size: 12px; font-weight: 600; }
QLabel[look=warm] { color: #b45309; font-size: 12px; font-weight: 600; }
QLabel[look=caption] { color: #64748b; font-size: 10px; font-weight: 700; letter-spacing: 0.7px; }
QLabel[look=mono] { color: #1e293b; font-family: 'Cascadia Mono', Consolas, monospace; font-size: 12px; }
QLabel[look=number] { font-family: 'Cascadia Mono', Consolas, monospace; font-size: 22px; font-weight: 700; color: #1d4ed8; }
QLabel[look=metric] { font-size: 20px; font-weight: 800; color: #0f172a; }
QLabel[tone] { border: 1px solid #d7deeb; border-radius: 10px; background: #f1f5f9;
    color: #475569; padding: 3px 10px; font-size: 11px; font-weight: 700; }
QLabel[tone=good] { color: #047857; background: #ecfdf5; border-color: #a7f3d0; }
QLabel[tone=warm] { color: #b45309; background: #fffbeb; border-color: #fde68a; }
QLabel[tone=bad] { color: #be123c; background: #fff1f2; border-color: #fecdd3; }
QLabel[tone=accent] { color: #6d28d9; background: #f5f3ff; border-color: #ddd6fe; }
QPushButton {
    padding: 0 13px; min-height: 34px; font-size: 13px; font-weight: 600;
    border-radius: 7px; border: 1px solid #d1d8e6; background: #ffffff; color: #1e293b;
}
QPushButton:hover { background: #f8fafc; border-color: #94a3b8; }
QPushButton:pressed { background: #eef2f7; }
QPushButton:focus { border: 1px solid #2563eb; }
QPushButton:disabled { background: #f8fafc; border-color: #e2e8f0; color: #94a3b8; }
QPushButton[variant=primary] {
    background: #2563eb; border: 1px solid #1d4ed8; color: #ffffff; font-weight: 700;
}
QPushButton[variant=primary]:hover { background: #1d4ed8; border-color: #1e40af; }
QPushButton[variant=primary]:pressed { background: #1e40af; }
QPushButton[variant=primary]:focus { border: 2px solid #93c5fd; }
QPushButton[variant=primary]:disabled { background: #bfdbfe; border-color: #bfdbfe; color: #ffffff; }
QPushButton[variant=danger] { color: #be123c; background: #fff1f2; border-color: #fda4af; }
QPushButton[variant=danger]:hover { background: #ffe4e6; border-color: #fb7185; }
QPushButton[variant=quiet] { background: transparent; border-color: transparent; color: #475569; }
QPushButton[variant=quiet]:hover { background: #e9eef6; color: #0f172a; }
QPushButton[variant=quiet]:disabled { background: transparent; color: #94a3b8; }
QPushButton[variant=nav] { background: transparent; color: #475569; text-align: center;
    padding: 0 16px; border: 1px solid transparent; border-radius: 13px; min-height: 36px; font-size: 13px; font-weight: 650; }
QPushButton[variant=nav]:hover { background: #f1f5f9; color: #0f172a; }
QPushButton[variant=nav]:checked {
    background: #2563eb; color: #ffffff; border-color: #1d4ed8;
}
QPushButton[variant=nav]:focus { border-color: #93c5fd; }
QPushButton[variant=small] { min-height: 27px; font-size: 12px; padding: 0 9px; border-radius: 6px; }
QPushButton::menu-indicator { width: 11px; subcontrol-position: right center; right: 5px; }
QPushButton[hasMenu=true] { padding-right: 20px; }
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox {
    color: #0f172a; background: #ffffff; border: 1px solid #cbd5e1; border-radius: 7px;
    min-height: 33px; padding: 0 9px; selection-background-color: #bfdbfe; selection-color: #0f172a;
}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus { border-color: #2563eb; }
QLineEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled, QComboBox:disabled { background: #f1f5f9; color: #94a3b8; }
QSpinBox QLineEdit, QDoubleSpinBox QLineEdit { background: transparent; border: none; padding: 0; min-height: 0; }
QComboBox::drop-down { width: 22px; border: 0; }
QComboBox QAbstractItemView { background: #ffffff; border: 1px solid #cbd5e1;
    alternate-background-color: #f8fafc; selection-background-color: #dbeafe; selection-color: #1e3a8a; outline: 0; }
QListWidget, QTableWidget { background: transparent; border: 0; outline: 0; }
QListWidget:focus, QTableWidget:focus { border: 1px solid #2563eb; border-radius: 8px; }
QListWidget::item { border: 0; }
QTableWidget { gridline-color: #e2e8f0; alternate-background-color: #f8fafc; }
QTableWidget::item { padding: 5px 7px; color: #1e293b; }
QTableWidget::item:selected { background: #dbeafe; color: #0f172a; }
QHeaderView::section { background: #f1f5f9; color: #475569; padding: 7px;
    font-size: 11px; font-weight: 700; border: 0; border-bottom: 1px solid #dce1ec; }
QScrollArea { border: 0; background: transparent; }
QScrollBar:vertical { background: transparent; width: 8px; margin: 1px; }
QScrollBar::handle:vertical { background: #cbd5e1; border-radius: 4px; min-height: 24px; }
QScrollBar::handle:vertical:hover { background: #94a3b8; }
QScrollBar::add-line, QScrollBar::sub-line { height: 0; width: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
QMenu { background: #ffffff; border: 1px solid #cbd5e1; border-radius: 8px; padding: 4px; }
QMenu::item { padding: 7px 16px; border-radius: 5px; color: #1e293b; }
QMenu::item:selected { background: #eff6ff; color: #1d4ed8; }
QToolTip { background: #0f172a; color: #ffffff; border: 0; padding: 6px 8px; border-radius: 6px; }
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
        button.setIcon(icon(symbol, "#ffffff" if style == "primary" else MUTED))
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
        grad.setColorAt(0, QColor("#2563eb"))
        grad.setColorAt(1, QColor("#7c3aed"))
        p.setBrush(grad)
        p.drawRoundedRect(QRectF(0, 0, 24, 24), 12, 12)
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
        painter.fillRect(QRectF(x - 6, y - 4, 12, 10), QColor("#ffffff"))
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
        gradient.setColorAt(0, QColor("#f8faff"))
        gradient.setColorAt(1, QColor("#eef2ff"))
        p.setPen(QPen(QColor("#d7dff2"), 1))
        p.setBrush(gradient)
        p.drawRoundedRect(canvas, 8, 8)
        plot = canvas.adjusted(14, 10, -14, -10)
        mid = plot.center().y()
        p.setPen(QPen(QColor("#e4e9f5"), 1))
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
                tint = "#cbd5e1" if self.progress is not None and i / len(self.peaks) > self.progress else color
                p.setPen(QPen(QColor(tint), max(1.8, min(3.2, step * .52)),
                              Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                p.drawLine(QPointF(x, mid - amplitude), QPointF(x, mid + amplitude))
        else:
            p.setPen(QPen(QColor("#93c5fd"), 1.3))
            p.drawLine(QPointF(plot.left(), mid), QPointF(plot.right(), mid))
        if self.progress is not None:
            x = plot.left() + self.progress * plot.width()
            p.setPen(QPen(QColor("#1d4ed8"), 1.6))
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
            fill = "#f5f3ff" if index == 1 else "#eff6ff" if self.status == "good" else "#f8fafc"
            p.setBrush(QColor(fill))
            p.setPen(QPen(QColor(tint), 1.6))
            rect = QRectF(center - radius, cy - radius, radius * 2, radius * 2)
            p.drawRoundedRect(rect, radius, radius)
            p.setPen(QColor(tint))
            p.setFont(QFont("Consolas", 16 if self.big else 11, QFont.Weight.DemiBold))
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, role)
            p.setPen(QColor(MUTED))
            p.setFont(QFont("Segoe UI", 10 if self.big else 8))
            below = QRectF(center - 56, cy + radius + 5, 112, 21)
            p.drawText(below, Qt.AlignmentFlag.AlignCenter, "Keyless relay" if index == 1 else f"Endpoint {role}")
        p.end()
