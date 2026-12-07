# VoiceLink
A native desktop app for encrypted live voice and voice notes in CS401. **Voice studio** streams or records microphone audio, **Relay monitor** runs the TCP relay with **Passive MITM** and **Active MITM** analysis tools, and **Local lab** rehearses the protocol with synthetic audio.

## Install and start

Use 64-bit Python 3.12. From the project directory in PowerShell:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
```

Launch with `./.venv/Scripts/python.exe voicelink.py`.

Open **Local lab → Run rehearsal** to demonstrate the protocol on this computer. Two distinct 60-second WAVs cross a real loopback relay. The log shows M's four forwarded frames, and the endpoints verify both WAV digests and ACKs. In the **Active MITM check**, B rejects an altered synthetic live block and verifies the next authentic block on the same stream. The panel shows the two record fingerprints. **Export evidence** saves the three role logs, the merged timeline and a summary with the integrity check. **Load sample in studio** opens a synthetic note for preview or an endpoint exchange.

In **Local lab → Passive audio demo**, select **Play test speech** on M. The lab enrolls a demo recipient with fresh test keys, encrypts the bundled six-second speech clip and verifies it before playing the recovered PCM through the default output device. This exercise uses its own local session and bundled speech.

Press **F11** for fullscreen, **Ctrl+1/2/3** to switch views, and **Ctrl+R**, **Ctrl+O** or **Ctrl+Enter** in the studio to record, import or send.

## Run on three Windows laptops

Use the current VoiceLink v3 build on all three laptops and connect them to the same Wi-Fi/LAN. Existing 32-byte endpoint key files work with the new build. On M (optional for direct P2P, required for MITM demos), open **Relay monitor** and select **Start relay** — no IP entry is needed because M binds automatically (`0.0.0.0`) and advertises itself via LAN UDP discovery on the same Wi-Fi. To run M from the terminal:

```powershell
.\.venv\Scripts\python relay.py --port 4180
```

On A, choose **Connect endpoint → Create key…** or generate the key once from the terminal. Copy it directly to B via a trusted separate channel and keep it on the endpoints.

```powershell
.\.venv\Scripts\python voicelink.py --new-key endpoint.key
.\.venv\Scripts\python voicelink.py
```

On A and B, open **Connect endpoint** (the dialog displays each laptop's own Wi-Fi IP), choose the corresponding role (`A` or `B`), enter the **other peer's Wi-Fi IP** (A enters B's IP, B enters A's IP) and port, and select the shared 32-byte key file or hex key. If M is not running, A and B connect **directly peer-to-peer**. If M is running on the same Wi-Fi, A and B automatically route through M without entering M's IP. Connect both within 30 seconds. Once each endpoint has authenticated the other's RSA public key, the studio shows **Awaiting verified record**. The first verified record changes it to **Peer authenticated**.

### Live voice

On A, select the microphone and click **Start live**. B should hear A while A is still speaking, with **Receiving live** in B's studio and an increasing **Live frames** count on M. Click **Stop live** or let the one-minute limit end the turn. Repeat from B to A. Use headphones when testing in the same room. The live path plays verified 100 ms PCM blocks as they arrive. Live audio stays out of the saved conversation and note CSVs.

After the two turns, open **Export → Live session CSV…** on A and B. Match their rows using `session_id` and `stream_id`. Each row records the direction, outcome and audio block count. `audio_seconds` is the amount of PCM sent or received. `elapsed_seconds` is local elapsed time for that turn. At the receiver, `speaker_blocks` counts blocks successfully written to the output device.

### Share A’s microphone with M

1. On M, open **Relay monitor** and select **Create listener invite…**. Send the saved `.vli` file to A and keep M’s app open.
2. Pair A and B normally. On A, check **Share microphone with M** and select the invite.
3. Start a new live turn on A. M plays A’s shared microphone audio. B displays **A sharing with M** while receiving the turn. A can uncheck sharing at any time during the turn.

A sends separate protected microphone records addressed to the listener invite. The invite has dedicated credentials and expires when M stops listening or closes the app. Reconnecting A starts with sharing off.

### Voice notes

Record up to a minute or open a mono 16 kHz 16-bit PCM WAV. **Send note** encrypts the draft. Select a conversation row to inspect the measured layer timings, byte counts, digest and receipt in **Voice Journey**. **Delivered** means the sender verified the receiver's acknowledgement of the audio bytes. Reconnect both endpoints after a disconnection.

### Passive MITM (silent eavesdrop on M)

**Relay monitor** includes a **Passive MITM** tab that intercepts traffic between A and B silently without any checkbox on A or notification on B. It works for both live voice and voice notes:

1. **Keyless mode (confidentiality proof)**: Start M with no key loaded. M captures frame metadata, RSA-3072 / AES-GCM / HMAC-256 hex previews and ciphertext Shannon entropy (~7.94–7.99 bits/byte). Clicking **Listen (Noise)** plays attenuated raw ciphertext as unintelligible static noise. Clicking **Decrypt** runs a real verification attempt with an attacker RSA key, fails at HMAC-SHA256 and RSA-3072-OAEP, and reports **Confidentiality held**.
2. **Compromised pre-shared key mode (noise → clear voice)**: Before clicking **Start relay**, click **Load key…** on M and select the leaked `endpoint.key` (or run `relay.py --mitm-key endpoint.key`). M transparently proxies the RSA-3072 handshake between A and B without alerting either endpoint. Click **Listen (Noise)** first to hear raw ciphertext static while A speaks or sends a note, then click **Decrypt** to run HMAC-SHA256, RSA-3072-OAEP and AES-256-GCM decryption and switch immediately from static noise to clear recovered audio. Click **Back to noise** to toggle back at any time.

### Active MITM (in-transit modification on M)

Switch to the **Active MITM** tab in **Relay monitor** to modify A → B audio in transit, compare `From A` vs `Sent to B` SHA-256 fingerprints, and arm/disarm attacks live without restarting the relay:

1. **Tamper ciphertext (HMAC check)** *(works keyless)*: Select this mode and click **Arm active attack**. M flips one ciphertext byte in transit. B rejects the altered voice note or live block immediately at the **HMAC-SHA256** check (`Integrity verification failed`) and releases no corrupted audio.
2. **Splice / Cut sender voice** *(compromised key loaded)*: Set the **Cut** start and end window in seconds (for example `0.00 s` to `1.50 s`) and click **Arm active attack**. M removes that time slice from A's decrypted voice note (or live turn window) and re-seals the modified audio to B in A's own voice. B verifies the spliced message with a different WAV SHA-256 while A receives a valid ACK.
3. **Replace with sender WAV** *(compromised key loaded)*: Click **Choose WAV…** to select a mono 16 kHz WAV recorded in A's voice and click **Arm active attack**. M substitutes A's outgoing voice notes and live PCM blocks in real time with the selected WAV and re-seals them to B.

## Reproduce the checks
Run the following with the project Python interpreter:

```text
python -m unittest -v
python benchmark.py
```

The automated suite runs 30 tests (18 protocol unit tests in `test_voicelink.py` and 12 Qt desktop and MITM integration tests in `test_desktop.py`). The integration tests verify two-way 60-second WAV notes, bidirectional live PCM streaming with simulated microphone/speaker devices, on-screen hex/file endpoint key input, keyless Unauthenticated RSA-MITM, keyless and compromised-PSK silent Passive MITM (noise before decryption, clear audio after decryption, zero alerts on A/B), and all three Active MITM modes (ciphertext tampering rejected by HMAC-SHA256, sender voice splicing, and live/note WAV replacement). The benchmark writes ten repetitions and per-stage timings to `cost_lens.csv`. Per-stage timings exclude RSA key-pair generation, session MAC-key derivation and TCP transport. [Windows test results](test_results.txt)

The Local Lab integrity check uses the production record verifier. The unchanged control opens successfully. B rejects the altered ciphertext, keeps its receive sequence unchanged and opens the following authentic live block. The physical three-laptop audio run and the course staff's attack-demo clarifications are pending. [Acceptance sheet](ACCEPTANCE.md)

## Protocol

1. **AES-256-GCM** encrypts each WAV, receipt or live record with a fresh random key and a 12-byte nonce. The record header is associated data.
2. **RSA-3072-OAEP with SHA-256** wraps the fresh AES key using the receiving endpoint's public key. The wrapped key travels with the ciphertext.
3. **HMAC-SHA256** authenticates the header, wrapped key and encrypted body. The receiver verifies the HMAC first, checks the sequence, unwraps the AES key and verifies and decrypts the payload. It validates a WAV before acknowledging it and validates a live record before sending PCM to the speaker worker.

Each connection creates fresh RSA key pairs and 32-byte challenges. A domain-separated HMAC under the shared endpoint key authenticates each greeting, including its public RSA modulus and role. A hash of the ordered greetings defines the session ID. HKDF-SHA256 derives separate record HMAC keys by session, direction and record type. A and B keep their private keys in process memory. M forwards frames and can observe public greetings, record metadata and ciphertext. Availability and traffic-flow confidentiality are outside the design's guarantees. The project makes no formal forward-secrecy claim.

The application record adds 490 B to the payload, including a 46 B header, a 384 B RSA key wrap, a 12 B AES nonce, a 16 B GCM tag and a 32 B HMAC. TCP application framing adds a further 4 B.

## Voice Journey demo evidence

1. Start M in **Relay monitor**, or use `python relay.py --host RELAY_IP --evidence M.csv` with a fresh filename for each run.
2. Send and verify one note in each direction. From the studio's **Export → Endpoint journey CSV…** on A and B, save `A.csv` and `B.csv`. On M, use **Export relay CSV** to save `M.csv` if running the monitor. Export a relay capture before starting a new listener.
3. Collect the three event CSVs in one directory and run `python evidence.py A.csv M.csv B.csv` from that directory, using the full path to `evidence.py` if needed. Open `voice_journey_summary.md` for counts and median sender ACK time. Open `voice_journey.csv` for individual events.

The combined CSV associates events by session, message ID and original sender, then orders the stages by protocol. Relay rows contain frame metadata. Endpoint rows add WAV SHA-256 and sender ACK timing. Use the sender's elapsed time for latency because the three wall clocks may differ. The summary counts journeys with all five stages, matching audio digests and a verified ACK. Record playback and rejection outcomes in the physical acceptance sheet.

## Evidence
See the [physical acceptance sheet](ACCEPTANCE.md), the [IEEE article source](VoiceLink_Paper.docx) and the [discussion presentation](VoiceLink_Discussion.pptx). The presentation has a [static PDF preview](VoiceLink_Discussion.pdf). Use the Word article to export the submission PDF after adding the confirmed author details and physical results.
