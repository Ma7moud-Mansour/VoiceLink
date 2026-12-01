"""Integration checks for the desktop's transport and evidence entry points."""
import csv
import os
import socket
import subprocess
import sys
import time
import unittest
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

try:
    from PySide6.QtWidgets import QFileDialog
except ImportError:
    QFileDialog = None


@unittest.skipUnless(QFileDialog, "Install PySide6-Essentials to test the desktop")
class DesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from desktop import make_app

        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = make_app()

    def setUp(self):
        self.work = TemporaryDirectory(prefix="voicelink-desktop-test-")
        self.addCleanup(self.work.cleanup)
        self.folder = Path(self.work.name)

    def window(self):
        from desktop import VoiceLinkWindow

        window = VoiceLinkWindow()
        window.show()
        self.addCleanup(window.close)
        return window

    def wait_for(self, condition, description):
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            self.app.processEvents()
            if condition():
                return
            time.sleep(.01)
        self.fail(description)

    def export(self, action, name):
        destination = self.folder / name
        with patch.object(QFileDialog, "getSaveFileName", return_value=(str(destination), "")):
            action()
        self.assertTrue(destination.is_file())
        return destination

    def test_desktop_routes_voice_and_exports_three_evidence_sources(self):
        from endpoint import create_key, read_key
        from evidence import combine
        from lab import synthetic_wav
        from studio import Settings, SettingsDialog
        from voice_protocol import LAYERS, RECORD_OVERHEAD

        a, b = self.window(), self.window()
        key_path = self.folder / "endpoint.key"
        create_key(key_path)
        key = read_key(key_path)
        with socket.socket() as address:
            address.bind(("127.0.0.1", 0))
            port = address.getsockname()[1]
        a.nav.button(1).click()
        a.relay.port.setValue(port)
        a.relay.toggle.click()
        self.wait_for(lambda: a.relay.state.text() == "Listening", "Relay GUI did not start the relay")
        a.nav.button(0).click()

        dialog = SettingsDialog(a.studio, Settings(port=port))
        dialog._validate()
        self.assertTrue(dialog.error.text())
        dialog.key_path.setText(str(key_path))
        dialog._validate()
        self.assertTrue(dialog.result())
        a.studio.connect_endpoint(dialog.settings, dialog.key)
        a.connection.click()
        self.assertEqual(a.status.text(), "Offline")
        for endpoint, role in ((b, "B"), (a, "A")):
            endpoint.studio.connect_endpoint(Settings(port=port, role=role), key)
        self.wait_for(lambda: a.studio.paired and b.studio.paired, "Endpoints did not pair")
        self.assertEqual(a.status.text(), "Awaiting verified record")

        for endpoint, role in ((a, "A"), (b, "B")):
            source = self.folder / f"{role}.wav"
            source.write_bytes(synthetic_wav(role))
            with patch.object(QFileDialog, "getOpenFileName", return_value=(str(source), "")):
                endpoint.studio.open_button.click()
            endpoint.studio.send_button.click()
        self.wait_for(lambda: all(
            {note.status for note in endpoint.studio.notes} == {"Delivered", "Verified"}
            and all(len(note.stages) == 3 for note in endpoint.studio.notes)
            for endpoint in (a, b)), "Desktop did not verify both voice notes and their receipts")
        self.wait_for(lambda: a.relay.table.rowCount() == 4, "Relay GUI did not observe all four frames")
        self.assertEqual(a.relay.state.text(), "Pair connected")
        expected_bytes = 2 * (len(synthetic_wav("A")) + len(b"verified") + 2 * (RECORD_OVERHEAD + 4))
        self.assertEqual(a.relay.bytes_metric.text(), f"{expected_bytes:,}")
        for endpoint, peer in ((a, "B"), (b, "A")):
            received = next(note for note in endpoint.studio.notes if note.status == "Verified")
            self.assertEqual(received.clip.wav, synthetic_wav(peer))
            self.assertEqual(endpoint.status.text(), "Peer authenticated")
            self.assertEqual(tuple(stage[0] for stage in received.stages), tuple(reversed(LAYERS)))
            delivered = next(note for note in endpoint.studio.notes if note.status == "Delivered")
            self.assertEqual(tuple(stage[0] for stage in delivered.stages), LAYERS)

        files = (
            self.export(a.studio.export_journey, "A.csv"),
            self.export(a.relay._export, "M.csv"),
            self.export(b.studio.export_journey, "B.csv"),
        )
        timeline, summary = self.folder / "journey.csv", self.folder / "journey.md"
        combine(files, timeline, summary)
        with timeline.open(encoding="utf-8", newline="") as stream:
            self.assertEqual(len(list(csv.DictReader(stream))), 10)

        a.studio.disconnect()
        self.wait_for(lambda: b.studio.connection is None, "Peer did not observe disconnection")
        b.studio.connect_endpoint(Settings(port=port, role="B"), key)
        command = [sys.executable, str(Path(__file__).with_name("demo_fixture.py")), "127.0.0.1",
                   str(key_path), "--port", str(port)]
        with subprocess.Popen(command, stdout=subprocess.PIPE, text=True) as fixture:
            try:
                self.wait_for(lambda: b.studio.journey.status.text() == "Rejected",
                              "Rejected record was absent from the GUI")
                self.assertFalse(b.studio.journey.play.isVisible())
                self.assertIsNone(b.studio.notes[-1].clip)
                output, _ = fixture.communicate(timeout=6)
                self.assertEqual(fixture.returncode, 0)
                self.assertIn("No acknowledgement", output)
            finally:
                if fixture.poll() is None:
                    fixture.kill()

    def test_local_lab_exports_a_complete_rehearsal(self):
        window = self.window()
        window.nav.button(2).click()
        window.lab.run.click()
        self.wait_for(lambda: window.lab.result is not None, "Local lab did not produce a rehearsal result")
        self.assertEqual(window.lab.notes_metric.text(), "2 / 2")
        self.assertEqual(window.lab.ack_metric.text(), "2 / 2")
        self.assertEqual(window.lab.control.text(), "Rejected")
        self.assertEqual(window.lab.frames.rowCount(), 4)
        integrity = window.lab.result.relay_integrity
        self.assertEqual(window.lab.relay_control.text(), "Rejected at B")
        self.assertNotEqual(integrity.original_digest, integrity.forwarded_digest)
        self.assertIn(integrity.original_digest[:16], window.lab.relay_control_digests.text())
        self.assertIn(integrity.forwarded_digest[:16], window.lab.relay_control_digests.text())
        zip_path = self.export(window.lab._export, "rehearsal.zip")
        with zipfile.ZipFile(zip_path) as evidence:
            self.assertIsNone(evidence.testzip())
            self.assertEqual(set(evidence.namelist()),
                             {"A.csv", "M.csv", "B.csv", "voice_journey.csv", "voice_journey_summary.md"})
            summary = evidence.read("voice_journey_summary.md").decode("utf-8")
            self.assertIn("| A → M → B | 1 | 1 |", summary)
            self.assertIn("| B → M → A | 1 | 1 |", summary)
            self.assertIn("Wrong-key control: Integrity verification failed", summary)
            self.assertIn("M changed the ciphertext after receiving it from A", summary)
            self.assertIn(integrity.original_digest, summary)
            self.assertIn(integrity.forwarded_digest, summary)

    def test_unavailable_input_device_leaves_the_draft_intact(self):
        import sounddevice
        from endpoint import Clip
        from lab import synthetic_wav

        window = self.window()
        clip = Clip.from_wav(synthetic_wav("A"))
        window.studio.load_clip(clip, "Local sample")
        with patch.object(sounddevice, "RawInputStream", side_effect=sounddevice.PortAudioError("Input busy")):
            window.studio.record_button.click()
        self.assertIs(window.studio.clip, clip)
        self.assertIsNone(window.studio.capture)
        self.assertIn("Input busy", window.studio.notice.text())

    def test_record_and_preview_reuse_the_captured_pcm(self):
        import sounddevice
        from voice_protocol import samples

        window = self.window()
        pcm = b"\x09\x01" * 16000
        with patch.object(sounddevice, "RawInputStream") as driver:
            def simulate_input():
                callback = driver.call_args.kwargs["callback"]
                callback(memoryview(pcm), 16000, None, False)

            driver.return_value.start.side_effect = simulate_input
            window.studio.record_button.click()
            self.assertEqual(window.studio.record_button.text(), "Stop")
            window.studio.record_button.click()
            driver.return_value.close.assert_called_once()
        self.assertEqual(window.studio.clip.seconds, 1)
        self.assertEqual(samples(window.studio.clip.wav), pcm)

        played = bytearray()
        with patch.object(sounddevice, "RawOutputStream") as driver:
            stream = driver.return_value.__enter__.return_value
            stream.write.side_effect = played.extend
            window.studio.preview.click()
            self.wait_for(lambda: window.studio.play_target is None, "Preview did not finish")
        self.assertEqual(played, pcm)
