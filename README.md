# VoiceLink
A native desktop app for encrypted voice notes in CS401. **Voice studio** records and exchanges notes, **Relay monitor** runs the keyless TCP relay, and **Local lab** rehearses the protocol with synthetic audio.

## Install and start

Use 64-bit Python 3.12. From the project directory in PowerShell:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
```

Launch with `./.venv/Scripts/python.exe voicelink.py`.

Open **Local lab → Run rehearsal** to demonstrate the protocol on this computer. Two distinct 60-second WAVs cross a real loopback relay. The passive log shows M's four forwarded frames, and the endpoints verify both WAV digests and ACKs. In the **Active MITM check**, M changes a separate synthetic record on private rehearsal links. The panel shows the two record fingerprints and B's rejection, with no audio or ACK released. **Export evidence** saves the three role logs, the merged timeline and a summary with the active check. **Load sample in studio** opens a synthetic note for preview or an endpoint exchange.

Press **F11** for fullscreen, **Ctrl+1/2/3** to switch views, and **Ctrl+R**, **Ctrl+O** or **Ctrl+Enter** in the studio to record, import or send.

## Run on three Windows laptops

Install the current VoiceLink v2 build on A, B and M, then connect them to the same LAN. On M, find its Wi-Fi IPv4 address with `ipconfig`. In **Relay monitor**, enter that address and select **Start relay**. The terminal remains an option:

```powershell
.\.venv\Scripts\python relay.py --host 192.168.1.30 --port 4180
```

On A, choose **Connect endpoint → Create key…** or generate the key once from the terminal. Copy it directly to B via a trusted separate channel and keep it on the endpoints.

```powershell
.\.venv\Scripts\python voicelink.py --new-key endpoint.key
.\.venv\Scripts\python voicelink.py
```

On A and B, open **Connect endpoint**, choose the corresponding role, enter M's LAN address and port, and select the shared 32-byte key file. The endpoints create their own temporary RSA keys for this connection. Connect both within 30 seconds. Once each endpoint has authenticated the other's RSA public key, the studio shows **Awaiting verified record**. The first verified record changes it to **Peer authenticated**.

Record up to a minute or open a mono 16 kHz 16-bit PCM WAV. **Send note** encrypts the draft. Select a conversation row to inspect the measured layer timings, byte counts, digest and receipt in **Voice Journey**. **Delivered** means the sender verified the receiver's acknowledgement of the audio bytes. For acceptance, play the note on the other laptop and record the observation. Reconnect both endpoints after a disconnection.

## Reproduce the checks
Run the following with the project Python interpreter:

```text
python -m unittest -v
python benchmark.py
```

The integration tests exercise both 60-second directions through real TCP, the desktop relay monitor, the receiver's rejection state and evidence export. The benchmark writes ten repetitions and per-stage timings to `cost_lens.csv`. Per-stage timings exclude RSA key-pair generation, session MAC-key derivation and TCP transport. [Windows test results](test_results.txt)

The Local Lab active check uses the same receiver verification and receipt path as the local valid exchanges. The unchanged control opens successfully. B rejects the ciphertext changed by M before releasing audio, and the check verifies that no ACK was queued on the relay-facing link. The physical three-laptop acceptance run remains separate.

## Protocol

1. **AES-256-GCM** encrypts the WAV or receipt with a fresh random key and a 12-byte nonce. The record header is associated data.
2. **RSA-3072-OAEP with SHA-256** wraps the fresh AES key using the receiving endpoint's public key. The wrapped key travels with the ciphertext.
3. **HMAC-SHA256** authenticates the header, wrapped key and encrypted body. The receiver verifies the HMAC first, checks the sequence, unwraps the AES key and verifies and decrypts the payload. It validates the WAV before acknowledging it.

Each connection creates fresh RSA key pairs and 32-byte challenges. A domain-separated HMAC under the shared endpoint key authenticates each greeting, including its public RSA modulus and role. A hash of the ordered greetings defines the session ID. HKDF-SHA256 derives separate record HMAC keys by session, direction and record type. A and B keep their private keys in process memory. M forwards frames and can observe public greetings, record metadata and ciphertext. Availability and traffic-flow confidentiality are outside the design's guarantees. The project makes no formal forward-secrecy claim.

The application record adds 490 B to the payload, including a 46 B header, a 384 B RSA key wrap, a 12 B AES nonce, a 16 B GCM tag and a 32 B HMAC. TCP application framing adds a further 4 B.

## Voice Journey demo evidence

1. Start M in **Relay monitor**, or use `python relay.py --host RELAY_IP --evidence M.csv` with a fresh filename for each run.
2. Send and verify one note in each direction. From the studio's **Export → Endpoint journey CSV…** on A and B, save `A.csv` and `B.csv`. On M, use **Export relay CSV** to save `M.csv` if running the monitor. Export a relay capture before starting a new listener.
3. Collect the three event CSVs in one directory and run `python evidence.py A.csv M.csv B.csv` from that directory, using the full path to `evidence.py` if needed. Open `voice_journey_summary.md` for counts and median sender ACK time. Open `voice_journey.csv` for individual events.

The combined CSV associates events by session, message ID and original sender, then orders the stages by protocol. Relay rows contain frame metadata. Endpoint rows add WAV SHA-256 and sender ACK timing. Use the sender's elapsed time for latency because the three wall clocks may differ. The summary counts journeys with all five stages, matching audio digests and a verified ACK. Record playback and rejection outcomes in the physical acceptance sheet.

## Evidence
See the [official rubric review and physical acceptance sheet](ACCEPTANCE.md) and the [current IEEE article](VoiceLink_Paper.docx). The existing PDF and slide deck are earlier drafts. Add confirmed author details and the physical results before exporting the submission copies.
