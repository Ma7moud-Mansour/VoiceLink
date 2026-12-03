# CS401 evidence and discussion checklist

This checklist follows the official Fall 2026 CS401 cryptography rubric, pages 1–3, and the 1 December course email. VoiceLink v3 uses AES, RSA and HMAC for notes and live audio. The 26 automated Windows tests passed on 3 December 2026. Physical acceptance and submission evidence remain open. [IEEE conference template](https://www.overleaf.com/latex/templates/ieee-conference-template/grfzhhncsfqn)

| Criterion | Marks | Evidence / expected observation | Status |
|---|---:|---|---|
| Related literature | 1 | The article cites five research papers from 2022–2026 covering encrypted voice metadata, pre-shared-key security, hybrid RSA key transport and encryption performance | Documented |
| Crypto model | 2 | voice_protocol.py and the article document AES-256-GCM, RSA-3072-OAEP and HMAC-SHA256 with verification before unwrapping | Implemented and tested |
| GUI | 2 | Qt Voice studio, Relay monitor and Local lab. Show Start live, Sending live, Receiving live, and the Live frames counter | Windows Qt integration tested / physical audio pending |
| Unit tests | 1 | More than five unit cases, including HMAC-first rejection, RSA recipient-key checks, GCM header authentication, replay and WAV validation | Automated |
| Integration tests | 2 | Two-way verified WAV and ACK through M. Simulated mic and speaker verify matching live PCM before each sender stops | Automated |
| Three-laptop UAT | 1 | Live speech from A through M to B and from B through M to A, approximately 60 s per turn. Export **Live session CSV…** on A and B and match rows by session and stream ID | Pending |
| Passive analysis | 2 | Relay monitor shows direction, frame size, timestamps and ciphertext. Local Lab plays verified test speech. A separately controls a live listening feature for its own microphone | Relay observation and isolated playback verified / course approval of the demonstration format pending |
| Active analysis | 4 | Local lab verifies that B discards one altered synthetic live block and accepts the next authentic PCM block. The record fingerprints differ | Integrity demonstration verified / required audible modification and sender voice behavior pending course clarification |
| Presentation | 2 | Ten slides with the live GUI, cryptographic equations, animated route, editable cost chart and test results | Complete institutional email and verified physical results before submitting |
| IEEE article | 2 | Editable IEEE-format article with math, architecture, two GUI views, a benchmark chart and results tables | Complete author details and physical results before submitting |
| Early submission | 1 | Paper and deck two days before confirmed slot; keep receipt | Confirm booking / actual submission pending |

The course email calls for real-time voice. The remaining course clarifications cover the test credential for the A–B connection, intelligible passive playback, and the expected active audio output.

## Physical run log
Record date, software revision, OS, device names, assigned roles, relay address, audio devices, discussion date and operators. Obtain permission for screenshots and spoken test notes.

| ID | Expected | Actual observation | Evidence / operator |
|---|---|---|---|
| UAT-01 | A speaks live for about 60 s and B hears A before A stops | Pending | |
| UAT-02 | B speaks live for about 60 s and A hears B before B stops | Pending | |
| UAT-03 | M shows live frame direction, size and timestamp for both turns | Pending | |
| UAT-04 | Demonstrate the active and passive audio outcomes with the format confirmed by course staff | Pending clarification | |
| UAT-05 | Disconnect, reconnect and send a new valid note | Pending | |

Capture role screenshots, both endpoint CSVs and actual error outcomes. Check `audio_seconds` in each direction and compare the receiver's `speaker_blocks` with its verified `audio_blocks`. Record what the participants heard and whether the TA accepts the active-case format. Team member 1 can operate A and explain crypto. Team member 2 can operate B and explain testing. Walk the examiner through M together.

## Rehearsal before the physical run

Open **Local lab → Run rehearsal** to show the two 60-second notes and four relay frames. Under **Active MITM check**, compare the record fingerprints at A and M and verify the rejection and recovery at B. Export the evidence ZIP for the note timeline and integrity check summary. Record the live three-laptop run in the table above. The supplied rubric lists 20 regular marks.

## Before submitting the draft report and slides

- Replace the author and email placeholders with confirmed team details. Replace or remove the acknowledgement placeholder.
- Add the UAT date, revision, device roles, spoken audio duration and live playback checks in both directions. Keep note SHA-256 and ACK measurements with the note results. Verify that the report and slides use the same results.
- Add the physical observations to the presentation. The current automation results are in [test_results.txt](test_results.txt).
- Confirm the demo format and discussion slot. Save the submission receipt with its timestamp and the final versions.
