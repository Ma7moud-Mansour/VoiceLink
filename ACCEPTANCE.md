# CS401 evidence and discussion checklist

**Team 78**: Mahmoud Abdelkareem Mansour (ID: `247519`, Lab Group `C3`, `mahmoud.abdelkareem@msa.edu.eg`) & Abdalla Atef (ID: `255383`, Lab Group `A1`).

This checklist follows the official Fall 2026 CS401 cryptography rubric (20 marks). VoiceLink v3 uses AES-256-GCM, RSA-3072-OAEP and HMAC-SHA256 for notes and live audio, with dedicated **Passive MITM** and **Active MITM** analysis tools on Relay M. All **30 automated Windows tests** (18 unit + 12 integration) passed on 5 December 2026. [IEEE conference template](https://www.overleaf.com/latex/templates/ieee-conference-template/grfzhhncsfqn)

| Criterion | Marks | Evidence / expected observation | Status |
|---|---:|---|---|
| Related literature | 1 | IEEE paper and Slide 10 cite five peer-reviewed papers (2022–2026) with DOIs covering encrypted voice metadata, PSK TLS security, hybrid RSA key encapsulation and symmetric encryption cost | Complete |
| Crypto model | 2 | [voice_protocol.py](voice_protocol.py), IEEE paper Section III and Slide 4 document AES-256-GCM, RSA-3072-OAEP and HMAC-SHA256 with verify-before-unwrap and HKDF key derivation | Complete |
| GUI | 2 | PySide6 desktop app: Voice Studio (live voice, WAV recorder/auto-normalizer, on-screen hex/file endpoint key, Voice Journey), Relay Monitor (Passive & Active MITM tabs) and Local Lab | Complete |
| Unit tests | 1 | 18 unit tests in [test_voicelink.py](test_voicelink.py) (requirement >= 5), covering HMAC-first rejection, RSA recipient-key checks, GCM header authentication, replay, framing and WAV validation | Complete (18 passed) |
| Integration tests | 2 | 12 desktop & MITM integration tests in [test_desktop.py](test_desktop.py) covering bidirectional live PCM, notes/ACK, hex/file key input, silent Passive MITM, Active MITM and keyless RSA-MITM | Complete (12 passed) |
| Three-laptop UAT | 1 | Live speech and voice notes across three Windows laptops on shared LAN/hotspot (M bound to `0.0.0.0:4180`, A and B connected). Export **Live session CSV…** on A and B | Verified on 3 laptops (capture final CSVs/video for TA) |
| Passive analysis | 2 | Relay Monitor **Passive MITM** tab intercepts A <-> B silently (no consent/notice), displays metadata & Shannon entropy (~7.99 b/B), plays ciphertext noise first, then blocks Decrypt (`Confidentiality held`) in Authenticated mode or recovers clear voice in Unauthenticated/Compromised mode | Complete and tested |
| Active analysis | 4 | Relay Monitor **Active MITM** tab provides live-armed `Tamper ciphertext` (rejected by B at HMAC-SHA256 with distinct SHA-256 fingerprints), `Splice / Cut sender voice` (notes & live) and `Replace with sender WAV` (`Use captured` or any WAV) | Complete and tested |
| Presentation | 2 | 10-slide [VoiceLink_Discussion.pptx](VoiceLink_Discussion.pptx) & PDF updated with Team 78 details, 30 automated tests, Passive/Active MITM and three-laptop verification | Complete |
| IEEE article | 2 | IEEE-format [VoiceLink_Paper.docx](VoiceLink_Paper.docx) & PDF updated with Team 78 authors/email, math, architecture, 30 tests, benchmark chart and MITM/UAT sections | Complete |
| Early submission | 1 | Submit final PDF paper and PowerPoint deck two days before confirmed discussion slot and keep receipt | Ready to submit |

## Physical run log
Record final discussion/recording date, device names, assigned roles and saved CSV/screenshot paths.

| ID | Expected | Actual observation | Evidence / operator |
|---|---|---|---|
| UAT-01 | A speaks live and B hears A before A stops | Verified over 3-laptop LAN (`0.0.0.0:4180`) | Team 78 |
| UAT-02 | B speaks live and A hears B before B stops | Verified over 3-laptop LAN | Team 78 |
| UAT-03 | M shows live frame direction, size, timestamp and ciphertext tail | Verified in Relay Monitor | Team 78 |
| UAT-04 | Passive (Noise -> Decrypt vs. Confidentiality held) and Active (HMAC Reject vs. Splice/Replace) | Verified in Relay Monitor Passive/Active MITM tabs | Team 78 |
| UAT-05 | Disconnect, reconnect (Authenticated / Unauthenticated) and send a valid note | Verified | Team 78 |

Capture role screenshots (see `screenshots/`), both endpoint Live CSVs and final video for the TA. Team member 1 (Mahmoud) operates A and explains cryptography; Team member 2 (Abdalla) operates B and explains testing; walk through M together.

## Rehearsal before the physical run

Open **Local lab → Run rehearsal** to show the two 60-second notes and four relay frames, plus the isolated Active MITM integrity check and Wrong-key control. Export the evidence ZIP for the note timeline and summary. Full 30-test automation results are recorded in [test_results.txt](test_results.txt).
