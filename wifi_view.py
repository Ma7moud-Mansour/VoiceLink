"""Built-in Windows Wi-Fi scanner and manual connection tab for LAN setup."""
import os
import queue
import re
import socket
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from xml.sax.saxutils import escape

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QHBoxLayout, QHeaderView, QLineEdit,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from desktop_theme import AMBER, MINT, ROSE, action, badge, icon, label, panel, set_badge, variant

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# Text file containing your Wi-Fi passwords (one per line, lines starting with # are ignored).
WIFI_PASSWORDS_FILE = Path(__file__).resolve().with_name("wifi_passwords.txt")


def load_wifi_passwords(path=WIFI_PASSWORDS_FILE):
    """Load candidate Wi-Fi passwords from a text file (one password per line)."""
    file_path = Path(path)
    if not file_path.exists():
        raise FileNotFoundError(f"Password file not found: {file_path.name}")
    passwords = []
    seen = set()
    for line_no, raw_line in enumerate(file_path.read_text(encoding="utf-8-sig").splitlines(), 1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if not 8 <= len(line) <= 64:
            raise ValueError(
                f"Password on line {line_no} of {file_path.name} has {len(line)} characters (must be 8 to 64)."
            )
        if line not in seen:
            seen.add(line)
            passwords.append(line)
    if not passwords:
        raise ValueError(f"Add at least one password to {file_path.name} (one per line).")
    return passwords


@dataclass(frozen=True)
class WifiNetwork:
    ssid: str
    auth: str
    encryption: str
    signal: int


def _run_netsh(*args):
    proc = subprocess.run(
        ["netsh", "wlan", *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=NO_WINDOW,
        check=False,
    )
    return proc.returncode, proc.stdout, proc.stderr


def parse_netsh_networks(output):
    """Parse `netsh wlan show networks mode=bssid` output into deduplicated WifiNetwork list."""
    best = {}
    current_ssid = None
    current_auth = "Unknown"
    current_enc = "Unknown"
    current_signal = 0

    def commit():
        if not current_ssid:
            return
        prev = best.get(current_ssid)
        if prev is None or current_signal > prev.signal:
            best[current_ssid] = WifiNetwork(current_ssid, current_auth, current_enc, current_signal)

    for raw_line in output.splitlines():
        line = raw_line.strip()
        m_ssid = re.match(r"^SSID\s+\d+\s*:\s*(.*)$", line, re.IGNORECASE)
        if m_ssid:
            commit()
            current_ssid = m_ssid.group(1).strip()
            current_auth = "Unknown"
            current_enc = "Unknown"
            current_signal = 0
            continue
        if not current_ssid:
            continue
        m_auth = re.match(r"^Authentication\s*:\s*(.+)$", line, re.IGNORECASE)
        if m_auth:
            current_auth = m_auth.group(1).strip()
            continue
        m_enc = re.match(r"^Encryption\s*:\s*(.+)$", line, re.IGNORECASE)
        if m_enc:
            current_enc = m_enc.group(1).strip()
            continue
        m_sig = re.match(r"^Signal\s*:\s*(\d+)%", line, re.IGNORECASE)
        if m_sig:
            val = int(m_sig.group(1))
            if val > current_signal:
                current_signal = val
    commit()
    return sorted(best.values(), key=lambda n: (-n.signal, n.ssid.lower()))


def scan_wifi_networks():
    code, out, err = _run_netsh("show", "networks", "mode=bssid")
    if code != 0:
        detail = (err or out).strip().splitlines()
        raise RuntimeError(detail[-1] if detail else "Could not scan Wi-Fi networks.")
    return parse_netsh_networks(out)


def get_local_ipv4():
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
    except OSError:
        try:
            host_ip = socket.gethostbyname(socket.gethostname())
            return host_ip if host_ip and not host_ip.startswith("127.") else "127.0.0.1"
        except OSError:
            return "127.0.0.1"


def current_wifi_status():
    code, out, _ = _run_netsh("show", "interfaces")
    ssid = ""
    state = "disconnected"
    signal = ""
    if code == 0:
        for raw_line in out.splitlines():
            line = raw_line.strip()
            m_state = re.match(r"^State\s*:\s*(.+)$", line, re.IGNORECASE)
            if m_state:
                state = m_state.group(1).strip()
            m_ssid = re.match(r"^SSID\s*:\s*(.+)$", line, re.IGNORECASE)
            if m_ssid and not line.upper().startswith("BSSID"):
                ssid = m_ssid.group(1).strip()
            m_sig = re.match(r"^Signal\s*:\s*(\d+%)", line, re.IGNORECASE)
            if m_sig:
                signal = m_sig.group(1)
    return ssid, state, signal, get_local_ipv4()


def build_wlan_profile(ssid, password, auth_label="", encryption_label="", *, profile_name=None):
    """Build a standard Windows WLAN XML profile for a single manual network connection."""
    ssid = ssid.strip()
    if not ssid:
        raise ValueError("Enter a Wi-Fi network name (SSID).")
    ssid_xml = escape(ssid)
    profile_name_xml = escape(profile_name if profile_name is not None else ssid)
    ssid_hex = ssid.encode("utf-8").hex().upper()
    upper_auth = (auth_label or "").upper()
    if not password:
        auth = "open"
        enc = "none"
        key_block = ""
    else:
        if "WPA3" in upper_auth and "WPA2" not in upper_auth:
            auth = "WPA3SAE"
        elif "WPA" in upper_auth and "WPA2" not in upper_auth:
            auth = "WPAPSK"
        else:
            auth = "WPA2PSK"
        enc = "TKIP" if encryption_label.strip().upper() == "TKIP" else "AES"
        key_block = (
            "      <sharedKey>\n"
            "        <keyType>passPhrase</keyType>\n"
            "        <protected>false</protected>\n"
            f"        <keyMaterial>{escape(password)}</keyMaterial>\n"
            "      </sharedKey>\n"
        )
    return (
        '<?xml version="1.0"?>\n'
        '<WLANProfile xmlns="http://www.microsoft.com/networking/WLAN/profile/v1">\n'
        f"  <name>{profile_name_xml}</name>\n"
        "  <SSIDConfig>\n"
        "    <SSID>\n"
        f"      <hex>{ssid_hex}</hex>\n"
        f"      <name>{ssid_xml}</name>\n"
        "    </SSID>\n"
        "  </SSIDConfig>\n"
        "  <connectionType>ESS</connectionType>\n"
        "  <connectionMode>manual</connectionMode>\n"
        "  <MSM>\n"
        "    <security>\n"
        "      <authEncryption>\n"
        f"        <authentication>{auth}</authentication>\n"
        f"        <encryption>{enc}</encryption>\n"
        "        <useOneX>false</useOneX>\n"
        "      </authEncryption>\n"
        f"{key_block}"
        "    </security>\n"
        "  </MSM>\n"
        "</WLANProfile>\n"
    )


def connect_wifi(ssid, password, auth_label="", encryption_label="", timeout=8.0):
    ssid = ssid.strip()
    profile_xml = build_wlan_profile(ssid, password, auth_label, encryption_label)
    fd, path = tempfile.mkstemp(prefix="voicelink-wifi-", suffix=".xml")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(profile_xml)
        code, out, err = _run_netsh("add", "profile", f"filename={path}", "user=current")
        if code != 0:
            detail = (err or out).strip().splitlines()
            raise RuntimeError(detail[-1] if detail else "Could not add Wi-Fi profile.")
    finally:
        try:
            os.remove(path)
        except OSError:
            pass
    code, out, err = _run_netsh("connect", f"name={ssid}")
    if code != 0:
        detail = (err or out).strip().splitlines()
        raise RuntimeError(detail[-1] if detail else "Could not initiate Wi-Fi connection.")
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        cur_ssid, state, signal, ipv4 = current_wifi_status()
        if state.lower() == "connected" and cur_ssid == ssid:
            return cur_ssid, state, signal, ipv4
        time.sleep(0.5)
    return current_wifi_status()


def connect_wifi_with_passwords(ssid, passwords, auth_label="", encryption_label="", on_attempt=None):
    """Try connecting to ssid with each password in order until one succeeds."""
    last_status = None
    total = len(passwords)
    for index, password in enumerate(passwords, 1):
        if on_attempt is not None:
            on_attempt(index, total)
        status = connect_wifi(ssid, password, auth_label, encryption_label)
        cur_ssid, state, _, _ = status
        if state.lower() == "connected" and cur_ssid == ssid.strip():
            return status
        last_status = status
    return last_status if last_status is not None else current_wifi_status()


def disconnect_wifi():
    code, out, err = _run_netsh("disconnect")
    if code != 0:
        detail = (err or out).strip().splitlines()
        raise RuntimeError(detail[-1] if detail else "Could not disconnect Wi-Fi.")
    return current_wifi_status()


class WifiPanel(QWidget):
    def __init__(self):
        super().__init__()
        self.events = queue.Queue()
        self.networks = []
        self.busy = False

        body = QVBoxLayout(self)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(14)

        top_card = panel()
        top_box = QVBoxLayout(top_card)
        top_box.setContentsMargins(17, 14, 17, 14)
        top_box.setSpacing(10)

        head = QHBoxLayout()
        head.addWidget(label("Wi-Fi adapter status", "heading"))
        head.addStretch()
        self.status_badge = badge("Checking…")
        head.addWidget(self.status_badge)
        top_box.addLayout(head)

        info_row = QHBoxLayout()
        info_row.setSpacing(12)
        self.connected_label = label("Network: —", "subheading")
        info_row.addWidget(self.connected_label, 1)
        self.ip_label = label("IPv4: —", "mono")
        info_row.addWidget(self.ip_label)
        self.copy_ip_button = action("Copy IP", "small")
        self.copy_ip_button.clicked.connect(self._copy_ip)
        info_row.addWidget(self.copy_ip_button)
        self.scan_button = action("Scan networks", "secondary", "wifi")
        self.scan_button.clicked.connect(self.scan_networks)
        info_row.addWidget(self.scan_button)
        self.disconnect_button = action("Disconnect", "quiet")
        self.disconnect_button.clicked.connect(self._disconnect)
        info_row.addWidget(self.disconnect_button)
        top_box.addLayout(info_row)
        body.addWidget(top_card)

        split = QHBoxLayout()
        split.setSpacing(14)

        list_card = panel()
        list_box = QVBoxLayout(list_card)
        list_box.setContentsMargins(17, 14, 17, 14)
        list_box.setSpacing(10)
        list_box.addWidget(label("Available Wi-Fi networks", "heading"))
        list_box.addWidget(label("Select a network, then click Connect Wi-Fi.", "muted", True))
        self.table = QTableWidget(0, 3)
        self.table.setAccessibleName("Available Wi-Fi networks")
        self.table.setHorizontalHeaderLabels(["Network (SSID)", "Security", "Signal"])
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(38)
        header = self.table.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.itemSelectionChanged.connect(self._on_selection_changed)
        list_box.addWidget(self.table, 1)
        split.addWidget(list_card, 6)

        form_card = panel("journeyPanel")
        form_card.setMinimumWidth(360)
        form_box = QVBoxLayout(form_card)
        form_box.setContentsMargins(18, 16, 18, 16)
        form_box.setSpacing(12)
        form_box.addWidget(label("Connect to Wi-Fi", "heading"))
        form_box.addWidget(label("Connect all three laptops (A, M, B) to the same Wi-Fi network or hotspot.",
                                 "muted", True))

        form_box.addWidget(label("NETWORK NAME (SSID)", "caption"))
        self.ssid_input = QLineEdit()
        self.ssid_input.setPlaceholderText("Select a network or type its name")
        self.ssid_input.setAccessibleName("Wi-Fi network name")
        form_box.addWidget(self.ssid_input)

        self.ssid_input.returnPressed.connect(self._connect)

        self.connect_button = action("Connect Wi-Fi", "primary", "wifi")
        self.connect_button.clicked.connect(self._connect)
        form_box.addWidget(self.connect_button)

        status_inset = panel("inset")
        s_box = QVBoxLayout(status_inset)
        s_box.setContentsMargins(11, 9, 11, 9)
        s_box.setSpacing(4)
        s_box.addWidget(label("CONNECTION STATUS", "caption"))
        self.feedback = label("Click Scan networks to list nearby Wi-Fi networks.", "hint", True)
        s_box.addWidget(self.feedback)
        form_box.addWidget(status_inset)
        form_box.addStretch()

        split.addWidget(form_card, 4)
        body.addLayout(split, 1)

        self.current_ip = ""
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._poll)
        self.timer.start(80)
        QTimer.singleShot(150, self._refresh_status_only)

    def _set_busy(self, busy):
        self.busy = busy
        self.scan_button.setEnabled(not busy)
        self.connect_button.setEnabled(not busy)
        self.disconnect_button.setEnabled(not busy)
        self.ssid_input.setEnabled(not busy)

    def _on_selection_changed(self):
        rows = self.table.selectionModel().selectedRows()
        if not rows or rows[0].row() >= len(self.networks):
            return
        network = self.networks[rows[0].row()]
        if self.ssid_input.text().strip() != network.ssid:
            self.ssid_input.setText(network.ssid)

    def _notify(self, text, look="hint"):
        self.feedback.setText(text)
        variant(self.feedback, "look", look)

    def _copy_ip(self):
        if self.current_ip:
            QApplication.clipboard().setText(self.current_ip)
            self._notify(f"Copied IPv4 address {self.current_ip} to clipboard.")

    def _apply_status(self, ssid, state, signal, ipv4):
        self.current_ip = ipv4
        self.ip_label.setText(f"IPv4: {ipv4}")
        if state.lower() == "connected" and ssid:
            sig = f" ({signal})" if signal else ""
            self.connected_label.setText(f"Network: {ssid}{sig}")
            set_badge(self.status_badge, "Connected", "good")
        else:
            self.connected_label.setText("Network: Not connected")
            set_badge(self.status_badge, "Disconnected", "neutral")

    def _refresh_status_only(self):
        def worker():
            self.events.put(("status", current_wifi_status()))

        threading.Thread(target=worker, daemon=True).start()

    def scan_networks(self):
        if self.busy:
            return
        self._set_busy(True)
        self._notify("Scanning available Wi-Fi networks…")

        def worker():
            try:
                nets = scan_wifi_networks()
                status = current_wifi_status()
                self.events.put(("scan_ok", (nets, status)))
            except Exception as error:
                self.events.put(("error", str(error)))

        threading.Thread(target=worker, daemon=True).start()

    def _connect(self):
        if self.busy:
            return
        ssid = self.ssid_input.text().strip()
        if not ssid:
            self._notify("Select a Wi-Fi network or type its name first.", "error")
            return
        network = next((n for n in self.networks if n.ssid == ssid), None)
        auth_label = network.auth if network else "WPA2-Personal"
        enc_label = network.encryption if network else ""
        auth = auth_label.strip().casefold()
        encryption = enc_label.strip().casefold()
        if "enterprise" in auth or "wep" in encryption:
            self._notify("Select a personal Wi-Fi network or an open network.", "error")
            return
        if auth == "open":
            passwords = [""]
        else:
            try:
                passwords = load_wifi_passwords()
            except (OSError, ValueError) as error:
                self._notify(str(error), "error")
                return
        self._set_busy(True)
        set_badge(self.status_badge, "Connecting…", "warm")
        self._notify(f"Connecting to {ssid}…")

        def worker():
            try:
                if auth == "open":
                    status = connect_wifi(ssid, "", auth_label, enc_label)
                else:
                    status = connect_wifi_with_passwords(
                        ssid,
                        passwords,
                        auth_label,
                        enc_label,
                        on_attempt=lambda i, total: self.events.put(
                            ("progress", f"Connecting to {ssid} (trying password {i}/{total})…")
                        ),
                    )
                self.events.put(("connect_ok", (ssid, status)))
            except Exception as error:
                self.events.put(("error", str(error)))

        threading.Thread(target=worker, daemon=True).start()

    def _disconnect(self):
        if self.busy:
            return
        self._set_busy(True)
        self._notify("Disconnecting from Wi-Fi…")

        def worker():
            try:
                status = disconnect_wifi()
                self.events.put(("disconnect_ok", status))
            except Exception as error:
                self.events.put(("error", str(error)))

        threading.Thread(target=worker, daemon=True).start()

    def _populate_table(self, networks):
        self.networks = networks
        self.table.setRowCount(0)
        mono = QFont("Consolas", 10)
        for net in networks:
            row = self.table.rowCount()
            self.table.insertRow(row)
            ssid_item = QTableWidgetItem(net.ssid)
            auth_item = QTableWidgetItem(net.auth)
            sig_item = QTableWidgetItem(f"{net.signal}%")
            sig_item.setFont(mono)
            sig_item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            sig_item.setForeground(QColor(MINT if net.signal >= 65 else AMBER if net.signal >= 35 else ROSE))
            self.table.setItem(row, 0, ssid_item)
            self.table.setItem(row, 1, auth_item)
            self.table.setItem(row, 2, sig_item)

    def _poll(self):
        while not self.events.empty():
            kind, value = self.events.get_nowait()
            if kind == "status":
                self._apply_status(*value)
            elif kind == "progress":
                self._notify(value)
            elif kind == "scan_ok":
                nets, status = value
                self._set_busy(False)
                self._populate_table(nets)
                self._apply_status(*status)
                self._notify(f"Found {len(nets)} Wi-Fi network{'s' if len(nets) != 1 else ''}.")
            elif kind == "connect_ok":
                target_ssid, status = value
                self._set_busy(False)
                self._apply_status(*status)
                cur_ssid, state, _, ipv4 = status
                if state.lower() == "connected" and cur_ssid == target_ssid:
                    self._notify(f"Connected to {cur_ssid} · IPv4 {ipv4}")
                else:
                    self._notify(
                        f"Could not confirm connection to {target_ssid}. Check the password and try again.",
                        "warm",
                    )
            elif kind == "disconnect_ok":
                self._set_busy(False)
                self._apply_status(*value)
                self._notify("Disconnected from Wi-Fi.")
            elif kind == "error":
                self._set_busy(False)
                self._notify(value, "error")

    def shutdown(self):
        self.timer.stop()
