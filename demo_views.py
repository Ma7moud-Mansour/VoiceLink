"""The live relay monitor and the local rehearsal workbench."""
import base64
import json
import queue
import sys
import threading
from pathlib import Path

from PySide6.QtCore import QProcess, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QAbstractItemView, QFileDialog, QFormLayout, QHBoxLayout, QHeaderView,
    QLineEdit, QScrollArea, QSpinBox, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from desktop_theme import AMBER, LILAC, MINT, ROSE, Route, action, badge, icon, label, panel, set_badge, variant
from endpoint import LiveOutput, Playback
from evidence import write_csv
from lab import export_rehearsal, open_passive_demo, run_rehearsal
from listener import InvitedListener
from relay import RelayFrame
from voice_protocol import LIVE_END, LIVE_START


def section(frame, margins=(17, 15, 17, 15)):
    box = QVBoxLayout(frame)
    box.setContentsMargins(*margins)
    box.setSpacing(10)
    return box


def metric(parent, title, value="—"):
    tile = panel("inset")
    layout = section(tile, (11, 9, 11, 9))
    layout.setSpacing(3)
    layout.addWidget(label(title, "caption"))
    number = label(value, "metric")
    layout.addWidget(number)
    parent.addWidget(tile, 1)
    return number


class FrameTable(QTableWidget):
    def __init__(self, compact=False):
        super().__init__(0, 4 if compact else 5)
        self.compact = compact
        self.setAccessibleName("Relay frame log")
        fields = ["UTC", "Route", "Type", "Framed bytes"]
        if not compact:
            fields.append("Ciphertext tail")
        self.setHorizontalHeaderLabels(fields)
        self.verticalHeader().hide()
        self.verticalHeader().setDefaultSectionSize(34 if compact else 38)
        header = self.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.right_align = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        self.horizontalHeaderItem(3).setTextAlignment(self.right_align)
        self.mono = QFont("Consolas", 10)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setAlternatingRowColors(True)
        self.setShowGrid(False)
        self.setWordWrap(False)
        self.setMinimumHeight(169 if compact else 135)

    def append(self, frame):
        if self.rowCount() >= 400:
            self.removeRow(0)
        row = self.rowCount()
        self.insertRow(row)
        values = (frame.utc[11:23], f"{frame.sender} → {frame.recipient}",
                  frame.kind, f"{frame.frame_bytes:,}")
        if not self.compact:
            values += (frame.tail,)
        for column, value in enumerate(values):
            item = QTableWidgetItem(value)
            if column in (0, 3, 4):
                item.setFont(self.mono)
            if column == 3:
                item.setTextAlignment(self.right_align)
            if column == 2:
                item.setForeground(QColor(MINT if frame.kind in ("Voice", "Live") else
                                           LILAC if frame.kind == "ACK" else AMBER))
            self.setItem(row, column, item)
        self.scrollToBottom()


class RelayMonitor(QWidget):
    def __init__(self):
        super().__init__()
        self.process = QProcess(self)
        self.process.readyReadStandardOutput.connect(self._read)
        self.process.errorOccurred.connect(self._process_error)
        self.process.finished.connect(self._finished)
        self.journey_rows = []
        self.buffer = b""
        self.stopping = False
        self.voice_count = self.live_count = self.ack_count = self.total = 0
        self.invited_listener = None
        self.listener_output = None
        self.listener_events = queue.Queue()
        self.listener_device = threading.Lock()
        body = QVBoxLayout(self)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(14)
        setup = panel()
        setup_box = section(setup)
        heading = QHBoxLayout()
        heading.addWidget(label("Relay listener", "heading"))
        heading.addStretch()
        self.state = badge("Stopped")
        heading.addWidget(self.state)
        setup_box.addLayout(heading)
        line = QHBoxLayout()
        self.host = QLineEdit("127.0.0.1")
        self.host.setAccessibleName("Relay bind address")
        self.host.setPlaceholderText("Local IPv4 address")
        host_form = QFormLayout()
        host_form.addRow("Bind address", self.host)
        line.addLayout(host_form, 2)
        self.port = QSpinBox()
        self.port.setRange(1, 65535)
        self.port.setValue(4180)
        self.port.setAccessibleName("Relay TCP port")
        port_form = QFormLayout()
        port_form.addRow("TCP port", self.port)
        line.addLayout(port_form, 1)
        line.addStretch(1)
        self.toggle = action("Start relay", "primary", "link")
        self.toggle.clicked.connect(self._toggle)
        line.addWidget(self.toggle)
        setup_box.addLayout(line)
        self.feedback = label("For a three-device demo, bind to M’s LAN IPv4 address.", "hint", True)
        setup_box.addWidget(self.feedback)
        listen = QHBoxLayout()
        self.listener_status = label("Listen to live microphone audio shared by A.", "hint", True)
        listen.addWidget(self.listener_status, 1)
        self.listener_button = action("Create listener invite…", "secondary", "link")
        self.listener_button.clicked.connect(self._toggle_listener)
        listen.addWidget(self.listener_button)
        setup_box.addLayout(listen)
        body.addWidget(setup)

        numbers = QHBoxLayout()
        self.voice_metric = metric(numbers, "NOTE FRAMES", "0")
        self.live_metric = metric(numbers, "LIVE FRAMES", "0")
        self.ack_metric = metric(numbers, "ACK FRAMES", "0")
        self.bytes_metric = metric(numbers, "FRAMED BYTES", "0")
        body.addLayout(numbers)

        log = panel()
        box = section(log)
        bar = QHBoxLayout()
        bar.addWidget(label("Observed traffic", "heading"))
        bar.addStretch()
        self.export = action("Export relay CSV", "quiet", "export")
        self.export.setEnabled(False)
        self.export.clicked.connect(self._export)
        bar.addWidget(self.export)
        box.addLayout(bar)
        box.addWidget(label("M observes timing, frame headers and ciphertext. A and B hold the endpoint key.",
                            "muted", True))
        self.table = FrameTable()
        box.addWidget(self.table, 1)
        body.addWidget(log, 1)
        self.listener_timer = QTimer(self)
        self.listener_timer.timeout.connect(self._poll_listener)
        self.listener_timer.start(60)

    def _notify(self, text, kind="hint"):
        self.feedback.setText(text)
        variant(self.feedback, "look", kind)

    def _toggle_listener(self):
        if self.invited_listener:
            self.invited_listener = None
            self._stop_listener_output()
            self.listener_button.setText("Create listener invite…")
            self.listener_status.setText("Listening stopped.")
            return
        path, _ = QFileDialog.getSaveFileName(self, "Create M’s listener invite", "VoiceLink-listener.vli",
                                               "VoiceLink invite (*.vli)")
        if not path:
            return
        self.listener_button.setEnabled(False)
        self.listener_status.setText("Creating the listener invite…")

        def create():
            try:
                self.listener_events.put((None, "invite", InvitedListener.create(path)))
            except (OSError, ValueError) as error:
                self.listener_events.put((None, "error", str(error)))

        threading.Thread(target=create, daemon=True).start()

    def _poll_listener(self):
        while not self.listener_events.empty():
            worker, kind, value = self.listener_events.get_nowait()
            if worker is None:
                self.listener_button.setEnabled(True)
                if kind == "invite":
                    self.invited_listener = value
                    self.listener_button.setText("Stop listening")
                    self.listener_status.setText("Invite ready. Select the .vli file on A.")
                else:
                    self.listener_status.setText(value)
            elif worker is self.listener_output:
                if kind in ("error", "warning"):
                    self.listener_status.setText(value)
                if kind in ("error", "finished"):
                    self.listener_output = None
                if kind == "finished":
                    self.listener_status.setText("Invite ready. Waiting for A’s shared audio.")

    def _stop_listener_output(self):
        if self.listener_output:
            self.listener_output.stop()
            self.listener_output = None
            if self.invited_listener:
                self.listener_status.setText("Invite ready. Waiting for A’s shared audio.")

    def _shared_audio(self, protected):
        if self.invited_listener is None:
            return
        try:
            sid, mid, body = self.invited_listener.open(base64.b64decode(protected, validate=True))
        except ValueError:
            if self.listener_output is None:
                self.listener_status.setText("Select the current listener invite on A.")
            return
        if body == LIVE_START:
            self._stop_listener_output()
            self.listener_output = LiveOutput(sid, "A", "M", mid, self.listener_events, self.listener_device)
            self.listener_output.start()
            self.listener_status.setText("Listening to A")
        elif self.listener_output and self.listener_output.mid == mid:
            if body == LIVE_END:
                self.listener_output.finish()
            else:
                self.listener_output.add(body[1:])

    def _toggle(self):
        if self.process.state() != QProcess.ProcessState.NotRunning:
            self.stopping = True
            self.toggle.setEnabled(False)
            self.process.kill()
        else:
            self.start_relay()

    def start_relay(self):
        if self.process.state() != QProcess.ProcessState.NotRunning:
            return
        host = self.host.text().strip()
        if not host:
            self._notify("Enter an address on this computer.", "error")
            return
        self.buffer = b""
        self.stopping = False
        self.export.setEnabled(False)
        self.toggle.setEnabled(False)
        self.host.setEnabled(False)
        self.port.setEnabled(False)
        set_badge(self.state, "Starting", "warm")
        self._notify("Opening the local TCP listener.")
        self.process.start(sys.executable, [
            "-u", str(Path(__file__).with_name("relay.py")), "--host", host, "--port",
            str(self.port.value()), "--json",
        ])

    def _read(self):
        self.buffer += bytes(self.process.readAllStandardOutput())
        *lines, self.buffer = self.buffer.split(b"\n")
        for line in lines:
            try:
                event = json.loads(line)
                kind = event.pop("type")
                if kind == "listening":
                    self.bound_to = f"{event['host']}:{event['port']}"
                    self.table.setRowCount(0)
                    self.journey_rows.clear()
                    self.voice_count = self.live_count = self.ack_count = self.total = 0
                    self._update_counts()
                    self.toggle.setText("Stop relay")
                    self.toggle.setEnabled(True)
                    variant(self.toggle, "variant", "danger")
                    self.toggle.setIcon(icon("stop", ROSE))
                    set_badge(self.state, "Listening", "good")
                    self._notify(f"Listening on {self.bound_to} · waiting for A and B.")
                elif kind == "paired":
                    set_badge(self.state, "Pair connected", "good")
                    self._notify(f"A and B are connected to {self.bound_to}.")
                elif kind == "unpaired":
                    self._stop_listener_output()
                    set_badge(self.state, "Listening", "good")
                    self._notify(f"Listening on {self.bound_to} · ready for the next pair.")
                elif kind == "journey":
                    self.journey_rows.append(event["row"])
                    self.export.setEnabled(True)
                elif kind == "shared_audio":
                    self._shared_audio(event["record"])
                elif kind == "frame":
                    frame = RelayFrame(**event)
                    self.table.append(frame)
                    self.voice_count += frame.kind == "Voice"
                    self.live_count += frame.kind == "Live"
                    self.ack_count += frame.kind == "ACK"
                    self.total += frame.frame_bytes
                    self._update_counts()
            except (ValueError, TypeError, KeyError) as error:
                self._notify(f"Relay monitor output was unreadable: {error}", "error")

    def _update_counts(self):
        self.voice_metric.setText(f"{self.voice_count:,}")
        self.live_metric.setText(f"{self.live_count:,}")
        self.ack_metric.setText(f"{self.ack_count:,}")
        self.bytes_metric.setText(f"{self.total:,}")

    def _process_error(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            self._restore("Failed", self.process.errorString(), "error")

    def _finished(self, code, _status):
        self._read()
        if self.stopping or code == 0:
            self._restore("Stopped", "Relay stopped. Captured records are available for export.")
        else:
            detail = bytes(self.process.readAllStandardError()).decode("utf-8", "replace").strip().splitlines()
            self._restore("Failed", detail[-1] if detail else f"Relay exited with code {code}.", "error")

    def _restore(self, state, message, kind="hint"):
        self._stop_listener_output()
        self.host.setEnabled(True)
        self.port.setEnabled(True)
        self.toggle.setEnabled(True)
        self.toggle.setText("Start relay")
        self.toggle.setIcon(icon("link", "#142b23"))
        variant(self.toggle, "variant", "primary")
        set_badge(self.state, state, "bad" if kind == "error" else "neutral")
        self._notify(message, kind)
        self.export.setEnabled(bool(self.journey_rows))

    def _export(self):
        path, _ = QFileDialog.getSaveFileName(self, "Export relay journey", "M.csv", "CSV (*.csv)")
        if path:
            try:
                with open(path, "w", newline="", encoding="utf-8") as output:
                    write_csv(output, self.journey_rows)
            except OSError as error:
                self._notify(str(error), "error")
            else:
                self._notify("Relay journey exported.")

    def shutdown(self):
        self.listener_timer.stop()
        self._stop_listener_output()
        if self.process.state() != QProcess.ProcessState.NotRunning:
            self.stopping = True
            self.process.kill()
            self.process.waitForFinished(3000)


class LocalLab(QWidget):
    sample_requested = Signal()

    def __init__(self):
        super().__init__()
        self.queue = queue.Queue()
        self.audio = queue.Queue()
        self.playback = Playback(self.audio)
        self.result = None
        self.running = False
        self.bound_to = ""
        body = QVBoxLayout(self)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.viewport().setAutoFillBackground(False)
        body.addWidget(scroll)
        content = QWidget()
        scroll.setWidget(content)
        content.setAutoFillBackground(False)
        content_box = QVBoxLayout(content)
        content_box.setContentsMargins(0, 0, 2, 0)
        content_box.setSpacing(13)
        controls = panel()
        toolbar = section(controls, (17, 13, 17, 13))
        line = QHBoxLayout()
        line.addWidget(label("Local TCP rehearsal", "heading"))
        line.addStretch()
        self.export = action("Export evidence", "quiet", "export")
        self.export.setEnabled(False)
        self.export.clicked.connect(self._export)
        line.addWidget(self.export)
        self.run = action("Run rehearsal", "primary", "play")
        self.run.clicked.connect(self.run_demo)
        line.addWidget(self.run)
        toolbar.addLayout(line)
        self.status = label("Send two synthetic 60-second notes through a keyless TCP relay on this computer.",
                            "hint", True)
        toolbar.addWidget(self.status)
        content_box.addWidget(controls)

        columns = QHBoxLayout()
        columns.setSpacing(13)
        left = QVBoxLayout()
        right = QVBoxLayout()
        left.setSpacing(13)
        right.setSpacing(13)
        columns.addLayout(left, 6)
        columns.addLayout(right, 5)
        content_box.addLayout(columns, 1)

        topology = panel("journeyPanel")
        route_area = section(topology)
        heading = QHBoxLayout()
        heading.addWidget(label("Rehearsal topology", "heading"))
        heading.addStretch()
        heading.addWidget(badge("Loopback only", "accent"))
        route_area.addLayout(heading)
        self.route = Route(big=True)
        self.route.set_route(bilateral=True)
        route_area.addWidget(self.route)
        numbers = QHBoxLayout()
        self.notes_metric = metric(numbers, "VERIFIED NOTES")
        self.overhead_metric = metric(numbers, "RECORD OVERHEAD")
        self.ack_metric = metric(numbers, "VERIFIED ACKS")
        route_area.addLayout(numbers)
        left.addWidget(topology)

        exchanges = panel()
        checks = section(exchanges)
        title = QHBoxLayout()
        title.addWidget(label("Verified exchanges", "heading"))
        title.addStretch()
        sample = action("Load sample in studio", "small", "wave")
        sample.clicked.connect(self.sample_requested)
        title.addWidget(sample)
        checks.addLayout(title)
        self.proofs = []
        for direction in ("A → M → B", "B → M → A"):
            row = panel("inset")
            box = section(row, (10, 8, 10, 8))
            box.setSpacing(3)
            summary = QHBoxLayout()
            summary.addWidget(label(direction, "subheading"))
            summary.addStretch()
            receipt = badge("Pending")
            summary.addWidget(receipt)
            box.addLayout(summary)
            detail = label("Waiting for a protected note.", "hint", True)
            box.addWidget(detail)
            digest = label("", "mono")
            digest.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            digest.hide()
            box.addWidget(digest)
            checks.addWidget(row)
            self.proofs.append((receipt, detail, digest))
        left.addWidget(exchanges, 1)

        visible = panel()
        observation = section(visible)
        observation.addWidget(label("Passive relay log", "heading"))
        self.relay_state = label("Actual forwarded frames appear here during the run.", "hint", True)
        observation.addWidget(self.relay_state)
        passive = QHBoxLayout()
        passive.addWidget(label("Passive audio demo", "subheading"))
        passive.addStretch()
        self.passive_button = action("Play test speech", "small", "play")
        self.passive_button.clicked.connect(self._toggle_passive)
        passive.addWidget(self.passive_button)
        observation.addLayout(passive)
        self.passive_status = label("M plays a built-in voice sample with its own demo keys.", "hint", True)
        observation.addWidget(self.passive_status)
        self.frames = FrameTable(compact=True)
        observation.addWidget(self.frames, 1)
        right.addWidget(visible, 1)

        integrity = panel()
        proof = section(integrity)
        title = QHBoxLayout()
        title.addWidget(label("Active MITM check", "heading"))
        title.addStretch()
        self.relay_control = badge("Pending")
        title.addWidget(self.relay_control)
        proof.addLayout(title)
        self.relay_control_text = label(
            "B checks a synthetic live block on private rehearsal links from A through M.", "muted", True
        )
        proof.addWidget(self.relay_control_text)
        self.relay_control_digests = label("", "mono", True)
        self.relay_control_digests.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.relay_control_digests.hide()
        proof.addWidget(self.relay_control_digests)

        wrong_key = QHBoxLayout()
        wrong_key.addWidget(label("Wrong-key control", "subheading"))
        wrong_key.addStretch()
        self.control = badge("Pending")
        wrong_key.addWidget(self.control)
        proof.addLayout(wrong_key)
        self.control_text = label(
            "A separate local receiver checks a protected rehearsal record using a different key.", "muted", True
        )
        proof.addWidget(self.control_text)
        right.addWidget(integrity)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._poll)
        self.timer.start(60)

    def _info(self, message, kind="hint"):
        self.status.setText(message)
        variant(self.status, "look", kind)

    def _passive_idle(self, message, kind="hint"):
        self.playback.stop()
        self.passive_button.setText("Play test speech")
        self.passive_button.setIcon(icon("play", MINT))
        self.passive_button.setEnabled(True)
        self.passive_status.setText(message)
        variant(self.passive_status, "look", kind)

    def _toggle_passive(self):
        if self.playback.current:
            self._passive_idle("Test playback stopped.")
            return
        self.passive_button.setEnabled(False)
        self.passive_button.setText("Verifying…")
        self.passive_status.setText("Verifying the protected speech with demo keys.")
        variant(self.passive_status, "look", "hint")

        def verify():
            try:
                self.queue.put(("passive_ready", open_passive_demo()))
            except (EOFError, OSError, ValueError, RuntimeError) as error:
                self.queue.put(("passive_error", str(error)))

        threading.Thread(target=verify, daemon=True).start()

    def run_demo(self):
        if self.running:
            return
        self.running = True
        self.result = None
        self.run.setEnabled(False)
        self.run.setText("Running…")
        self.export.setEnabled(False)
        self.frames.setRowCount(0)
        self.route.set_route(status="warm", bilateral=True)
        self.notes_metric.setText("0 / 2")
        self.overhead_metric.setText("—")
        self.ack_metric.setText("0 / 2")
        for receipt, label_, digest in self.proofs:
            set_badge(receipt, "Pending")
            label_.setText("Waiting for a protected note.")
            digest.hide()
        set_badge(self.relay_control, "Pending")
        self.relay_control_text.setText("M will receive and change a synthetic rehearsal record.")
        self.relay_control_digests.hide()
        set_badge(self.control, "Pending")
        self.control_text.setText("Checking a protected rehearsal record with a different key.")
        self._info("Starting two endpoints and a keyless relay.")

        def run():
            try:
                result = run_rehearsal(
                    lambda phase, description: self.queue.put((phase, description)),
                    lambda frame: self.queue.put(("frame", frame)),
                )
                self.queue.put(("complete", result))
            except (OSError, ValueError, RuntimeError) as error:
                self.queue.put(("error", str(error)))

        threading.Thread(target=run, daemon=True).start()

    def _poll(self):
        while not self.queue.empty():
            kind, value = self.queue.get_nowait()
            if kind == "frame":
                self.frames.append(value)
            elif kind == "passive_ready":
                self.passive_button.setText("Stop test speech")
                self.passive_button.setIcon(icon("stop", MINT))
                self.passive_button.setEnabled(True)
                self.passive_status.setText(f"Verified {value.seconds:.1f} s of speech. Playing test audio.")
                self.playback.start(value)
            elif kind == "passive_error":
                self._passive_idle(value, "error")
            elif kind == "relay":
                self.bound_to = value
                text = f"M is listening on {value}."
                self.relay_state.setText(text)
                self._info(text)
            elif kind == "paired":
                self._info(value)
            elif kind in ("A", "B"):
                self._info(value)
                set_badge(self.proofs[kind == "B"][0], "Verified", "good")
                self.notes_metric.setText("1 / 2" if kind == "A" else "2 / 2")
                self.ack_metric.setText("1 / 2" if kind == "A" else "2 / 2")
            elif kind == "integrity":
                set_badge(self.control, "Rejected", "good")
                self.control_text.setText(value)
            elif kind == "complete":
                self.finish(value)
            elif kind == "error":
                self._info(value, "error")
                self.route.set_route(status="bad", bilateral=True)
                self.running = False
                self.run.setEnabled(True)
                self.run.setText("Run again")
        while not self.audio.empty():
            ticket, kind, data = self.audio.get_nowait()
            if ticket is not self.playback.current:
                continue
            if kind == "error":
                self._passive_idle(f"Playback could not start: {data}", "error")
            elif kind == "finished":
                self._passive_idle("Verified test speech played.")

    def finish(self, result):
        self.result = result
        self.running = False
        self.run.setEnabled(True)
        self.run.setText("Run again")
        self.export.setEnabled(True)
        self._info("Both notes verified. B rejected the altered live block and verified the following block.")
        self.relay_state.setText(f"Captured {len(result.frames)} frames on {self.bound_to}.")
        self.route.set_route(status="good", bilateral=True)
        first = result.exchanges[0]
        self.overhead_metric.setText(f"+{first.record_bytes - first.wav_bytes:,} B")
        for exchange, (receipt, detail, digest) in zip(result.exchanges, self.proofs, strict=True):
            set_badge(receipt, f"ACK {exchange.ack_ms:.1f} ms", "good")
            detail.setText(f"60 s  ·  {exchange.wav_bytes:,} B WAV  ·  SHA-256 matched")
            digest.setText(f"{exchange.digest[:32]}\n{exchange.digest[32:]}")
            digest.setToolTip(exchange.digest)
            digest.show()
        integrity = result.relay_integrity
        set_badge(self.relay_control, "Rejected at B", "good")
        self.relay_control_text.setText(
            "B discarded the altered block at the HMAC check and verified the next authentic audio block."
        )
        self.relay_control_digests.setText(
            f"A sent      {integrity.original_digest[:16]}…\n"
            f"M forwarded {integrity.forwarded_digest[:16]}…"
        )
        self.relay_control_digests.setToolTip(
            f"A sent: {integrity.original_digest}\nM forwarded: {integrity.forwarded_digest}"
        )
        self.relay_control_digests.show()

    def _export(self):
        if self.result is None:
            return
        path, _ = QFileDialog.getSaveFileName(self, "Export rehearsal evidence",
                                               "VoiceLink_rehearsal.zip", "ZIP (*.zip)")
        if path:
            try:
                export_rehearsal(self.result, path)
            except (OSError, ValueError) as error:
                self._info(str(error), "error")
            else:
                self._info("Evidence ZIP contains A, M and B logs, the merged timeline and the summary.")

    def shutdown(self):
        self.timer.stop()
        self.playback.stop()
