"""VoiceLink's native Windows and Linux desktop interface."""
import sys

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QKeySequence, QPalette, QShortcut
from PySide6.QtWidgets import (
    QApplication, QButtonGroup, QHBoxLayout, QLabel, QMainWindow, QStackedWidget,
    QVBoxLayout, QWidget,
)

from demo_views import LocalLab, RelayMonitor
from desktop_theme import BG, INK, MINT, MUTED, STYLE, action, badge, icon, label, panel, set_badge, variant
from endpoint import Clip
from lab import synthetic_wav
from studio import Studio
from wifi_view import WifiPanel

PAGES = (
    ("Voice studio", "Stream encrypted live audio or exchange voice notes.", "wave"),
    ("Relay monitor", "Run the TCP relay and inspect Passive and Active MITM traffic.", "relay"),
    ("Local lab", "Rehearse the full exchange and collect evidence on one computer.", "lab"),
    ("Connect Wi-Fi", "Scan available Wi-Fi networks and connect this laptop to the LAN.", "wifi"),
)


class VoiceLinkWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("VoiceLink")
        self.setWindowIcon(icon("brand", size=46))
        self.setMinimumSize(1054, 650)
        screen = self.screen().availableGeometry()
        self.resize(min(1420, screen.width() - 52), min(880, screen.height() - 54))
        self.fullscreen_was_maximized = False
        self.studio = Studio()
        self.relay = RelayMonitor()
        self.lab = LocalLab()
        self.wifi = WifiPanel()
        self.studio.state_changed.connect(self._studio_status)
        self.studio.rehearsal_requested.connect(lambda: self.show_page(2))
        self.lab.sample_requested.connect(self._load_sample)

        root = QWidget()
        shell = QHBoxLayout(root)
        shell.setContentsMargins(0, 0, 0, 0)
        shell.setSpacing(0)
        shell.addWidget(self._rail())
        main = QWidget()
        canvas = QVBoxLayout(main)
        canvas.setContentsMargins(22, 13, 21, 19)
        canvas.setSpacing(15)
        header = QHBoxLayout()
        headings = QVBoxLayout()
        headings.setSpacing(2)
        self.title = label("", "title")
        self.subtitle = label("", "muted", True)
        headings.addWidget(self.title)
        headings.addWidget(self.subtitle)
        header.addLayout(headings, 1)
        self.status = badge("Offline")
        header.addWidget(self.status, alignment=Qt.AlignmentFlag.AlignVCenter)
        self.connection = action("Connect endpoint", "primary", "link")
        self.connection.clicked.connect(self.studio.show_connection)
        header.addWidget(self.connection)
        canvas.addLayout(header)
        self.pages = QStackedWidget()
        for page in (self.studio, self.relay, self.lab, self.wifi):
            self.pages.addWidget(page)
        canvas.addWidget(self.pages, 1)
        shell.addWidget(main, 1)
        self.setCentralWidget(root)
        self._studio_status("Offline", "neutral", "A")
        self.show_page(0)
        presentation = QShortcut(QKeySequence("F11"), self)
        presentation.activated.connect(self.toggle_fullscreen)
        for index in range(len(PAGES)):
            shortcut = QShortcut(QKeySequence(f"Ctrl+{index + 1}"), self)
            shortcut.activated.connect(lambda index=index: self.show_page(index))

    def _rail(self):
        rail = QWidget()
        rail.setObjectName("sidebar")
        rail.setFixedWidth(186)
        layout = QVBoxLayout(rail)
        layout.setContentsMargins(13, 18, 12, 16)
        layout.setSpacing(7)
        identity = QHBoxLayout()
        identity.setContentsMargins(4, 1, 2, 11)
        mark = QLabel()
        mark.setPixmap(icon("brand", size=34).pixmap(34, 34))
        identity.addWidget(mark)
        names = QVBoxLayout()
        names.setSpacing(0)
        names.addWidget(label("VoiceLink", "brand"))
        names.addWidget(label("Encrypted voice", "hint"))
        identity.addLayout(names, 1)
        layout.addLayout(identity)
        layout.addWidget(panel("rule"))
        layout.addSpacing(5)
        self.nav = QButtonGroup(self)
        for i, (name, _, symbol) in enumerate(PAGES):
            button = action(name, "nav", symbol)
            button.setCheckable(True)
            button.setToolTip(f"{name} (Ctrl+{i + 1})")
            self.nav.addButton(button, i)
            layout.addWidget(button)
        self.nav.idClicked.connect(self.show_page)
        layout.addStretch()
        badge_panel = panel("inset")
        stack = QVBoxLayout(badge_panel)
        stack.setContentsMargins(11, 9, 10, 9)
        stack.setSpacing(4)
        self.identity = label("Endpoint A", "subheading")
        self.address = label("127.0.0.1:4180", "mono")
        self.address.setWordWrap(True)
        stack.addWidget(self.identity)
        stack.addWidget(self.address)
        layout.addWidget(badge_panel)
        screen = action("Fullscreen", "quiet")
        screen.setToolTip("Toggle fullscreen (F11)")
        screen.clicked.connect(self.toggle_fullscreen)
        layout.addWidget(screen)
        return rail

    def show_page(self, index):
        self.nav.button(index).setChecked(True)
        self.pages.setCurrentIndex(index)
        title, subtitle, _ = PAGES[index]
        self.title.setText(title)
        self.subtitle.setText(subtitle)
        self.status.setVisible(index == 0)
        self.connection.setVisible(index == 0)
        if index == 3 and not self.wifi.networks and not self.wifi.busy:
            self.wifi.scan_networks()

    def _studio_status(self, text, tone, role):
        set_badge(self.status, text, tone)
        self.identity.setText(f"Endpoint {role}")
        settings = self.studio.settings
        self.address.setText(f"{settings.host}:{settings.port}")
        active = self.studio.connection is not None
        self.connection.setText("Disconnect" if active else "Connect endpoint")
        variant(self.connection, "variant", "quiet" if active else "primary")
        self.connection.setIcon(icon("link", MUTED if active else "#142b23"))

    def _load_sample(self):
        if self.studio.load_clip(Clip.from_wav(synthetic_wav("A")), "Synthetic rehearsal sample"):
            self.show_page(0)

    def toggle_fullscreen(self):
        if self.isFullScreen():
            if self.fullscreen_was_maximized:
                self.showMaximized()
            else:
                self.showNormal()
        else:
            self.fullscreen_was_maximized = self.isMaximized()
            self.showFullScreen()

    def closeEvent(self, event):
        self.studio.shutdown()
        self.lab.shutdown()
        self.relay.shutdown()
        self.wifi.shutdown()
        super().closeEvent(event)


def make_app():
    app = QApplication(sys.argv[:1])
    app.setApplicationName("VoiceLink")
    app.setStyle("Fusion")
    app.styleHints().setColorScheme(Qt.ColorScheme.Dark)
    app.setFont(QFont("Segoe UI", 10))
    palette = QPalette()
    roles = QPalette.ColorRole
    for role, tint in {
        roles.Window: BG, roles.Base: "#0d1921", roles.AlternateBase: "#172a33",
        roles.Button: "#192b34", roles.Text: INK, roles.WindowText: INK,
        roles.ButtonText: INK, roles.PlaceholderText: MUTED, roles.Highlight: "#315b51",
        roles.HighlightedText: "#ecfff8", roles.Link: MINT,
    }.items():
        palette.setColor(role, QColor(tint))
    app.setPalette(palette)
    app.setStyleSheet(STYLE)
    return app


def main():
    app = make_app()
    window = VoiceLinkWindow()
    window.show()
    return app.exec()
