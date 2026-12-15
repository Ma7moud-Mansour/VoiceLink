"""The live relay monitor and the local rehearsal workbench."""
import base64
import json
import queue
import sys
import tempfile
import threading
from pathlib import Path

from PySide6.QtCore import QProcess, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QAbstractItemView, QButtonGroup, QDoubleSpinBox, QFileDialog, QFormLayout, QHBoxLayout, QHeaderView,
    QLineEdit, QScrollArea, QSpinBox, QStackedWidget, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from cryptography.hazmat.primitives.asymmetric import rsa

from desktop_theme import (
    AMBER, LILAC, MINT, ROSE, ComboBox, Route, action, badge, icon, label, panel, set_badge, variant,
)
from endpoint import Capture, Clip, LiveOutput, Playback, read_key
from evidence import write_csv
from lab import export_rehearsal, open_passive_demo, run_rehearsal
from listener import InvitedListener
from relay import RelayFrame, normalize_wav_bytes
from voice_cloner import SeedVCCloner, seed_vc_available
from voice_protocol import LIVE_END, LIVE_START, OAEP, RSA_BITS, RSA_EXPONENT, make_wav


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
        self.mitm_key_path = ""
        self.mitm_mode = "keyless"
        self.mitm_decrypted = False
        self.mitm_decrypt_failed = False
        self.mitm_listening = False
        self.mitm_live_output = None
        self.mitm_audio_events = queue.Queue()
        self.mitm_playback = Playback(self.mitm_audio_events)
        self.mitm_playback.device_lock = self.listener_device
        self.last_noise_clip = None
        self.last_plain_clip = None
        self.last_rsa_wrap = None
        self.last_intercept = None
        self._attacker_rsa = None
        self.active_armed = False
        self.active_replace_path = ""
        self.active_replace_b64 = ""
        self.active_replace_name = ""
        self.active_modified_count = 0
        self.last_active_event = None
        self.voice_cloner = SeedVCCloner()
        self.clone_capture = None
        self.clone_busy = False
        self.cloned_clip = None
        self._clone_temp_dir = None
        body = QVBoxLayout(self)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(12)

        top_split = QHBoxLayout()
        top_split.setSpacing(12)

        right_col = QVBoxLayout()
        right_col.setContentsMargins(0, 0, 0, 0)
        right_col.setSpacing(10)
        setup = panel()
        setup_box = section(setup)
        heading = QHBoxLayout()
        heading.addWidget(label("Relay listener", "heading"))
        heading.addStretch()
        self.state = badge("Stopped")
        heading.addWidget(self.state)
        setup_box.addLayout(heading)
        line = QHBoxLayout()
        self.host = QLineEdit("0.0.0.0")
        self.host.setAccessibleName("Relay bind address")
        self.host.setPlaceholderText("Auto (0.0.0.0 — same Wi-Fi)")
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
        self.feedback = label(
            "No IP needed on M — click Start relay on the same Wi-Fi to intercept A ↔ B automatically.",
            "hint", True,
        )
        setup_box.addWidget(self.feedback)
        listen = QHBoxLayout()
        self.listener_status = label("Listen to live microphone audio shared by A.", "hint", True)
        listen.addWidget(self.listener_status, 1)
        self.listener_button = action("Create listener invite…", "secondary", "link")
        self.listener_button.clicked.connect(self._toggle_listener)
        listen.addWidget(self.listener_button)
        setup_box.addLayout(listen)
        right_col.addWidget(setup)

        numbers_top = QHBoxLayout()
        self.voice_metric = metric(numbers_top, "NOTE FRAMES", "0")
        self.live_metric = metric(numbers_top, "LIVE FRAMES", "0")
        right_col.addLayout(numbers_top)
        numbers_bot = QHBoxLayout()
        self.ack_metric = metric(numbers_bot, "ACK FRAMES", "0")
        self.bytes_metric = metric(numbers_bot, "FRAMED BYTES", "0")
        right_col.addLayout(numbers_bot)
        right_col.addStretch(1)

        log = panel()
        box = section(log, (14, 10, 14, 10))
        bar = QHBoxLayout()
        bar.addWidget(label("Observed traffic", "heading"))
        bar.addStretch()
        self.export = action("Export relay CSV", "quiet", "export")
        self.export.setEnabled(False)
        self.export.clicked.connect(self._export)
        bar.addWidget(self.export)
        box.addLayout(bar)
        self.table = FrameTable()
        self.table.setMinimumHeight(140)
        box.addWidget(self.table, 1)

        mitm = panel("journeyPanel")
        mitm.setMinimumWidth(420)
        mitm_box = section(mitm, (16, 13, 16, 13))
        mitm_box.setSpacing(8)

        tabs = QHBoxLayout()
        tabs.setSpacing(6)
        self.mitm_tab_group = QButtonGroup(self)
        self.passive_tab_button = action("Passive MITM", "nav")
        self.active_tab_button = action("Active MITM", "nav")
        for idx, btn in enumerate((self.passive_tab_button, self.active_tab_button)):
            btn.setCheckable(True)
            btn.setStyleSheet("QPushButton { min-height: 32px; padding: 0 12px; text-align: center; }")
            self.mitm_tab_group.addButton(btn, idx)
            tabs.addWidget(btn, 1)
        self.passive_tab_button.setChecked(True)
        mitm_box.addLayout(tabs)

        key_row = QHBoxLayout()
        self.mitm_key_label = label("Mode: Keyless (no endpoint key)", "hint", True)
        key_row.addWidget(self.mitm_key_label, 1)
        self.mitm_key_button = action("Load key…", "small", "folder")
        self.mitm_key_button.setToolTip("Load a compromised 32-byte endpoint key before starting the relay.")
        self.mitm_key_button.clicked.connect(self._toggle_mitm_key)
        key_row.addWidget(self.mitm_key_button)
        mitm_box.addLayout(key_row)

        self.mitm_pages = QStackedWidget()
        self.mitm_tab_group.idClicked.connect(self.mitm_pages.setCurrentIndex)

        # Page 0: Passive MITM
        passive_page = QWidget()
        p_box = QVBoxLayout(passive_page)
        p_box.setContentsMargins(0, 2, 0, 0)
        p_box.setSpacing(8)
        mitm_head = QHBoxLayout()
        mitm_head.addWidget(label("Silent eavesdrop", "subheading"))
        mitm_head.addStretch()
        self.mitm_badge = badge("Silent tap")
        mitm_head.addWidget(self.mitm_badge)
        p_box.addLayout(mitm_head)

        mitm_nums = QHBoxLayout()
        self.mitm_captured_metric = metric(mitm_nums, "INTERCEPTED", "—")
        self.mitm_entropy_metric = metric(mitm_nums, "ENTROPY", "—")
        p_box.addLayout(mitm_nums)

        hex_card = panel("inset")
        hex_box = section(hex_card, (10, 7, 10, 7))
        hex_box.setSpacing(3)
        hex_box.addWidget(label("INTERCEPTED CIPHERTEXT", "caption"))
        self.mitm_hex_label = label("RSA-3072: —\nAES-GCM:  —\nHMAC-256: —", "mono")
        hex_box.addWidget(self.mitm_hex_label)
        p_box.addWidget(hex_card)

        stage_card = panel("inset")
        stage_box = section(stage_card, (10, 7, 10, 7))
        stage_box.setSpacing(3)
        stage_box.addWidget(label("PASSIVE EAVESDROP STATUS", "caption"))
        self.mitm_stage_label = label(
            "Waiting for A ↔ B traffic. Start listening to hear raw ciphertext (noise) first.",
            "hint", True,
        )
        stage_box.addWidget(self.mitm_stage_label)
        p_box.addWidget(stage_card)

        mitm_actions = QHBoxLayout()
        mitm_actions.setSpacing(8)
        self.mitm_listen_button = action("Listen (Noise)", "secondary", "play")
        self.mitm_listen_button.setEnabled(False)
        self.mitm_listen_button.clicked.connect(self._toggle_mitm_listen)
        mitm_actions.addWidget(self.mitm_listen_button, 1)
        self.mitm_decrypt_button = action("Decrypt", "primary", "shield")
        self.mitm_decrypt_button.setEnabled(False)
        self.mitm_decrypt_button.clicked.connect(self._toggle_mitm_decrypt)
        mitm_actions.addWidget(self.mitm_decrypt_button, 1)
        p_box.addLayout(mitm_actions)
        p_box.addStretch()
        self.mitm_pages.addWidget(passive_page)

        # Page 1: Active MITM
        active_page = QWidget()
        a_box = QVBoxLayout(active_page)
        a_box.setContentsMargins(0, 2, 0, 0)
        a_box.setSpacing(6)
        a_head = QHBoxLayout()
        a_head.addWidget(label("In-transit modification", "subheading"))
        a_head.addStretch()
        self.active_badge = badge("Disarmed")
        a_head.addWidget(self.active_badge)
        a_box.addLayout(a_head)

        self.active_mode = ComboBox()
        self.active_mode.setAccessibleName("Active MITM mode")
        self.active_mode.addItem("Tamper ciphertext (HMAC check)", "tamper")
        self.active_mode.addItem("Splice / Cut sender voice", "splice")
        self.active_mode.addItem("Replace with sender WAV", "replace")
        self.active_mode.currentIndexChanged.connect(self._on_active_mode_changed)
        a_box.addWidget(self.active_mode)

        self.active_params = QStackedWidget()
        self.active_params.setMaximumHeight(82)
        tamper_param = QWidget()
        tp_box = QVBoxLayout(tamper_param)
        tp_box.setContentsMargins(0, 0, 0, 0)
        tp_box.addWidget(label("Flips 1 ciphertext byte in transit. Receiver B rejects at HMAC-SHA256.", "hint", True))
        self.active_params.addWidget(tamper_param)

        splice_param = QWidget()
        sp_box = QHBoxLayout(splice_param)
        sp_box.setContentsMargins(0, 0, 0, 0)
        sp_box.setSpacing(8)
        sp_box.addWidget(label("Cut", "hint"))
        self.cut_start = QDoubleSpinBox()
        self.cut_start.setRange(0.0, 59.5)
        self.cut_start.setSingleStep(0.5)
        self.cut_start.setSuffix(" s")
        self.cut_start.setValue(0.0)
        self.cut_start.valueChanged.connect(self._sync_active_config)
        sp_box.addWidget(self.cut_start, 1)
        sp_box.addWidget(label("to", "hint"))
        self.cut_end = QDoubleSpinBox()
        self.cut_end.setRange(0.5, 60.0)
        self.cut_end.setSingleStep(0.5)
        self.cut_end.setSuffix(" s")
        self.cut_end.setValue(1.5)
        self.cut_end.valueChanged.connect(self._sync_active_config)
        sp_box.addWidget(self.cut_end, 1)
        self.active_params.addWidget(splice_param)

        replace_param = QWidget()
        rp_outer = QVBoxLayout(replace_param)
        rp_outer.setContentsMargins(0, 0, 0, 0)
        rp_outer.setSpacing(5)
        rp_box = QHBoxLayout()
        rp_box.setContentsMargins(0, 0, 0, 0)
        rp_box.setSpacing(6)
        self.active_wav_label = label("No sender WAV chosen", "hint", True)
        rp_box.addWidget(self.active_wav_label, 1)
        self.active_use_captured = action("Use captured", "small", "wave")
        self.active_use_captured.setToolTip("Use the last decrypted voice note from A/B as replacement audio.")
        self.active_use_captured.clicked.connect(self._use_captured_wav)
        rp_box.addWidget(self.active_use_captured)
        self.active_wav_button = action("Choose WAV…", "small", "folder")
        self.active_wav_button.clicked.connect(self._choose_replace_wav)
        rp_box.addWidget(self.active_wav_button)
        rp_outer.addLayout(rp_box)

        vc_box = QHBoxLayout()
        vc_box.setContentsMargins(0, 0, 0, 0)
        vc_box.setSpacing(6)
        self.clone_record_button = action("Record & Clone (Seed-VC)", "secondary", "mic")
        self.clone_record_button.setToolTip(
            "Record M's voice on the mic and convert it into A's voice using Seed-VC (uses A's captured voice or chosen WAV as reference)."
        )
        self.clone_record_button.clicked.connect(self._toggle_clone_record)
        vc_box.addWidget(self.clone_record_button, 1)
        self.clone_preview_button = action("Preview", "small", "play")
        self.clone_preview_button.setEnabled(False)
        self.clone_preview_button.setToolTip("Play the cloned replacement audio before arming the attack.")
        self.clone_preview_button.clicked.connect(self._preview_cloned_wav)
        vc_box.addWidget(self.clone_preview_button)
        rp_outer.addLayout(vc_box)
        self.active_params.addWidget(replace_param)
        a_box.addWidget(self.active_params)

        a_nums = QHBoxLayout()
        for title_text, attr, init in (("MODIFIED", "active_count_metric", "0"),
                                       ("LAST TARGET", "active_target_metric", "—")):
            tile = panel("inset")
            t_box = section(tile, (10, 6, 10, 6))
            t_box.setSpacing(2)
            t_box.addWidget(label(title_text, "caption"))
            val = label(init, "subheading")
            t_box.addWidget(val)
            setattr(self, attr, val)
            a_nums.addWidget(tile, 1)
        a_box.addLayout(a_nums)

        fp_card = panel("inset")
        fp_box = section(fp_card, (10, 6, 10, 6))
        fp_box.setSpacing(2)
        fp_box.addWidget(label("FINGERPRINT COMPARISON (SHA-256)", "caption"))
        self.active_fp_label = label("From A:    —\nSent to B: —", "mono")
        fp_box.addWidget(self.active_fp_label)
        a_box.addWidget(fp_card)

        a_status_card = panel("inset")
        a_status_box = section(a_status_card, (10, 6, 10, 6))
        a_status_box.setSpacing(2)
        a_status_box.addWidget(label("ACTIVE ATTACK RESULT", "caption"))
        self.active_detail_label = label(
            "Select a mode and click Arm attack to modify A → B audio in transit.", "hint", True
        )
        a_status_box.addWidget(self.active_detail_label)
        a_box.addWidget(a_status_card)

        self.active_arm_button = action("Arm active attack", "primary", "shield")
        self.active_arm_button.clicked.connect(self._toggle_active_arm)
        a_box.addWidget(self.active_arm_button)
        a_box.addStretch()
        self.mitm_pages.addWidget(active_page)

        mitm_box.addWidget(self.mitm_pages, 1)
        top_split.addLayout(right_col, 4)
        top_split.addWidget(mitm, 6)
        body.addLayout(top_split, 6)
        body.addWidget(log, 4)
        self.listener_timer = QTimer(self)
        self.listener_timer.timeout.connect(self._poll_listener)
        self.listener_timer.start(60)

    def _notify(self, text, kind="hint"):
        self.feedback.setText(text)
        variant(self.feedback, "look", kind)

    def set_mitm_key(self, path):
        """Load or clear a compromised 32-byte key for silent handshake interception."""
        if not path:
            self.mitm_key_path = ""
            self.mitm_key_label.setText("Mode: Keyless (no endpoint key)")
            self.mitm_key_button.setText("Load key…")
            return
        read_key(path)
        self.mitm_key_path = str(path)
        self.mitm_key_label.setText(f"Key loaded: {Path(path).name}")
        self.mitm_key_button.setText("Clear key")

    def _toggle_mitm_key(self):
        if self.mitm_key_path:
            self.set_mitm_key("")
            return
        default = str(Path(__file__).with_name("endpoint.key"))
        path, _ = QFileDialog.getOpenFileName(
            self, "Choose compromised endpoint key", default, "Endpoint keys (*.key);;All files (*)"
        )
        if not path:
            return
        try:
            self.set_mitm_key(path)
        except (OSError, ValueError) as error:
            self._notify(str(error), "error")

    def _stop_mitm_audio(self):
        self.mitm_listening = False
        self.mitm_playback.stop()
        if self.mitm_live_output:
            self.mitm_live_output.stop()
            self.mitm_live_output = None
        self._refresh_mitm_controls()

    def _reset_mitm_state(self, clear_capture=False):
        self._stop_mitm_audio()
        self.mitm_decrypted = False
        self.mitm_decrypt_failed = False
        self.mitm_mode = "keyless"
        if clear_capture:
            self.last_noise_clip = None
            self.last_plain_clip = None
            self.last_rsa_wrap = None
            self.last_intercept = None
            self.mitm_captured_metric.setText("—")
            self.mitm_entropy_metric.setText("—")
            self.mitm_hex_label.setText("RSA-3072: —\nAES-GCM:  —\nHMAC-256: —")
            self.mitm_stage_label.setText(
                "Waiting for A ↔ B traffic. Start listening to hear raw ciphertext (noise) first."
            )
            set_badge(self.mitm_badge, "Silent tap")
        self._refresh_mitm_controls()

    def _refresh_mitm_controls(self):
        has_data = self.last_intercept is not None
        running = self.process.state() != QProcess.ProcessState.NotRunning
        self.mitm_key_button.setEnabled(not running)
        self.mitm_listen_button.setEnabled(running or self.last_noise_clip is not None)
        self.mitm_decrypt_button.setEnabled(has_data)
        if self.mitm_listening:
            self.mitm_listen_button.setText("Stop audio")
            variant(self.mitm_listen_button, "variant", "danger")
            self.mitm_listen_button.setIcon(icon("stop", ROSE))
        else:
            label_text = "Listen (Clear)" if self.mitm_decrypted else "Listen (Noise)"
            self.mitm_listen_button.setText(label_text)
            variant(self.mitm_listen_button, "variant", "secondary")
            self.mitm_listen_button.setIcon(icon("play", MINT if self.mitm_decrypted else AMBER))
        if self.mitm_decrypted:
            self.mitm_decrypt_button.setText("Back to noise")
            variant(self.mitm_decrypt_button, "variant", "quiet")
            self.mitm_decrypt_button.setIcon(icon("shield", AMBER))
        else:
            self.mitm_decrypt_button.setText("Decrypt")
            variant(self.mitm_decrypt_button, "variant", "primary")
            self.mitm_decrypt_button.setIcon(icon("shield", "#ffffff"))

    def _toggle_mitm_listen(self):
        if self.mitm_listening:
            self._stop_mitm_audio()
            return
        self.mitm_listening = True
        clip = self.last_plain_clip if (self.mitm_decrypted and self.last_plain_clip) else self.last_noise_clip
        if clip is not None and self.mitm_live_output is None:
            self.mitm_playback.start(clip)
        self._refresh_mitm_controls()

    def _toggle_mitm_decrypt(self):
        if self.last_intercept is None:
            return
        if self.mitm_decrypted:
            self.mitm_decrypted = False
            set_badge(self.mitm_badge, "Encrypted (Noise)", "warm")
            self.mitm_stage_label.setText(
                "Stage 1 · Switched back to raw ciphertext\nAudio output: static noise (unintelligible)"
            )
            if self.mitm_listening and self.last_noise_clip is not None and self.mitm_live_output is None:
                self.mitm_playback.start(self.last_noise_clip)
            self._refresh_mitm_controls()
            return

        can_decrypt = (
            self.mitm_mode in ("compromised", "keyless_rsa_mitm")
            and (self.last_plain_clip is not None or self.last_intercept.get("decrypted"))
        )
        if can_decrypt:
            self.mitm_decrypted = True
            self.mitm_decrypt_failed = False
            set_badge(self.mitm_badge, "Decrypted (Clear)", "accent")
            if self.mitm_mode == "keyless_rsa_mitm":
                self.mitm_stage_label.setText(
                    "Stage 2 · Keyless RSA-MITM succeeded (NO key needed!)\n"
                    "Unauthenticated RSA key swap → clear recovered voice"
                )
            else:
                self.mitm_stage_label.setText(
                    "Stage 2 · Decryption succeeded (HMAC OK · RSA OK · AES OK)\n"
                    "Audio output: clear recovered voice (A & B unaware)"
                )
            if self.last_plain_clip is not None and self.mitm_live_output is None:
                self.mitm_listening = True
                self.mitm_playback.start(self.last_plain_clip)
        else:
            # Verify genuine cryptographic failure with an unrelated attacker RSA key.
            self.mitm_decrypt_failed = True
            rsa_reason = "Decryption failed"
            if self.last_rsa_wrap:
                if self._attacker_rsa is None:
                    self._attacker_rsa = rsa.generate_private_key(
                        public_exponent=RSA_EXPONENT, key_size=RSA_BITS
                    )
                try:
                    self._attacker_rsa.decrypt(self.last_rsa_wrap, OAEP)
                except ValueError as error:
                    rsa_reason = str(error)
            set_badge(self.mitm_badge, "Confidentiality held", "good")
            reason = ("Loaded key did not match A & B — use the same endpoint.key" if self.mitm_mode == "key_mismatch"
                      else "No key loaded — load endpoint.key before Start relay to decrypt")
            self.mitm_stage_label.setText(
                f"HMAC-SHA256: FAILED ({reason})\n"
                f"RSA-3072-OAEP: FAILED ({rsa_reason})\n"
                "AES-256-GCM: BLOCKED · Listening remains noise only"
            )
        self._refresh_mitm_controls()

    def _on_intercepted(self, info):
        self.last_intercept = info
        cipher_bytes = info["cipher_bytes"]
        self.mitm_captured_metric.setText(f"{cipher_bytes:,} B")
        self.mitm_entropy_metric.setText(f"{info['entropy']:.3f} b/B")
        self.mitm_hex_label.setText(
            f"RSA-3072: {info['rsa_hex']}…\n"
            f"AES-GCM:  {info['cipher_hex']}…\n"
            f"HMAC-256: {info['hmac_hex']}…"
        )
        if "rsa_wrap" in info:
            self.last_rsa_wrap = base64.b64decode(info["rsa_wrap"])
        if not self.mitm_decrypted and not self.mitm_decrypt_failed:
            set_badge(self.mitm_badge, "Encrypted (Noise)", "warm")
            self.mitm_stage_label.setText(
                f"Stage 1 · Intercepted {info['sender']} → {info['recipient']} {info['kind']} (no consent)\n"
                "Audio output: raw ciphertext static noise. Click Decrypt to attempt recovery."
            )

        kind = info["kind"]
        if kind == "Voice":
            if "noise_pcm" in info:
                self.last_noise_clip = Clip.from_wav(make_wav(base64.b64decode(info["noise_pcm"])))
            if "plain_wav" in info:
                self.last_plain_clip = Clip.from_wav(base64.b64decode(info["plain_wav"]))
            else:
                self.last_plain_clip = None
            if self.mitm_listening and self.mitm_live_output is None:
                clip = self.last_plain_clip if (self.mitm_decrypted and self.last_plain_clip) else self.last_noise_clip
                if clip is not None:
                    self.mitm_playback.start(clip)
        elif kind == "Live":
            phase = info.get("live_phase")
            if phase == "start":
                if self.mitm_live_output:
                    self.mitm_live_output.stop()
                    self.mitm_live_output = None
                if self.mitm_listening:
                    self.mitm_playback.stop()
                    self.mitm_live_output = LiveOutput(
                        b"\x00" * 16, info["sender"], "M", b"\x00" * 16,
                        self.listener_events, self.listener_device,
                    )
                    self.mitm_live_output.start()
            elif phase == "pcm":
                if self.mitm_listening:
                    if self.mitm_live_output is None:
                        self.mitm_playback.stop()
                        self.mitm_live_output = LiveOutput(
                            b"\x00" * 16, info["sender"], "M", b"\x00" * 16,
                            self.listener_events, self.listener_device,
                        )
                        self.mitm_live_output.start()
                    use_plain = self.mitm_decrypted and "plain_pcm" in info
                    chunk = base64.b64decode(info["plain_pcm"] if use_plain else info["noise_pcm"])
                    self.mitm_live_output.add(chunk)
            elif phase == "end":
                if self.mitm_live_output:
                    self.mitm_live_output.finish()
        self._refresh_mitm_controls()

    def set_active_replace_wav(self, path):
        self.active_replace_b64 = ""
        self.active_replace_name = ""
        if not path:
            self.active_replace_path = ""
            self.active_wav_label.setText("No sender WAV chosen")
        else:
            raw = Path(path).read_bytes()
            norm_wav, _ = normalize_wav_bytes(raw)
            clip = Clip.from_wav(norm_wav)
            self.active_replace_path = str(path)
            self.active_replace_name = Path(path).name
            self.cloned_clip = clip
            self.clone_preview_button.setEnabled(True)
            self.active_wav_label.setText(f"{self.active_replace_name} ({clip.seconds:.1f} s)")
        self._sync_active_config()

    def _preview_cloned_wav(self):
        if self.cloned_clip is not None:
            self.mitm_playback.start(self.cloned_clip)

    def _toggle_clone_record(self):
        if self.clone_busy:
            return
        if self.clone_capture is None:
            if not seed_vc_available():
                self.active_detail_label.setText(
                    "Seed-VC is not installed yet (.venv-vc and seed-vc/ required)."
                )
                return
            if self.last_plain_clip is None and not self.active_replace_path:
                self.active_detail_label.setText(
                    "Need a reference voice of A first: have A send a note (with MITM active) or click Choose WAV…."
                )
                return
            try:
                self.clone_capture = Capture(None)
            except RuntimeError as error:
                self.active_detail_label.setText(f"Microphone error: {error}")
                return
            self.clone_record_button.setText("Stop & Clone (Seed-VC)")
            variant(self.clone_record_button, "variant", "danger")
            self.clone_record_button.setIcon(icon("stop", ROSE))
            self.active_detail_label.setText("Recording M's voice… Speak the fake phrase, then click Stop & Clone.")
            return

        # Stop recording and launch Seed-VC conversion on a background thread.
        try:
            source_clip = self.clone_capture.end()
        except (RuntimeError, ValueError) as error:
            self.clone_capture = None
            self._reset_clone_button()
            self.active_detail_label.setText(f"Recording failed: {error}")
            return
        self.clone_capture = None
        self.clone_busy = True
        self.clone_record_button.setEnabled(False)
        self.clone_record_button.setText("Cloning…")
        variant(self.clone_record_button, "variant", "quiet")

        if self._clone_temp_dir is None:
            self._clone_temp_dir = Path(tempfile.mkdtemp(prefix="voicelink-vc-"))
        source_path = self._clone_temp_dir / "m_source.wav"
        target_path = self._clone_temp_dir / "a_reference.wav"
        output_path = self._clone_temp_dir / "cloned_as_a.wav"
        source_path.write_bytes(source_clip.wav)
        if self.last_plain_clip is not None:
            target_path.write_bytes(self.last_plain_clip.wav)
        else:
            ref_wav, _ = normalize_wav_bytes(Path(self.active_replace_path).read_bytes())
            target_path.write_bytes(ref_wav)

        def run_clone():
            try:
                out, secs, elapsed = self.voice_cloner.clone(
                    source_path,
                    target_path,
                    output_path,
                    on_status=lambda msg: self.listener_events.put(("vc", "status", msg)),
                )
                self.listener_events.put(("vc", "done", (out.read_bytes(), secs, elapsed)))
            except Exception as error:
                self.listener_events.put(("vc", "error", str(error)))

        threading.Thread(target=run_clone, daemon=True).start()

    def _reset_clone_button(self):
        self.clone_busy = False
        self.clone_record_button.setEnabled(True)
        self.clone_record_button.setText("Record & Clone (Seed-VC)")
        variant(self.clone_record_button, "variant", "secondary")
        self.clone_record_button.setIcon(icon("mic", MINT))

    def _use_captured_wav(self):
        if self.last_plain_clip is None:
            self.active_detail_label.setText(
                "No decrypted voice note captured yet. Load endpoint.key before Start relay, then have A send a note."
            )
            return
        self.active_replace_path = ""
        self.active_replace_b64 = base64.b64encode(self.last_plain_clip.wav).decode("ascii")
        self.active_replace_name = "captured_sender.wav"
        self.active_wav_label.setText(f"Captured voice ({self.last_plain_clip.seconds:.1f} s)")
        self.active_detail_label.setText("Loaded sender's captured voice. Click Arm active attack to inject it live or in notes.")
        self._sync_active_config()

    def _choose_replace_wav(self):
        default = str(Path(__file__).with_name("assets") / "passive_demo.wav")
        path, _ = QFileDialog.getOpenFileName(
            self, "Choose replacement WAV in sender voice", default, "WAV audio (*.wav)"
        )
        if not path:
            return
        try:
            self.set_active_replace_wav(path)
        except (OSError, ValueError) as error:
            self.active_detail_label.setText(f"WAV error: {error}")
            self._notify(str(error), "error")

    def _on_active_mode_changed(self, index):
        self.active_params.setCurrentIndex(index)
        self._refresh_active_controls()
        self._sync_active_config()

    def _toggle_active_arm(self):
        self.active_armed = not self.active_armed
        self._refresh_active_controls()
        self._sync_active_config()

    def _refresh_active_controls(self):
        mode = self.active_mode.currentData()
        if self.active_armed:
            label_map = {"tamper": "Armed (Tamper)", "splice": "Armed (Splice)", "replace": "Armed (Replace)"}
            tone = "warm" if mode == "tamper" else "bad"
            set_badge(self.active_badge, label_map.get(mode, "Armed"), tone)
            self.active_arm_button.setText("Disarm attack")
            variant(self.active_arm_button, "variant", "danger")
            self.active_arm_button.setIcon(icon("stop", ROSE))
            if mode in ("splice", "replace") and self.mitm_mode not in ("compromised", "keyless_rsa_mitm"):
                self.active_detail_label.setText(
                    "Needs Unauthenticated RSA mode on A & B OR Load key… (endpoint.key) before Start relay."
                )
            elif mode == "replace" and not self.active_replace_path and not self.active_replace_b64:
                self.active_detail_label.setText(
                    "Choose a WAV file (or click Use captured) so M has audio to inject."
                )
        else:
            set_badge(self.active_badge, "Disarmed", "neutral")
            self.active_arm_button.setText("Arm active attack")
            variant(self.active_arm_button, "variant", "primary")
            self.active_arm_button.setIcon(icon("shield", "#ffffff"))

    def _sync_active_config(self, *_unused):
        if self.process.state() != QProcess.ProcessState.Running:
            return
        payload = {
            "cmd": "active_config",
            "mode": self.active_mode.currentData() if self.active_armed else "off",
            "armed": self.active_armed,
            "cut_start_s": self.cut_start.value(),
            "cut_end_s": max(self.cut_start.value(), self.cut_end.value()),
            "replace_path": self.active_replace_path,
            "replace_wav_b64": self.active_replace_b64,
            "replace_name": self.active_replace_name,
        }
        self.process.write((json.dumps(payload) + "\n").encode("utf-8"))

    def _on_active_event(self, info):
        self.last_active_event = info
        blocked = info.get("blocked", False)
        if not blocked:
            self.active_modified_count += 1
            self.active_count_metric.setText(f"{self.active_modified_count:,}")
            self.active_target_metric.setText(f"{info['sender']} → {info['recipient']} · {info['kind']}")
            orig = info.get("orig_sha256", "")
            mod = info.get("mod_sha256", "")
            if orig and mod:
                self.active_fp_label.setText(f"From A:    {orig[:16]}…\nSent to B: {mod[:16]}…")
            set_badge(self.active_badge, "Modified in transit" if info["mode"] != "tamper" else "Tampered",
                      "warm" if info["mode"] == "tamper" else "bad")
        else:
            set_badge(self.active_badge, "Blocked (No key)", "good")
        self.active_detail_label.setText(info.get("detail", ""))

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
            elif worker == "vc":
                if kind == "status":
                    self.active_detail_label.setText(value)
                elif kind == "done":
                    wav_bytes, secs, elapsed = value
                    self._reset_clone_button()
                    self.cloned_clip = Clip.from_wav(wav_bytes)
                    self.clone_preview_button.setEnabled(True)
                    self.active_replace_path = ""
                    self.active_replace_b64 = base64.b64encode(wav_bytes).decode("ascii")
                    self.active_replace_name = "seed_vc_cloned.wav"
                    self.active_wav_label.setText(f"Seed-VC cloned ({secs:.1f} s)")
                    self.active_detail_label.setText(
                        f"Seed-VC cloned M → A ({secs:.1f} s) in {elapsed:.1f} s! Click Preview or Arm active attack."
                    )
                    self._sync_active_config()
                elif kind == "error":
                    self._reset_clone_button()
                    self.active_detail_label.setText(f"Seed-VC error: {value}")
            elif worker is self.mitm_live_output:
                if kind in ("error", "finished"):
                    self.mitm_live_output = None
                if kind == "error":
                    self._notify(f"Passive monitor speaker stopped: {value}", "error")
        while not self.mitm_audio_events.empty():
            ticket, kind, value = self.mitm_audio_events.get_nowait()
            if ticket is not self.mitm_playback.current:
                continue
            if kind == "error":
                self._notify(f"Passive audio playback error: {value}", "error")
                self._stop_mitm_audio()
            elif kind == "finished":
                self.mitm_playback.current = None
                if self.mitm_live_output is None and self.process.state() == QProcess.ProcessState.NotRunning:
                    self.mitm_listening = False
                    self._refresh_mitm_controls()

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
        host = self.host.text().strip() or "0.0.0.0"
        self.buffer = b""
        self.stopping = False
        self.export.setEnabled(False)
        self.toggle.setEnabled(False)
        self.host.setEnabled(False)
        self.port.setEnabled(False)
        self.mitm_key_button.setEnabled(False)
        set_badge(self.state, "Starting", "warm")
        self._notify("Opening the local TCP listener.")
        command = [
            "-u", str(Path(__file__).with_name("relay.py")), "--host", host, "--port",
            str(self.port.value()), "--json",
        ]
        if self.mitm_key_path:
            command.extend(["--mitm-key", self.mitm_key_path])
        self.process.start(sys.executable, command)

    def _read(self):
        self.buffer += bytes(self.process.readAllStandardOutput())
        *lines, self.buffer = self.buffer.split(b"\n")
        for line in lines:
            try:
                event = json.loads(line)
                kind = event.pop("type")
                if kind == "listening":
                    lan_ip = event.get("lan_ip") or event["host"]
                    self.bound_to = f"{lan_ip}:{event['port']}"
                    discovery_note = " · Wi-Fi auto-discovery active" if event.get("discovery_active") else ""
                    self.table.setRowCount(0)
                    self.journey_rows.clear()
                    self.voice_count = self.live_count = self.ack_count = self.total = 0
                    self.active_modified_count = 0
                    self.last_active_event = None
                    self.active_count_metric.setText("0")
                    self.active_target_metric.setText("—")
                    self.active_fp_label.setText("From A:    —\nSent to B: —")
                    self._update_counts()
                    self._reset_mitm_state(clear_capture=True)
                    self._sync_active_config()
                    self.toggle.setText("Stop relay")
                    self.toggle.setEnabled(True)
                    variant(self.toggle, "variant", "danger")
                    self.toggle.setIcon(icon("stop", ROSE))
                    set_badge(self.state, "Listening", "good")
                    self._notify(f"Listening on {self.bound_to}{discovery_note} · waiting for A and B.")
                elif kind == "paired":
                    self.mitm_mode = event.get("mitm_mode", "keyless")
                    self.mitm_decrypt_failed = False
                    set_badge(self.state, "Pair connected", "good")
                    if self.mitm_mode == "keyless_rsa_mitm":
                        self.mitm_key_label.setText("Keyless RSA-MITM active (unauthenticated handshake)")
                        self._notify(f"A and B paired in Unauthenticated RSA mode — M intercepted with NO key!")
                    elif self.mitm_mode == "compromised":
                        self.mitm_key_label.setText(f"Key matched handshake: {Path(self.mitm_key_path).name}")
                        self._notify(f"A and B are connected to {self.bound_to} (MITM key matched).")
                    elif self.mitm_mode == "key_mismatch":
                        self.mitm_key_label.setText("Key mismatch! Load the exact key used on A & B.")
                        self._notify("Loaded key did not match A & B's handshake. Fell back to keyless.", "warm")
                    else:
                        self._notify(f"A and B are connected to {self.bound_to}.")
                    self._refresh_mitm_controls()
                    self._refresh_active_controls()
                elif kind == "unpaired":
                    self._stop_listener_output()
                    self._reset_mitm_state(clear_capture=False)
                    set_badge(self.state, "Listening", "good")
                    self._notify(f"Listening on {self.bound_to} · ready for the next pair.")
                elif kind == "journey":
                    self.journey_rows.append(event["row"])
                    self.export.setEnabled(True)
                elif kind == "shared_audio":
                    self._shared_audio(event["record"])
                elif kind == "intercepted":
                    self._on_intercepted(event)
                elif kind == "active_event":
                    self._on_active_event(event)
                elif kind == "active_error":
                    self._notify(f"Active MITM error: {event.get('error', '')}", "error")
                elif kind == "active_ack":
                    pass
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
        self._stop_mitm_audio()
        self.host.setEnabled(True)
        self.port.setEnabled(True)
        self.toggle.setEnabled(True)
        self.toggle.setText("Start relay")
        self.toggle.setIcon(icon("link", "#ffffff"))
        variant(self.toggle, "variant", "primary")
        set_badge(self.state, state, "bad" if kind == "error" else "neutral")
        self._notify(message, kind)
        self.export.setEnabled(bool(self.journey_rows))
        self._refresh_mitm_controls()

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
        self._stop_mitm_audio()
        if self.clone_capture is not None:
            try:
                self.clone_capture.end()
            except Exception:
                pass
            self.clone_capture = None
        self.voice_cloner.shutdown()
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
