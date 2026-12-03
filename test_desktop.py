"""Integration checks for the desktop's transport and evidence entry points."""
import csv
import os
import socket
import subprocess
import sys
import threading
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
        from PySide6.QtTest import QTest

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

        dialog = SettingsDialog(a.studio, Settings())
        self.assertEqual(dialog.port.text(), "4180")
        dialog._validate()
        self.assertTrue(dialog.error.text())
        dialog.key_path.setText(str(key_path))
        for invalid in ("", "0", "65536"):
            dialog.port.setText(invalid)
            dialog._validate()
            self.assertIn("1 to 65535", dialog.error.text())
            self.assertFalse(dialog.result())
        dialog.port.selectAll()
        QTest.keyClicks(dialog.port, str(port))
        self.assertEqual(dialog.port.text(), str(port))
        dialog._validate()
        self.assertTrue(dialog.result())
        self.assertEqual(dialog.settings.port, port)
        a.studio.connect_endpoint(dialog.settings, dialog.key)
        a.connection.click()
        self.assertEqual(a.status.text(), "Offline")
        b.studio.connect_endpoint(Settings(port=port, role="B"), key)
        a.studio.connect_endpoint(dialog.settings, dialog.key)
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
        from voice_protocol import LIVE_BYTES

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
        self.assertEqual(integrity.recovered_bytes, LIVE_BYTES)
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
            self.assertIn("recovered the next authentic PCM block", summary)

    def test_local_lab_plays_verified_demo_speech(self):
        import sounddevice
        from voice_protocol import Session, samples

        window = self.window()
        window.nav.button(2).click()
        expected = samples(Path(__file__).with_name("assets").joinpath("passive_demo.wav").read_bytes())
        played = bytearray()
        with patch.object(sounddevice, "RawOutputStream") as driver:
            driver.return_value.__enter__.return_value.write.side_effect = played.extend
            window.lab.passive_button.click()
            self.wait_for(lambda: window.lab.passive_status.text() == "Verified test speech played.",
                          "The passive demo did not play its verified speech")
            self.assertEqual(played, expected)
            self.assertGreater(len(played), 32000)
            self.assertTrue(window.lab.passive_button.isEnabled())

            driver.reset_mock()
            with patch.object(Session, "open", side_effect=ValueError("Rejected demo record")):
                window.lab.passive_button.click()
                self.wait_for(lambda: window.lab.passive_status.text() == "Rejected demo record",
                              "The passive demo did not show the verification error")
                driver.assert_not_called()

    def test_live_microphone_reaches_peer_before_sender_stops_in_both_directions(self):
        import sounddevice
        from evidence import LIVE_FIELDS
        from studio import Settings
        from voice_protocol import LIVE_BYTES, LIVE_FRAMES

        a, b, m = self.window(), self.window(), self.window()
        with socket.socket() as address:
            address.bind(("127.0.0.1", 0))
            port = address.getsockname()[1]
        m.nav.button(1).click()
        m.relay.port.setValue(port)
        m.relay.toggle.click()
        self.wait_for(lambda: m.relay.state.text() == "Listening", "M did not start")
        key = os.urandom(32)
        for endpoint, role in ((a, "A"), (b, "B")):
            endpoint.studio.connect_endpoint(Settings(port=port, role=role), key)
        self.wait_for(lambda: a.studio.paired and b.studio.paired, "Endpoints did not pair")
        self.assertFalse(a.studio.live_export.isEnabled())

        turns = ((a, b, b"\x53\x02"), (b, a, b"\x42\x01"))
        for index, (sender, receiver, marker) in enumerate(turns, start=1):
            block = marker * (LIVE_BYTES // 2)
            captured = threading.Event()
            release = threading.Event()
            self.addCleanup(release.set)
            played = []

            def capture(count):
                self.assertEqual(count, LIVE_FRAMES)
                if captured.is_set():
                    release.wait()
                captured.set()
                return block, False

            with (patch.object(sounddevice, "RawInputStream") as mic,
                  patch.object(sounddevice, "RawOutputStream") as speaker):
                mic.return_value.__enter__.return_value.read.side_effect = capture
                speaker.return_value.__enter__.return_value.write.side_effect = lambda pcm: played.append(bytes(pcm))
                sender.studio.live_button.click()
                try:
                    self.wait_for(lambda: played and sender.studio.live_state.text() == "Sending live"
                                  and receiver.studio.live_state.text() == "Receiving live",
                                  "Speaker did not receive audio while both studios showed a live stream")
                    self.assertEqual(played, [block])
                    self.assertFalse(sender.studio.record_button.isEnabled())
                    sender.studio.live_button.click()
                finally:
                    release.set()
                self.wait_for(lambda: sender.studio.live_input is None and receiver.studio.live_output is None,
                              "Live stream did not close at both ends")
                self.wait_for(lambda: m.relay.live_count == index * 3, "M did not see start, PCM and end")
                self.assertEqual(played, [block])
                self.assertEqual(receiver.status.text(), "Peer authenticated")
                self.assertEqual(receiver.studio.notes, [])
                self.assertTrue(sender.studio.record_button.isEnabled())
        self.assertEqual(m.relay.journey_rows, [])
        exports = {}
        for endpoint, role in ((a, "A"), (b, "B")):
            self.assertTrue(endpoint.studio.live_export.isEnabled())
            path = self.export(endpoint.studio.live_export.trigger, f"VoiceLink_live_{role}.csv")
            with path.open(newline="", encoding="utf-8") as csv_file:
                reader = csv.DictReader(csv_file)
                self.assertEqual(reader.fieldnames, list(LIVE_FIELDS))
                rows = list(reader)
            self.assertEqual([(row["sender"], row["receiver"]) for row in rows], [("A", "B"), ("B", "A")])
            self.assertEqual(len({row["stream_id"] for row in rows}), 2)
            for row in rows:
                self.assertEqual(row["observer"], role)
                self.assertEqual((row["audio_blocks"], row["audio_seconds"]), ("1", "0.1"))
                self.assertGreaterEqual(float(row["elapsed_seconds"]), 0)
                speaker, outcome = ("", "stopped") if row["sender"] == role else ("1", "complete")
                self.assertEqual((row["speaker_blocks"], row["outcome"]), (speaker, outcome))
            exports[role] = [(row["session_id"], row["stream_id"]) for row in rows]
        self.assertEqual(exports["A"], exports["B"])

    def test_only_a_can_share_its_live_microphone_with_m(self):
        from dataclasses import replace

        import sounddevice
        from studio import Settings
        from voice_protocol import LIVE_BYTES, LIVE_START

        a, b, m = self.window(), self.window(), self.window()
        with socket.socket() as address:
            address.bind(("127.0.0.1", 0))
            port = address.getsockname()[1]
        m.nav.button(1).click()
        m.relay.port.setValue(port)
        m.relay.toggle.click()
        self.wait_for(lambda: m.relay.state.text() == "Listening", "M did not start")
        key = os.urandom(32)
        a.studio.connect_endpoint(Settings(port=port, role="A"), key)
        b.studio.connect_endpoint(Settings(port=port, role="B"), key)
        self.wait_for(lambda: a.studio.paired and b.studio.paired, "Endpoints did not pair")
        self.assertTrue(a.studio.share_checkbox.isVisible())
        self.assertFalse(a.studio.share_checkbox.isChecked())
        self.assertFalse(b.studio.share_checkbox.isVisible())

        invite = self.folder / "listen.vli"
        with patch.object(QFileDialog, "getSaveFileName", return_value=(str(invite), "")):
            m.relay.listener_button.click()
        self.wait_for(lambda: m.relay.invited_listener, "M did not create a listener invite")
        private_session = replace(a.studio.connection.session)
        private_frame, _ = private_session.seal(b"L", os.urandom(16), LIVE_START)
        with self.assertRaises(ValueError):
            m.relay.invited_listener.open(private_frame)

        def speak(sender, receiver, marker, shared=False):
            pcm = marker * (LIVE_BYTES // 2)
            later = b"\x19\x81" * (LIVE_BYTES // 2)
            advance, release = threading.Event(), threading.Event()
            reads = 0
            played = []

            def capture(_frames):
                nonlocal reads
                reads += 1
                if reads == 1:
                    return pcm, False
                if reads == 2 and shared:
                    advance.wait()
                    return later, False
                release.wait()
                return pcm, False

            with (patch.object(sounddevice, "RawInputStream") as mic,
                  patch.object(sounddevice, "RawOutputStream") as speaker,
                  patch.object(m.relay, "_shared_audio", wraps=m.relay._shared_audio) as listener):
                mic.return_value.__enter__.return_value.read.side_effect = capture
                speaker.return_value.__enter__.return_value.write.side_effect = lambda block: played.append(bytes(block))
                sender.studio.live_button.click()
                try:
                    outputs = 2 if shared else 1
                    self.wait_for(lambda: len(played) >= outputs and sender.studio.live_state.text() == "Sending live",
                                  "The live block did not reach its intended speakers")
                    self.assertEqual(played, [pcm] * outputs)
                    self.assertEqual(receiver.studio.share_notice.isVisible(), shared)
                    if shared:
                        self.assertEqual(m.relay.listener_status.text(), "Listening to A")
                        sender.studio.share_checkbox.click()
                        advance.set()
                        self.wait_for(lambda: later in played and m.relay.listener_output is None
                                      and not receiver.studio.share_notice.isVisible(),
                                      "Turning sharing off did not stop M during the live turn")
                        self.assertEqual(played, [pcm, pcm, later])
                finally:
                    if sender.studio.live_input:
                        sender.studio.live_input.stop()
                    advance.set()
                    release.set()
                self.wait_for(lambda: sender.studio.live_input is None and receiver.studio.live_output is None,
                              "The live turn did not end")
                self.assertEqual(listener.call_count, 3 if shared else 0)

        speak(a, b, b"\x01\x10")
        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(invite), "")):
            a.studio.share_checkbox.click()
        self.assertTrue(a.studio.share_checkbox.isChecked())
        speak(b, a, b"\x01\x20")
        speak(a, b, b"\x01\x30", shared=True)

    def test_live_microphone_ends_after_one_minute_of_samples(self):
        import queue
        from types import SimpleNamespace
        from unittest.mock import Mock

        import sounddevice
        from endpoint import LiveInput
        from evidence import LIVE_FIELDS
        from voice_protocol import LIVE_BYTES, LIVE_END, LIVE_FRAMES, LIVE_PCM, LIVE_START, RATE

        connection = Mock(cancelled=threading.Event(), session=SimpleNamespace(sid=bytes(16)), role="A", peer="B")
        connection.begin_live_share.return_value = None
        events = queue.Queue()
        worker = LiveInput(connection, None, events)
        with patch.object(sounddevice, "RawInputStream") as mic:
            read = mic.return_value.__enter__.return_value.read
            read.return_value = (bytes(LIVE_BYTES), False)
            worker._run()
        self.assertEqual(read.call_count * LIVE_FRAMES, RATE * 60)
        sent = connection.send_live.call_args_list
        self.assertEqual([record.args[1][:1] for record in sent],
                         [LIVE_START] + [LIVE_PCM] * read.call_count + [LIVE_END])
        self.assertEqual(len({record.args[0] for record in sent}), 1)
        self.assertEqual(events.get_nowait()[1], "started")
        _, kind, report = events.get_nowait()
        self.assertEqual(kind, "live_report")
        row = dict(zip(LIVE_FIELDS, report, strict=True))
        self.assertEqual((row["outcome"], row["audio_seconds"], row["audio_blocks"]),
                         ("limit_reached", 60, read.call_count))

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
