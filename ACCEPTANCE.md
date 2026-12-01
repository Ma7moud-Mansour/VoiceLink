# CS401 evidence and discussion checklist

This checklist follows the official Fall 2026 CS401 cryptography rubric, pages 1–3. The documentation handout points to the [IEEE conference template](https://www.overleaf.com/latex/templates/ieee-conference-template/grfzhhncsfqn). VoiceLink v2 implements the team-confirmed AES, RSA and HMAC requirement. The 21 automated Windows tests passed on 1 December 2026. Physical acceptance and submission evidence remain open.

| Criterion | Marks | Evidence / expected observation | Status |
|---|---:|---|---|
| Related literature | 1 | The article cites five research papers from 2022–2026 covering encrypted voice metadata, pre-shared-key security, hybrid RSA key transport and encryption performance | Documented |
| Crypto model | 2 | voice_protocol.py and the article document AES-256-GCM, RSA-3072-OAEP and HMAC-SHA256 with verification before unwrapping | Implemented and tested |
| GUI | 2 | Qt Voice studio, Relay monitor and Local lab. Capture record, preview, send, receive and rejection screens on Windows | Windows Qt integration tested / hardware playback and recording pending |
| Unit tests | 1 | More than five unit cases, including HMAC-first rejection, RSA recipient-key checks, GCM header authentication, replay and WAV validation | Automated |
| Integration tests | 2 | test_three_stage_tcp and framing tests, two-way verified bytes and ACK | Automated |
| Three-laptop UAT | 1 | Record A→M→B and B→M→A, ~60 s spoken audio each | Pending |
| Passive analysis | 2 | In Relay monitor, compare M's direction, frame sizes, timestamps and ciphertext tail with matching audio digests on A/B | Software ready / physical observation pending |
| Active analysis | 4 | In Local Lab, M receives a valid synthetic record from A, changes its ciphertext on private rehearsal links and forwards it to B. The record fingerprints differ. B rejects it before playback and emits no ACK. | Local demonstration verified / instructor acceptance of demo format pending |
| Presentation | 2 | Eight-slide PowerPoint with diagram GIF and cost chart | Update with current GUI and results, full author details, explicit math, and verified acceptance evidence |
| IEEE article | 2 | Editable IEEE-format article with math, architecture, two GUI views, a benchmark chart and results tables | Complete author details and physical results before submitting |
| Early submission | 1 | Paper and deck two days before confirmed slot; keep receipt | Confirm booking / actual submission pending |

The rubric requires approximately one-minute voice messages in both directions across three laptops. The implementation setting handout also illustrates direct one-to-one streaming and one-to-many broadcast. VoiceLink uses the three-device rubric topology with two endpoint clients and one TCP listener at M. Check with course staff if live streaming or the one-to-many example is an additional expectation for this project.

## Physical run log
Record date, software revision, OS, device names, assigned roles, relay address, audio devices, discussion date and operators. Obtain permission for screenshots and spoken test notes.

| ID | Expected | Actual observation | Evidence / operator |
|---|---|---|---|
| UAT-01 | A speaks ~60 s; B verifies, plays and reports matching SHA-256 | Pending | |
| UAT-02 | B speaks ~60 s; A verifies, plays and reports matching SHA-256 | Pending | |
| UAT-03 | M displays direction, size and timing; M has no shared key | Pending | |
| UAT-04 | Show that M changes the protected record in the instructor-approved active demonstration and that B rejects it without audio or a success ACK | Pending | |
| UAT-05 | Disconnect, reconnect and send a new valid note | Pending | |

Capture role screenshots, anonymized CSV and actual error outcomes. Record separately whether the TA accepts the active-case format. Team member 1 can operate A and explain crypto; member 2 can operate B and explain testing. Walk the examiner through M together.

## Rehearsal before the physical run

Open **Local lab → Run rehearsal** to show the two 60-second exchanges and four passive relay frames. Under **Active MITM check**, compare the record fingerprints at A and M and inspect the rejection at B. Export the evidence ZIP for the merged valid timeline and the active check summary. Record the three-laptop run in the table above. The supplied rubric assigns 20 regular marks and lists no bonus allocation for these features.

## Before submitting the draft report and slides

- Replace the author and email placeholders with confirmed team details. Replace or remove the acknowledgement placeholder.
- Add the UAT date, revision, device roles, human audio duration, matched SHA-256 values, playback checks, and evidence from both directions. Verify that the report and slides use the same results and distinguish the local crypto benchmark from physical LAN ACK timings.
- Update the presentation with the current automation result from [test_results.txt](test_results.txt). Show one complete **Voice Journey** and include the three-device timeline and a one-page summary if the team presents the extra evidence.
- Confirm the demo format and discussion slot. Save the submission receipt with its timestamp and the final versions.
