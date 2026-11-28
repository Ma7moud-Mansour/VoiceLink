# CS401 evidence and discussion checklist

| Criterion | Marks | Evidence / expected observation | Status |
|---|---:|---|---|
| Related literature | 1 | Paper, bibliography and application to threat model | Draft |
| Crypto model | 2 | voice_protocol.py and paper; three nested stages and inverse; confirm chosen algorithms | Implemented / instructor choice pending |
| GUI | 2 | voicelink.py, record/preview/send/receive/reject. Capture actual screens on Windows | Implemented / physical check pending |
| Unit tests | 1 | test_results.txt, distinct unit cases and rejection reasons | Automated |
| Integration tests | 2 | test_three_stage_tcp and framing tests, two-way verified bytes and ACK | Automated |
| Three-laptop UAT | 1 | Record A→M→B and B→M→A, ~60 s spoken audio each | Pending |
| Passive analysis | 2 | Read M's frame sizes and timestamps; compare with playable audio and matching digests on A/B | Software ready / physical observation pending |
| Active analysis | 4 | Controlled negative and valid fixture. Receiver rejects invalid authentication; no playback or success ACK | Automated receiver evidence / TA acceptance and physical run pending |
| Presentation | 2 | Eight-slide draft, speaking notes and measurements | Add team details and actual demo evidence |
| IEEE article | 2 | Editable two-column paper and PDF | Add physical results and author information |
| Early submission | 1 | Paper and deck two days before confirmed slot; keep receipt | Confirm booking / actual submission pending |

## Physical run log
Record date, software revision, OS, device names, assigned roles, relay address, audio devices, discussion date and operators. Obtain permission for screenshots and spoken test notes.

| ID | Expected | Actual observation | Evidence / operator |
|---|---|---|---|
| UAT-01 | A speaks ~60 s; B verifies, plays and reports matching SHA-256 | Pending | |
| UAT-02 | B speaks ~60 s; A verifies, plays and reports matching SHA-256 | Pending | |
| UAT-03 | M displays direction, size and timing; M has no shared key | Pending | |
| UAT-04 | B plays valid fixture; rejects negative fixture; A sees no success ACK for it | Pending | |
| UAT-05 | Disconnect, reconnect and send a new valid note | Pending | |

Capture role screenshots, anonymized CSV and actual error outcomes. Record separately whether the TA accepts the active-case format. Team member 1 can operate A and explain crypto; member 2 can operate B and explain testing. Walk the examiner through M together.
