"""The endpoint workspace, recorder and per-note delivery inspector."""
import csv
import os
import queue
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QRectF, QSignalBlocker, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QIntValidator, QKeySequence, QPainter, QPen, QShortcut
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout,
    QLabel, QLineEdit, QListWidget, QListWidgetItem, QMenu, QProgressBar, QScrollArea,
    QSizePolicy, QStackedWidget, QStyle, QStyledItemDelegate, QVBoxLayout, QWidget,
)

from desktop_theme import (
    AMBER, INK, LILAC, MINT, MUTED, QUIET, ROSE, ComboBox, Route, Waveform,
    action, badge, duration, icon, label, panel, set_badge, variant,
)
from endpoint import (
    Capture, Clip, EndpointConnection, LiveInput, LiveOutput, Playback,
    create_key, format_key_hex, measure_peaks, parse_key_text, read_key,
)
from relay import get_local_ipv4
from evidence import write_csv, write_live_csv
from listener import ListenerInvite
from voice_protocol import LAYERS, LIVE_END, LIVE_PCM, LIVE_START, RECORD_SECONDS, SHARE_STARTED

OUTCOME = {
    "Sending": "warm", "Awaiting ACK": "warm", "Delivered": "good",
    "Verified": "good", "Rejected": "bad", "Unconfirmed": "warm",
}
LAYER_COLORS = dict(zip(LAYERS, (MINT, "#0ea5e9", LILAC), strict=True))
STAGE_PURPOSES = dict(zip(LAYERS, (
    "Encrypt the WAV or receipt", "Wrap the AES key", "Authenticate the header and envelope",
), strict=True))


@dataclass
class Settings:
    host: str = "127.0.0.1"
    port: int = 4180
    role: str = "A"
    key_path: str = ""
    key_hex: str = ""
    unauthenticated: bool = False


@dataclass
class Note:
    role: str
    outgoing: bool
    status: str
    clip: Clip | None
    mid: bytes = b""
    timestamp: datetime = field(default_factory=datetime.now)
    started: float | None = None
    stages: list = field(default_factory=list)
    record_bytes: int | None = None
    ack_ms: float | None = None
    reason: str = ""

    @property
    def text(self):
        if self.clip is None:
            return "Rejected frame"
        return "Outgoing voice note" if self.outgoing else f"Voice note from {self.role}"

    @property
    def metadata(self):
        if self.clip is None:
            return self.reason
        return f"{duration(self.clip.seconds)}  ·  {len(self.clip.wav):,} B WAV"


class SettingsDialog(QDialog):
    def __init__(self, parent, settings):
        super().__init__(parent)
        self.setWindowTitle("Connect endpoint · VoiceLink")
        self.setMinimumWidth(540)
        body = QVBoxLayout(self)
        body.setContentsMargins(21, 18, 21, 19)
        body.setSpacing(12)
        body.addWidget(label("Connect endpoint", "heading"))
        body.addWidget(label(
            f"Enter the peer's IP address (A enters B's IP, B enters A's IP). "
            f"This laptop's IP: {get_local_ipv4()}",
            "muted", True,
        ))
        fields = QFormLayout()
        fields.setHorizontalSpacing(18)
        fields.setVerticalSpacing(9)
        self.host = QLineEdit(settings.host)
        self.host.setPlaceholderText("Peer's Wi-Fi IPv4 (e.g. 192.168.1.20)")
        self.port = QLineEdit(str(settings.port))
        self.port.setAccessibleName("TCP port")
        self.port.setValidator(QIntValidator(1, 65535, self.port))
        self.role = ComboBox()
        self.role.addItems(("A", "B"))
        self.role.setCurrentText(settings.role)
        self.key_path = QLineEdit(settings.key_path)
        self.key_path.setPlaceholderText("Choose a shared endpoint key file")
        self.key_path.setReadOnly(True)
        self.key_path.setMinimumWidth(180)
        choose = action("Browse…", symbol="folder")
        choose.clicked.connect(self._choose_key)
        key_field = QHBoxLayout()
        key_field.addWidget(self.key_path, 1)
        key_field.addWidget(choose)

        self.key_text = QLineEdit(settings.key_hex)
        self.key_text.setAccessibleName("Endpoint key hex text")
        self.key_text.setFont(QFont("Consolas", 10))
        self.key_text.setPlaceholderText("Or paste / type 64-char hex key")
        self.key_text.textEdited.connect(self._on_key_text_edited)
        copy_hex = action("Copy", "small")
        copy_hex.clicked.connect(self._copy_hex)
        text_field = QHBoxLayout()
        text_field.addWidget(self.key_text, 1)
        text_field.addWidget(copy_hex)

        fields.addRow("Peer IP address", self.host)
        fields.addRow("TCP port", self.port)
        fields.addRow("Endpoint role", self.role)
        fields.addRow("Key file", key_field)
        fields.addRow("Key text (hex)", text_field)
        body.addLayout(fields)
        self.unauth_checkbox = QCheckBox("Unauthenticated RSA (no shared key — vulnerable to keyless MITM)")
        self.unauth_checkbox.setChecked(settings.unauthenticated)
        self.unauth_checkbox.toggled.connect(self._toggle_unauth)
        body.addWidget(self.unauth_checkbox)
        self._choose_button = choose
        self._copy_hex_button = copy_hex
        self.error = label("", "error", True)
        self.error.hide()
        body.addWidget(self.error)
        tools = QHBoxLayout()
        new_key = action("Create key…", "quiet")
        new_key.clicked.connect(self._make_key)
        tools.addWidget(new_key)
        new_hex = action("Generate hex", "quiet")
        new_hex.clicked.connect(self._generate_hex)
        tools.addWidget(new_hex)
        self._new_key_button = new_key
        self._new_hex_button = new_hex
        tools.addStretch()
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        confirm = buttons.addButton("Connect", QDialogButtonBox.ButtonRole.AcceptRole)
        confirm.setProperty("variant", "primary")
        confirm.setDefault(True)
        buttons.accepted.connect(self._validate)
        buttons.rejected.connect(self.reject)
        tools.addWidget(buttons)
        body.addLayout(tools)
        self._toggle_unauth(settings.unauthenticated)

    def _toggle_unauth(self, checked):
        for widget in (self.key_path, self.key_text, self._choose_button, self._copy_hex_button,
                       self._new_key_button, self._new_hex_button):
            widget.setEnabled(not checked)
        self.error.hide()

    def _on_key_text_edited(self, _text):
        self.key_path.clear()
        self.error.hide()

    def _copy_hex(self):
        value = self.key_text.text().strip()
        if not value and self.key_path.text().strip():
            try:
                value = format_key_hex(read_key(self.key_path.text().strip()))
                self.key_text.setText(value)
            except (OSError, ValueError) as error:
                self._show_error(str(error))
                return
        if value:
            QApplication.clipboard().setText(value)

    def _generate_hex(self):
        self.key_path.clear()
        self.key_text.setText(format_key_hex(os.urandom(32)))
        self.error.hide()

    def _choose_key(self):
        path, _ = QFileDialog.getOpenFileName(self, "Choose endpoint key", self.key_path.text(),
                                              "Endpoint keys (*.key);;All files (*)")
        if path:
            self.key_path.setText(path)
            try:
                self.key_text.setText(format_key_hex(read_key(path)))
            except (OSError, ValueError):
                self.key_text.clear()
            self.error.hide()

    def _make_key(self):
        path, _ = QFileDialog.getSaveFileName(self, "Create a new endpoint key", "endpoint.key",
                                               "Endpoint keys (*.key)")
        if not path:
            return
        try:
            create_key(path)
            key = read_key(path)
        except (OSError, ValueError) as error:
            self._show_error(str(error))
        else:
            self.key_path.setText(path)
            self.key_text.setText(format_key_hex(key))
            self.error.hide()

    def _show_error(self, text):
        self.error.setText(text)
        self.error.show()

    def _validate(self):
        host = self.host.text().strip()
        path = self.key_path.text().strip()
        hex_text = self.key_text.text().strip()
        unauth = self.unauth_checkbox.isChecked()
        if not host:
            self._show_error("Enter the peer's IP address.")
            return
        if not unauth and not path and not hex_text:
            self._show_error("Enter the peer's IP address and provide a key file or hex key.")
            return
        port, valid = self.port.validator().locale().toInt(self.port.text())
        if not valid or not 1 <= port <= 65535:
            self._show_error("Enter a TCP port from 1 to 65535.")
            return
        if unauth:
            self.key = b""
            self.settings = Settings(host, port, self.role.currentText(), "", "", True)
            self.accept()
            return
        try:
            if hex_text:
                self.key = parse_key_text(hex_text)
            else:
                self.key = read_key(path)
        except (OSError, ValueError) as error:
            self._show_error(str(error))
            return
        self.settings = Settings(host, port, self.role.currentText(), path, format_key_hex(self.key), False)
        self.accept()


class NoteDelegate(QStyledItemDelegate):
    def sizeHint(self, _option, _index):
        return QSize(250, 72)

    def paint(self, painter, option, index):
        note = index.data(Qt.ItemDataRole.UserRole)
        if note is None:
            return
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        bounds = QRectF(option.rect).adjusted(2, 2, -2, -3)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hover = bool(option.state & QStyle.StateFlag.State_MouseOver)
        painter.setBrush(QColor("#eff6ff" if selected else "#f8fafc" if hover else "#ffffff"))
        painter.setPen(QPen(QColor("#2563eb" if selected else "#e2e8f0"), 1))
        painter.drawRoundedRect(bounds, 8, 8)

        tone = {"good": MINT, "warm": AMBER, "bad": ROSE}[OUTCOME[note.status]]
        avatar = QRectF(bounds.left() + 11, bounds.center().y() - 17, 34, 34)
        painter.setBrush(QColor("#f5f3ff" if not note.outgoing else "#eff6ff"))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawRoundedRect(avatar, 17, 17)
        symbol = icon("shield" if note.clip is None else "wave", tone if note.clip is None else
                      MINT if note.outgoing else LILAC, 18)
        symbol.paint(painter, avatar.toRect().adjusted(8, 8, -8, -8))
        start = avatar.right() + 10
        end = bounds.right() - 10
        alignment = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        painter.setFont(QFont("Segoe UI", 8, QFont.Weight.DemiBold))
        status_width = painter.fontMetrics().horizontalAdvance(note.status) + 15
        status = QRectF(end - status_width, bounds.top() + 9, status_width, 21)
        painter.setBrush(QColor("#ecfdf5" if OUTCOME[note.status] == "good" else
                                "#fffbeb" if OUTCOME[note.status] == "warm" else "#fff1f2"))
        painter.drawRoundedRect(status, 9, 9)
        painter.setPen(QColor(tone))
        painter.drawText(status, Qt.AlignmentFlag.AlignCenter, note.status)

        painter.setFont(QFont("Segoe UI", 10, QFont.Weight.DemiBold))
        painter.setPen(QColor(INK))
        room = max(0, int(status.left() - start - 7))
        text = painter.fontMetrics().elidedText(note.text, Qt.TextElideMode.ElideRight, room)
        painter.drawText(QRectF(start, bounds.top() + 8, room, 24), alignment, text)
        painter.setFont(QFont("Segoe UI", 9))
        painter.setPen(QColor(MUTED))
        stamp = note.timestamp.strftime("%H:%M:%S")
        stamp_width = painter.fontMetrics().horizontalAdvance(stamp)
        summary_width = max(0, int(end - start - stamp_width - 11))
        summary = painter.fontMetrics().elidedText(note.metadata, Qt.TextElideMode.ElideRight, summary_width)
        painter.drawText(QRectF(start, bounds.top() + 34, summary_width, 22), alignment, summary)
        painter.drawText(QRectF(end - stamp_width, bounds.top() + 34, stamp_width, 22), alignment, stamp)
        painter.restore()


class Journey(QWidget):
    play_requested = Signal()
    copy_requested = Signal()

    def __init__(self):
        super().__init__()
        shell = QVBoxLayout(self)
        shell.setContentsMargins(0, 0, 0, 0)
        card = panel("journeyPanel")
        shell.addWidget(card)
        stack = QVBoxLayout(card)
        stack.setContentsMargins(18, 17, 18, 14)
        stack.setSpacing(11)
        top = QHBoxLayout()
        top.addWidget(label("Voice Journey", "heading"))
        top.addStretch()
        self.status = badge("No note")
        top.addWidget(self.status)
        stack.addLayout(top)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.viewport().setAutoFillBackground(False)
        stack.addWidget(scroll)
        content = QWidget()
        scroll.setWidget(content)
        content.setAutoFillBackground(False)
        block = QVBoxLayout(content)
        block.setContentsMargins(1, 0, 4, 0)
        block.setSpacing(12)

        self.context = label("", "muted", True)
        block.addWidget(self.context)
        self.route = Route()
        block.addWidget(self.route)

        numbers = QHBoxLayout()
        _, self.size_value, self.size_detail = self._metric(numbers, "Protected record")
        self.receipt_title, self.receipt_value, self.receipt_detail = self._metric(numbers, "Delivery receipt")
        block.addLayout(numbers)
        block.addWidget(panel("rule"))

        stages = QHBoxLayout()
        self.layer_title = label("Record protection", "subheading")
        stages.addWidget(self.layer_title)
        stages.addStretch()
        stages.addWidget(label("LOCAL TIMING", "caption"))
        block.addLayout(stages)
        self.layers = []
        for _ in LAYERS:
            row = QHBoxLayout()
            dot = QLabel("●")
            row.addWidget(dot)
            names = QVBoxLayout()
            names.setSpacing(1)
            algorithm, detail = label("", "subheading"), label("", "hint")
            names.addWidget(algorithm)
            names.addWidget(detail)
            row.addLayout(names, 1)
            measured = QVBoxLayout()
            measured.setSpacing(5)
            ms = label("—", "mono")
            meter = QProgressBar()
            meter.setRange(0, 1000)
            meter.setTextVisible(False)
            meter.setFixedSize(55, 4)
            measured.addWidget(ms, alignment=Qt.AlignmentFlag.AlignRight)
            measured.addWidget(meter, alignment=Qt.AlignmentFlag.AlignRight)
            row.addLayout(measured)
            block.addLayout(row)
            self.layers.append((algorithm, detail, ms, meter, dot))

        self.fingerprint = panel("inset")
        area = QVBoxLayout(self.fingerprint)
        area.setContentsMargins(10, 8, 10, 9)
        area.setSpacing(4)
        fingerprint_header = QHBoxLayout()
        fingerprint_header.addWidget(label("WAV SHA-256", "caption"))
        fingerprint_header.addStretch()
        copy = action("Copy", "small")
        copy.clicked.connect(self.copy_requested)
        fingerprint_header.addWidget(copy)
        area.addLayout(fingerprint_header)
        self.digest = label("", "mono")
        self.digest.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        area.addWidget(self.digest)
        block.addWidget(self.fingerprint)
        self.play = action("Play note", symbol="play")
        self.play.clicked.connect(self.play_requested)
        block.addWidget(self.play)
        block.addStretch()
        self.show_note(None, "A")

    @staticmethod
    def _metric(container, title):
        tile = panel("inset")
        stack = QVBoxLayout(tile)
        stack.setContentsMargins(11, 10, 11, 10)
        stack.setSpacing(3)
        heading = label(title, "caption")
        stack.addWidget(heading)
        value, hint = label("—", "metric"), label("", "hint", True)
        stack.addWidget(value)
        stack.addWidget(hint)
        container.addWidget(tile, 1)
        return heading, value, hint

    def show_note(self, note, role):
        accepted = note is not None and note.clip is not None
        state = OUTCOME[note.status] if note else "neutral"
        set_badge(self.status, note.status if note else "No note", state)
        self.route.set_route(note.role if note else role, state)
        self.fingerprint.setVisible(accepted)
        self.play.setVisible(accepted)
        received = accepted and not note.outgoing
        self.receipt_title.setText("Receiver check" if note and not note.outgoing else "Delivery receipt")
        self.layer_title.setText("Verification and decryption" if received else "Record protection")
        self.route.setVisible(note is None or accepted)
        if accepted:
            self.context.setText(f"{note.text}  ·  {duration(note.clip.seconds)}  ·  ID {note.mid.hex()[:8]}")
            self.digest.setText(f"{note.clip.digest[:32]}\n{note.clip.digest[32:]}")
            self.digest.setToolTip(note.clip.digest)
        elif note:
            self.context.setText(f"Receiver rejected the frame. {note.reason}.")
        else:
            self.context.setText("Select a note to inspect its encryption, fingerprint and verified receipt.")
        if accepted and note.record_bytes is not None:
            self.size_value.setText(f"{note.record_bytes:,} B")
            delta = note.record_bytes - len(note.clip.wav)
            self.size_detail.setText(f"+{delta} B over the WAV")
        else:
            self.size_value.setText("—")
            self.size_detail.setText("Before TCP framing")
        if received:
            self.receipt_value.setText("Verified")
            self.receipt_detail.setText("Audio validated here")
        elif note and not accepted:
            self.receipt_value.setText("Rejected")
            self.receipt_detail.setText("No audio released")
        elif accepted and note.ack_ms is not None:
            self.receipt_value.setText(f"{note.ack_ms:.1f} ms")
            self.receipt_detail.setText("Sender to verified ACK")
        else:
            self.receipt_value.setText("—")
            self.receipt_detail.setText("No verified receipt")
        order = tuple(reversed(LAYERS)) if received else LAYERS
        stats = {name: (before, after, ms) for name, before, after, ms in note.stages} if accepted else {}
        slowest = max((measurement[2] for measurement in stats.values()), default=0) or 1
        for layer, (name, detail, timing, meter, dot) in zip(order, self.layers, strict=True):
            name.setText(layer)
            name.setToolTip(STAGE_PURPOSES[layer])
            tint = LAYER_COLORS[layer]
            dot.setStyleSheet(f"color: {tint}; font-size: 12px;")
            meter.setStyleSheet("QProgressBar { background: #e2e8f0; border: 0; border-radius: 3px; } "
                                f"QProgressBar::chunk {{ background: {tint}; border-radius: 2px; }}")
            meter.setVisible(layer in stats)
            if layer in stats:
                before, after, ms = stats[layer]
                detail.setText(f"{before:,} → {after:,} B")
                timing.setText(f"{ms:.3f} ms")
                meter.setValue(round(ms / slowest * 1000))
            else:
                detail.setText(STAGE_PURPOSES[layer])
                timing.setText("—")


class Studio(QWidget):
    state_changed = Signal(str, str, str)
    rehearsal_requested = Signal()

    def __init__(self):
        super().__init__()
        self.settings = Settings()
        self.connection = None
        self.paired = self.sending = False
        self.network = queue.Queue()
        self.audio = queue.Queue()
        self.playback = Playback(self.audio)
        self.play_target = None
        self.live_input = self.live_output = None
        self.live_sending = False
        self.shared_mid = None
        self.clip = self.capture = None
        self.capture_started = 0
        self.outgoing = {}
        self.notes = []
        self.events = []
        self.live_reports = []
        body = QVBoxLayout(self)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(12)
        body.addWidget(self._composer())
        lower = QHBoxLayout()
        lower.setSpacing(12)
        lower.addWidget(self._conversation(), 5)
        self.journey = Journey()
        self.journey.setMinimumWidth(340)
        self.journey.play_requested.connect(self.play_selected)
        self.journey.copy_requested.connect(self.copy_digest)
        lower.addWidget(self.journey, 5)
        body.addLayout(lower, 1)
        self._refresh_controls()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._poll)
        self.timer.start(48)
        for key, handler in (("Ctrl+R", self.record), ("Ctrl+O", self.open_wav), ("Ctrl+Return", self.send)):
            shortcut = QShortcut(QKeySequence(key), self)
            shortcut.activated.connect(handler)

    def _composer(self):
        card = panel()
        outer = QHBoxLayout(card)
        outer.setContentsMargins(16, 12, 16, 12)
        outer.setSpacing(16)

        left_col = QVBoxLayout()
        left_col.setSpacing(8)
        top = QHBoxLayout()
        title = QVBoxLayout()
        title.setSpacing(1)
        title.addWidget(label("Voice recorder", "heading"))
        self.draft = label("No audio loaded", "hint")
        self.draft.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        title.addWidget(self.draft)
        top.addLayout(title, 1)
        self.elapsed = label("0:00", "number")
        top.addWidget(self.elapsed)
        left_col.addLayout(top)
        self.waveform = Waveform()
        self.waveform.setMinimumHeight(86)
        left_col.addWidget(self.waveform)
        captions = QHBoxLayout()
        captions.addWidget(label("MONO PCM  /  16 kHz", "caption"))
        captions.addStretch()
        self.axis = label("60 s recording limit", "hint")
        captions.addWidget(self.axis)
        left_col.addLayout(captions)
        controls = QHBoxLayout()
        controls.setSpacing(6)
        self.record_button = action("Record", "secondary", "record")
        self.record_button.setToolTip("Record or stop (Ctrl+R)")
        self.record_button.clicked.connect(self.record)
        self.open_button = action("Open WAV", "quiet", "folder")
        self.open_button.setToolTip("Open a WAV file (Ctrl+O)")
        self.open_button.clicked.connect(self.open_wav)
        self.preview = action("Preview", "quiet", "play")
        self.preview.clicked.connect(self.play_preview)
        self.send_button = action("Send note", "primary", "send")
        self.send_button.setToolTip("Encrypt and send this draft (Ctrl+Enter)")
        self.send_button.clicked.connect(self.send)
        for button in (self.record_button, self.open_button, self.preview):
            controls.addWidget(button)
        controls.addStretch()
        controls.addWidget(self.send_button)
        left_col.addLayout(controls)
        outer.addLayout(left_col, 6)

        right_col = QVBoxLayout()
        right_col.setSpacing(8)
        right_col.addWidget(label("Live stream & credentials", "subheading"))
        self.mic = ComboBox()
        self.mic.setAccessibleName("Input microphone")
        self.mic.addItem("Default microphone", None)
        self.mic.setToolTip("Audio input device")
        self.mic.view().setMinimumWidth(330)
        right_col.addWidget(self.mic)
        self.notice = label("Connect an endpoint for live voice and note delivery.", "hint", True)
        right_col.addWidget(self.notice)
        live = QHBoxLayout()
        self.live_state = badge("Offline")
        live.addWidget(self.live_state)
        self.share_notice = badge("A sharing with M", "accent")
        live.addWidget(self.share_notice)
        live.addStretch()
        self.live_button = action("Start live", "primary", "record")
        self.live_button.setToolTip("Stream the selected microphone to the peer for up to one minute.")
        self.live_button.clicked.connect(self.toggle_live)
        live.addWidget(self.live_button)
        right_col.addLayout(live)
        self.share_checkbox = QCheckBox("Share microphone with M")
        self.share_checkbox.setToolTip("Let M hear this endpoint’s microphone during a live turn.")
        self.share_checkbox.toggled.connect(self._toggle_live_share)
        right_col.addWidget(self.share_checkbox)

        right_col.addWidget(panel("rule"))
        key_row = QHBoxLayout()
        key_row.setSpacing(6)
        self.key_display = QLineEdit()
        self.key_display.setAccessibleName("Endpoint key")
        self.key_display.setFont(QFont("Consolas", 9))
        self.key_display.setPlaceholderText("64-char hex key or load .key")
        self.key_display.textEdited.connect(self._on_screen_key_edited)
        key_row.addWidget(self.key_display, 1)
        self.copy_key_button = action("Copy", "small")
        self.copy_key_button.setToolTip("Copy endpoint key hex to clipboard")
        self.copy_key_button.clicked.connect(self._copy_endpoint_key)
        key_row.addWidget(self.copy_key_button)
        self.load_key_button = action("Load file…", "small", "folder")
        self.load_key_button.setToolTip("Load a 32-byte .key file")
        self.load_key_button.clicked.connect(self._load_key_from_screen)
        key_row.addWidget(self.load_key_button)
        right_col.addLayout(key_row)
        outer.addLayout(right_col, 4)

        QTimer.singleShot(0, self.refresh_devices)
        return card

    def _conversation(self):
        card = panel()
        body = QVBoxLayout(card)
        body.setContentsMargins(17, 13, 17, 13)
        top = QHBoxLayout()
        top.addWidget(label("Conversation", "heading"))
        self.count = label("0 notes", "hint")
        top.addWidget(self.count)
        top.addStretch()
        export = action("Export", "quiet", "export")
        export.setProperty("hasMenu", "true")
        export_menu = QMenu(export)
        self.live_export = export_menu.addAction("Live session CSV…", self.export_live)
        self.live_export.setEnabled(False)
        export_menu.addAction("Endpoint journey CSV…", self.export_journey)
        export_menu.addAction("Layer timings CSV…", self.export_timings)
        export.setMenu(export_menu)
        top.addWidget(export)
        body.addLayout(top)
        self.messages = QStackedWidget()
        self.messages.setMinimumHeight(100)
        blank = QWidget()
        empty = QVBoxLayout(blank)
        empty.setSpacing(4)
        empty.addStretch()
        mark = QLabel()
        mark.setPixmap(icon("note", QUIET, 31).pixmap(31, 31))
        empty.addWidget(mark, alignment=Qt.AlignmentFlag.AlignHCenter)
        empty.addWidget(label("No messages yet", "subheading"), alignment=Qt.AlignmentFlag.AlignHCenter)
        open_lab = action("Open local lab", "small", "lab")
        open_lab.clicked.connect(self.rehearsal_requested)
        empty.addWidget(open_lab, alignment=Qt.AlignmentFlag.AlignHCenter)
        empty.addStretch()
        self.messages.addWidget(blank)
        self.history = QListWidget()
        self.history.setAccessibleName("Conversation notes")
        self.history.setMouseTracking(True)
        self.history.setItemDelegate(NoteDelegate(self.history))
        self.history.currentItemChanged.connect(self._update_journey)
        self.messages.addWidget(self.history)
        body.addWidget(self.messages, 1)
        return card

    def refresh_devices(self):
        try:
            import sounddevice

        except (ImportError, OSError) as error:
            self.notify(f"Audio input is unavailable: {error}", "warm")
            return
        try:
            for index, device in enumerate(sounddevice.query_devices()):
                if device["max_input_channels"]:
                    self.mic.addItem(device["name"], index)
        except (OSError, sounddevice.PortAudioError) as error:
            self.notify(f"Audio input is unavailable: {error}", "warm")

    def notify(self, text, tone="hint"):
        self.notice.setText(text)
        variant(self.notice, "look", tone)

    def show_connection(self):
        if self.connection:
            self.disconnect()
            return
        dialog = SettingsDialog(self, self.settings)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.connect_endpoint(dialog.settings, dialog.key)

    def _on_screen_key_edited(self, text):
        cleaned = text.strip()
        self.settings.key_hex = cleaned
        self.settings.key_path = ""
        self._refresh_controls()

    def _copy_endpoint_key(self):
        value = self.key_display.text().strip()
        if not value:
            self.notify("No endpoint key loaded yet.", "warm")
            return
        QApplication.clipboard().setText(value)
        self.notify("Endpoint key copied.")

    def _load_key_from_screen(self):
        if self.connection:
            return
        path, _ = QFileDialog.getOpenFileName(self, "Choose endpoint key", self.settings.key_path,
                                              "Endpoint keys (*.key);;All files (*)")
        if not path:
            return
        try:
            key = read_key(path)
        except (OSError, ValueError) as error:
            self.notify(str(error), "error")
            return
        key_hex = format_key_hex(key)
        self.settings.key_path = path
        self.settings.key_hex = key_hex
        self.key_display.setText(key_hex)
        self._refresh_controls()
        self.notify(f"Loaded {Path(path).name}. Click Connect endpoint to pair.")

    def connect_endpoint(self, settings, key):
        if self.connection:
            self.disconnect()
        if settings.unauthenticated:
            self.settings = Settings(settings.host, settings.port, settings.role, "", "", True)
            self.key_display.setText("Unauthenticated RSA (no shared key)")
        else:
            key_hex = format_key_hex(key)
            self.settings = Settings(settings.host, settings.port, settings.role, settings.key_path, key_hex, False)
            self.key_display.setText(key_hex)
        self.connection = EndpointConnection(
            (settings.host, settings.port), settings.role, key, self.network,
            unauthenticated=settings.unauthenticated,
        )
        self.connection.start()
        self.state_changed.emit("Waiting for peer", "warm", self.settings.role)
        self.notify("Waiting for the other role to connect to the same relay.")
        self._update_journey()
        self._refresh_controls()

    def disconnect(self, reason="Endpoint disconnected."):
        source = self.connection
        if source:
            source.disconnect()
            for (connection, _), (note, item) in list(self.outgoing.items()):
                if connection is source and note.status in ("Sending", "Awaiting ACK"):
                    note.status = "Unconfirmed"
                    self._update_row(note, item)
        self.connection = None
        self.paired = self.sending = False
        self.shared_mid = None
        with QSignalBlocker(self.share_checkbox):
            self.share_checkbox.setChecked(False)
        if self.live_input:
            self.live_input.stop()
        if self.live_output:
            self.live_output.stop()
            self.live_output = None
        self.state_changed.emit("Offline", "neutral", self.settings.role)
        self.notify(reason)
        self._refresh_controls()

    def record(self):
        if not self.record_button.isEnabled():
            return
        if self.capture:
            self.stop_capture()
            return
        self._stop_playback()
        try:
            self.capture = Capture(self.mic.currentData())
        except (ImportError, OSError, RuntimeError, ValueError) as error:
            self.notify(f"Recording could not start: {error}", "error")
            return
        self.capture_started = time.monotonic()
        self.draft.setText("Recording from microphone")
        self.notify("Recording will stop at 60 seconds.")
        self._refresh_controls()

    def stop_capture(self):
        capture, self.capture = self.capture, None
        if capture is None:
            return
        try:
            self.load_clip(capture.end(), "Microphone recording")
        except (OSError, RuntimeError, ValueError) as error:
            self._show_clip()
            self.notify(f"Recording was unavailable: {error}", "error")
        else:
            if capture.warning:
                self.notify(f"The audio driver reported {capture.warning.lower()}. Preview before sending.", "warm")
            elif max(self.clip.peaks, default=0) == 0:
                self.notify("The recording is silent. Check the selected microphone.", "warm")
        self._refresh_controls()

    def open_wav(self):
        if self.capture:
            return
        path, _ = QFileDialog.getOpenFileName(self, "Open a WAV recording", "", "WAV audio (*.wav)")
        if path:
            try:
                from relay import normalize_wav_bytes

                wav, _ = normalize_wav_bytes(Path(path).read_bytes())
                self.load_clip(Clip.from_wav(wav), Path(path).name)
            except (OSError, ValueError) as error:
                self.notify(str(error), "error")

    def load_clip(self, clip, source):
        if self.capture:
            self.notify("Stop the recording before loading another note.", "warm")
            return False
        self._stop_playback()
        self.clip, self.source_label = clip, source
        self._show_clip()
        self.notify("Draft ready." if self.paired else "Draft ready. Connect an endpoint to send it.")
        self._refresh_controls()
        return True

    def _show_clip(self):
        if self.clip:
            self.draft.setText(self.source_label)
            self.draft.setToolTip(self.source_label)
            self.elapsed.setText(duration(self.clip.seconds))
            self.axis.setText(f"{len(self.clip.wav):,} B WAV")
            self.waveform.set_audio(self.clip.peaks)
        else:
            self.draft.setText("No audio loaded")
            self.draft.setToolTip("")
            self.elapsed.setText("0:00")
            self.axis.setText("60 s recording limit")
            self.waveform.set_audio(())

    def play_preview(self):
        if self.clip and not self.capture:
            self._play("draft", self.clip)

    def play_selected(self):
        note = self._selected_note()
        if note and note.clip and not self.capture:
            self._play(note, note.clip)

    def _play(self, target, clip):
        if self.live_input or self.live_output:
            return
        if self.play_target is target or (isinstance(target, str) and self.play_target == target):
            self._stop_playback()
        else:
            self._stop_playback()
            self.play_target = target
            self.playback.start(clip)
        self._refresh_controls()

    def _stop_playback(self):
        if self.play_target == "draft" and not self.capture:
            self._show_clip()
        self.play_target = None
        self.playback.stop()
        self._refresh_controls()

    def _refresh_controls(self):
        recording = self.capture is not None
        live = self.live_input is not None or self.live_output is not None
        self.mic.setEnabled(not recording and self.live_input is None)
        self.open_button.setEnabled(not recording)
        self.preview.setEnabled(not recording and not live and self.clip is not None)
        self.preview.setText("Stop preview" if self.play_target == "draft" else "Preview")
        self.send_button.setEnabled(self.paired and self.clip is not None and not recording
                                    and not self.sending and not live)
        self.record_button.setEnabled(recording or not live)
        self.record_button.setText("Stop" if recording else "Record")
        variant(self.record_button, "variant", "danger" if recording else "secondary")
        self.record_button.setIcon(icon("stop" if recording else "record", ROSE if recording else MUTED))
        self.key_display.setReadOnly(self.connection is not None)
        self.load_key_button.setEnabled(self.connection is None)
        self.copy_key_button.setEnabled(bool(self.key_display.text().strip()))
        note = self._selected_note()
        self.journey.play.setEnabled(not recording and not live)
        self.journey.play.setText("Stop playback" if note and self.play_target is note else "Play note")
        self._refresh_live_controls()

    def _refresh_live_controls(self):
        capture = self.live_input
        self.live_button.setEnabled(self.paired and not self.capture and not self.sending
                                    and (capture is None or not capture.stopped.is_set()))
        self.live_button.setText("Stop live" if capture else "Start live")
        self.live_button.setIcon(icon("stop" if capture else "record", ROSE if capture else INK))
        variant(self.live_button, "variant", "danger" if capture else "primary")
        if not self.paired:
            state, tone = "Offline", "neutral"
        elif capture and capture.stopped.is_set():
            state, tone = "Stopping mic", "warm"
        elif self.live_sending and self.live_output:
            state, tone = "Sending and receiving", "good"
        elif self.live_sending:
            state, tone = "Sending live", "good"
        elif self.live_output:
            state, tone = "Receiving live", "good"
        elif capture:
            state, tone = "Opening mic", "warm"
        else:
            state, tone = "Ready", "neutral"
        if self.live_state.text() != state:
            set_badge(self.live_state, state, tone)
        is_a = self.settings.role == "A"
        self.share_checkbox.setVisible(is_a)
        self.share_checkbox.setEnabled(self.paired and is_a and (not capture or self.share_checkbox.isChecked()))
        self.share_notice.setVisible(self.paired and not is_a and self.live_output is not None
                                     and self.live_output.mid == self.shared_mid)

    def _toggle_live_share(self, checked):
        source = self.connection
        if source is None or not self.paired or source.role != "A":
            return
        if checked:
            path, _ = QFileDialog.getOpenFileName(self, "Choose M’s listener invite", "", "VoiceLink invite (*.vli)")
            if not path or source is not self.connection:
                with QSignalBlocker(self.share_checkbox):
                    self.share_checkbox.setChecked(False)
                return
            try:
                invite = ListenerInvite.from_file(path)
                source.set_listener_invite(invite)
            except (OSError, ValueError) as error:
                self.notify(str(error), "error")
                with QSignalBlocker(self.share_checkbox):
                    self.share_checkbox.setChecked(False)
                return
            self.notify("Your next live turn will also send microphone audio to M.")
        else:
            source.set_listener_invite(None)
            self.notify("Microphone sharing with M is off.")
        self._refresh_live_controls()

    def toggle_live(self):
        if not self.live_button.isEnabled():
            return
        if self.live_input:
            self.live_input.stop()
        else:
            self._stop_playback()
            self.live_input = LiveInput(self.connection, self.mic.currentData(), self.audio)
            self.live_input.start()
            self.notify("Live microphone audio is limited to one minute per turn.")
        self._refresh_controls()

    def _receive_live(self, source, mid, body):
        if body == LIVE_START:
            self.shared_mid = None
            if self.live_output:
                self.live_output.stop()
            self._stop_playback()
            self.live_output = LiveOutput(source.session.sid, source.peer, source.role,
                                          mid, self.audio, self.playback.device_lock)
            self.live_output.start()
            self.state_changed.emit("Peer authenticated", "good", source.role)
            self._refresh_controls()
        elif self.live_output and self.live_output.mid == mid:
            if body == LIVE_END:
                self.live_output.finish()
            elif body.startswith(LIVE_PCM):
                self.live_output.add(body[1:])

    def _live_audio_event(self, worker, kind, data):
        if kind == "started":
            self.live_sending = True
        elif kind == "finished":
            if worker is self.live_input:
                self.live_input = None
                self.live_sending = False
            else:
                self.live_output = None
        elif kind in ("error", "warning") and self.paired:
            if kind == "error":
                device = "microphone" if worker is self.live_input else "speaker"
                self.notify(f"Live {device} audio stopped: {data}", "error")
            else:
                self.notify(data, "warm")
        self._refresh_controls()

    def send(self):
        if not self.send_button.isEnabled():
            return
        mid = os.urandom(16)
        note = Note(self.settings.role, True, "Sending", self.clip, mid, started=time.monotonic())
        item = self._append_note(note, select=True)
        self.outgoing[self.connection, mid] = (note, item)
        self.sending = True
        self._refresh_controls()
        self.connection.send(mid, self.clip)

    def _append_note(self, note, select=False):
        item = QListWidgetItem(self.history)
        self.notes.append(note)
        self._update_row(note, item)
        amount = len(self.notes)
        self.count.setText(f"{amount} note{'s' if amount != 1 else ''}")
        self.messages.setCurrentWidget(self.history)
        if select or self.history.currentItem() is None:
            self.history.setCurrentItem(item)
        self.history.scrollToBottom()
        return item

    def _update_row(self, note, item):
        item.setText(f"{note.text} · {note.metadata} · {note.status}")
        item.setData(Qt.ItemDataRole.UserRole, note)
        self.history.viewport().update()
        if item is self.history.currentItem():
            self._update_journey()

    def _selected_note(self):
        item = self.history.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def _update_journey(self, *_selection):
        self.journey.show_note(self._selected_note(), self.settings.role)
        self._refresh_controls()

    def copy_digest(self):
        note = self._selected_note()
        if note and note.clip:
            QApplication.clipboard().setText(note.clip.digest)
            self.notify("WAV SHA-256 copied.")

    def _poll(self):
        while not self.network.empty():
            self._network_event(*self.network.get_nowait())
        while not self.audio.empty():
            ticket, kind, data = self.audio.get_nowait()
            if kind == "live_report":
                self.live_reports.append(data)
                self.live_export.setEnabled(True)
                continue
            if ticket is self.live_input or ticket is self.live_output:
                self._live_audio_event(ticket, kind, data)
                continue
            if ticket is not self.playback.current:
                continue
            if kind == "progress" and self.play_target == "draft":
                self.waveform.set_audio(self.clip.peaks, data)
            elif kind == "finished":
                self._stop_playback()
            elif kind == "error":
                self.notify(f"Playback could not start: {data}", "error")
        if self.capture:
            seconds, tail = self.capture.snapshot()
            self.elapsed.setText(duration(seconds))
            self.waveform.set_audio(measure_peaks(tail), recording=True)
            if seconds >= RECORD_SECONDS or time.monotonic() - self.capture_started > RECORD_SECONDS + 2:
                self.stop_capture()
        now = time.monotonic()
        for (connection, mid), (note, item) in list(self.outgoing.items()):
            if note.status in ("Sending", "Awaiting ACK") and now - note.started > 30:
                note.status = "Unconfirmed"
                self._update_row(note, item)
            if note.status == "Unconfirmed" and (connection is not self.connection or now - note.started > 65):
                self.outgoing.pop((connection, mid))

    def _network_event(self, source, kind, data):
        active = source is self.connection
        if kind == "sent":
            mid, stats, size, row = data
            entry = self.outgoing.get((source, mid))
            if entry:
                note, item = entry
                note.stages, note.record_bytes = stats, size
                if note.status == "Sending":
                    note.status = "Awaiting ACK"
                self._update_row(note, item)
            self.events.append(row)
            if active:
                self.sending = False
                self._refresh_controls()
            if entry and entry[0].status == "Delivered":
                self.outgoing.pop((source, mid), None)
        elif kind == "ack":
            mid, received, row = data
            entry = self.outgoing.get((source, mid))
            if active:
                self.state_changed.emit("Peer authenticated", "good", source.role)
            if entry:
                note, item = entry
                if note.ack_ms is None:
                    note.ack_ms = (received - note.started) * 1000
                    note.status = "Delivered"
                    self.events.append((*row[:-1], note.ack_ms))
                    self._update_row(note, item)
                if note.record_bytes is not None:
                    self.outgoing.pop((source, mid), None)
        elif not active:
            return
        elif kind == "connected":
            self.paired = True
            self.state_changed.emit("Awaiting verified record", "warm", source.role)
            self.notify("Peer RSA key authenticated. A protected record confirms the live session.")
            self._refresh_controls()
        elif kind == "received":
            mid, clip, stages, size, row = data
            self.events.append(row)
            self.state_changed.emit("Peer authenticated", "good", source.role)
            self._append_note(Note(source.peer, False, "Verified", clip, mid,
                                   stages=stages, record_bytes=size))
        elif kind == "live":
            self._receive_live(source, *data)
        elif kind == "share_notice":
            mid, body = data
            if self.live_output is not None and self.live_output.mid == mid:
                self.shared_mid = mid if body == SHARE_STARTED else None
                self._refresh_live_controls()
        elif kind == "rejected":
            if not self.live_output:
                self._append_note(Note(source.peer, False, "Rejected", None, reason=data[0]), select=True)
            self.notify("The receiver discarded an unverified frame.", "warm")
        elif kind == "offline":
            self.disconnect(data[0])
            variant(self.notice, "look", "warm")

    def export_live(self):
        if not self.live_reports:
            return
        path, _ = QFileDialog.getSaveFileName(self, "Export live sessions",
                                               f"VoiceLink_live_{self.settings.role}.csv", "CSV (*.csv)")
        if path:
            try:
                with open(path, "w", newline="", encoding="utf-8") as output:
                    write_live_csv(output, sorted(self.live_reports, key=lambda row: row[5]))
            except OSError as error:
                self.notify(str(error), "error")
            else:
                self.notify("Live session summary exported.")

    def export_journey(self):
        rows = [row for row in self.events if row[4] == self.settings.role]
        if not rows:
            self.notify(f"No journey events for endpoint {self.settings.role} yet.")
            return
        path, _ = QFileDialog.getSaveFileName(self, "Export endpoint journey",
                                               f"{self.settings.role}.csv", "CSV (*.csv)")
        if path:
            try:
                with open(path, "w", newline="", encoding="utf-8") as output:
                    write_csv(output, rows)
            except OSError as error:
                self.notify(str(error), "error")
            else:
                self.notify("Endpoint journey exported.")

    def export_timings(self):
        rows = []
        for note in self.notes:
            rows.extend((note.mid.hex(), *row) for row in note.stages)
            if note.ack_ms is not None:
                rows.append((note.mid.hex(), "Verified ACK", 0, 0, note.ack_ms))
        if not rows:
            self.notify("No timings to export yet.")
            return
        path, _ = QFileDialog.getSaveFileName(self, "Export layer timings", "layer_timings.csv", "CSV (*.csv)")
        if path:
            try:
                with open(path, "w", newline="", encoding="utf-8") as output:
                    writer = csv.writer(output)
                    writer.writerow(("message_id", "stage", "input_bytes", "output_bytes", "elapsed_ms"))
                    writer.writerows(rows)
            except OSError as error:
                self.notify(str(error), "error")
            else:
                self.notify("Layer timings exported.")

    def shutdown(self):
        self.disconnect()
        self._stop_playback()
        if self.capture:
            self.stop_capture()
