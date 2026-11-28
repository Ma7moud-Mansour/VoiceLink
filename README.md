# VoiceLink
A two-way encrypted voice-note desktop application for CS401. Run two endpoint windows and one explicitly selected, keyless TCP relay. The interface supports recording, WAV preview/import, bidirectional messages, verified acknowledgements, a message timing view and CSV export.

## Run on three Windows laptops
Install Python 3.12 with Tcl/Tk. Download or clone this repository on each laptop. In PowerShell, from its directory:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
```

Connect A, B and M to the same LAN. On M, identify its Wi-Fi IPv4 address using ipconfig. Launch the relay with that address. Example:

```powershell
.\.venv\Scripts\python relay.py --host 192.168.1.30 --port 4180
```

On A, generate the endpoint key once. Copy the file directly to B via a trusted separate channel. Keep copies only on the endpoints. Generating independent keys on both laptops will cause verification failures.

```powershell
.\.venv\Scripts\python voicelink.py --new-key endpoint.key
.\.venv\Scripts\python voicelink.py
```

On B run the last command. Choose roles A and B, enter M's LAN address and the same port, click **Connect with key** and select the shared key. Connect both within 30 seconds. Record up to a minute or import a mono 16 kHz 16-bit PCM WAV. Preview and send, then reply from B. Select a verified note to play it or inspect **Voice Journey**. A green delivery outcome is backed by a peer-verified acknowledgement. If a connection drops, reconnect both endpoints. The default relay binds to loopback for single-computer testing.

## Reproduce the checks
Run the following with the project Python interpreter:

```text
python -m unittest -v
python benchmark.py
```

The TCP integration test opens a real listener, runs the keyless relay and exercises both directions with generated 60-second audio. The benchmark writes 10 repetitions to cost_lens.csv. Each row gives measured input/output bytes and elapsed time. test_results.txt records the development-machine run.

For the controlled negative demo, start a fresh relay and B, then run `python demo_fixture.py RELAY_IP endpoint.key` on A. Observe a playable control and a rejected entry on B. M handles only framed application data. This models the receiver's integrity decision. The course instructor must confirm that this demonstration satisfies the active-analysis criterion.

## Protocol
A and B exchange fresh 32-byte random challenges. Their ordered concatenation and protocol label define a session ID. Per-session HKDF-SHA256 derives independent keys for direction, purpose and layer. Each voice record passes through AES-256-GCM, ChaCha20-Poly1305 and XSalsa20-Poly1305, using library-generated or OS-generated random nonces. The first two layers bind the fixed header as associated data. The complete inner envelopes are covered by the outer layers. Verified notes undergo WAV validation before acknowledgement. Replay state lives only in the current session. A disconnect creates a new session on reconnection. First authentication occurs on a protected record. The relay can see lengths and timing, and can disrupt delivery. This pre-shared-key design does not provide forward secrecy.

## Evidence
See the rubric and physical acceptance sheet in ACCEPTANCE.md. The report and slide deck are discussion drafts. Replace outstanding fields with actual team and hardware evidence before submission. Measurements come from synthetic audio on Linux; hardware microphone and speaker behavior, the Windows GUI and physical LAN acceptance require a team run.
