"""Combine VoiceLink endpoint and relay evidence from a single demo run."""
import argparse
import csv
import time
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from statistics import median

FIELDS = ("utc", "session", "message_id", "sender", "observer", "stage",
          "frame_bytes", "wav_sha256", "ack_ms")
STAGES = ("voice sent", "voice forwarded", "voice verified", "ack forwarded", "ack verified")
LIVE_FIELDS = ("session_id", "stream_id", "sender", "receiver", "observer", "started_utc", "ended_utc",
               "elapsed_seconds", "audio_seconds", "audio_blocks", "speaker_blocks", "outcome")


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def event(sid, mid, sender, observer, stage, frame_bytes="", wav_sha256="", ack_ms=""):
    return utc_now(), sid.hex(), mid.hex(), sender, observer, stage, frame_bytes, wav_sha256, ack_ms


@dataclass(frozen=True)
class LiveTurn:
    session: bytes
    stream: bytes
    sender: str
    receiver: str
    observer: str
    started_utc: str = field(default_factory=utc_now)
    started: float = field(default_factory=time.monotonic)

    def finish(self, outcome, audio_blocks, audio_seconds, speaker_blocks=""):
        return (self.session.hex(), self.stream.hex(), self.sender, self.receiver, self.observer,
                self.started_utc, utc_now(), round(time.monotonic() - self.started, 3),
                audio_seconds, audio_blocks, speaker_blocks, outcome)


def write_csv(output, rows):
    writer = csv.writer(output)
    writer.writerow(FIELDS)
    writer.writerows(rows)


def write_live_csv(output, rows):
    writer = csv.writer(output)
    writer.writerow(LIVE_FIELDS)
    writer.writerows(rows)


def combine(inputs, timeline, summary):
    messages = defaultdict(list)
    for path, observer in zip(inputs, ("A", "M", "B"), strict=True):
        with path.open(newline="", encoding="utf-8-sig") as stream:
            reader = csv.DictReader(stream)
            if reader.fieldnames != list(FIELDS):
                raise ValueError(f"{path.name} is not a Voice Journey event export")
            for row in reader:
                sender, stage = row["sender"], row["stage"]
                if sender not in ("A", "B") or stage not in STAGES or row["observer"] != observer:
                    raise ValueError(f"Unexpected observer, sender or stage in {path.name}")
                peer = "B" if sender == "A" else "A"
                expected = (sender, "M", peer, "M", sender)[STAGES.index(stage)]
                if observer != expected:
                    raise ValueError(f"Inconsistent voice direction in {path.name}")
                messages[row["session"], row["message_id"], sender].append(row)

    if not messages:
        raise ValueError("The logs contain no voice events")

    totals = {"A": 0, "B": 0}
    completed = {"A": [], "B": []}
    rows = []
    for (_, _, sender), events in sorted(messages.items(), key=lambda item: min(r["utc"] for r in item[1])):
        totals[sender] += 1
        events.sort(key=lambda r: (STAGES.index(r["stage"]), r["utc"]))
        rows.extend(tuple(row[field] for field in FIELDS) for row in events)
        if tuple(row["stage"] for row in events) == STAGES:
            sent, forwarded, verified, _, ack = events
            if (sent["wav_sha256"] and sent["wav_sha256"] == verified["wav_sha256"]
                    and sent["frame_bytes"] and sent["frame_bytes"] == forwarded["frame_bytes"]):
                completed[sender].append(float(ack["ack_ms"]))

    with timeline.open("x", newline="", encoding="utf-8") as output:
        write_csv(output, rows)
    lines = [
        "# VoiceLink demo evidence", "",
        f"Sessions represented: {len({key[0] for key in messages})}", "",
        "| Direction | Notes observed | Complete with matching SHA-256 and verified ACK | Median sender ACK |",
        "|---|---:|---:|---:|",
    ]
    for sender, peer in (("A", "B"), ("B", "A")):
        timings = completed[sender]
        duration = f"{median(timings):.1f} ms" if timings else "—"
        lines.append(f"| {sender} → M → {peer} | {totals[sender]} | {len(timings)} | {duration} |")
    lines += [
        "", "The CSV groups events by session and message in protocol order.",
        "UTC values are local observations. ACK time uses the sender's monotonic clock.",
        "", "Record hardware playback and the negative-case outcome on the acceptance sheet.",
    ]
    with summary.open("x", encoding="utf-8") as output:
        output.write("\n".join(lines) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("endpoint_a", type=Path)
    parser.add_argument("relay", type=Path)
    parser.add_argument("endpoint_b", type=Path)
    parser.add_argument("--timeline", type=Path, default=Path("voice_journey.csv"))
    parser.add_argument("--summary", type=Path, default=Path("voice_journey_summary.md"))
    args = parser.parse_args()
    if (args.timeline.resolve() == args.summary.resolve()
            or args.timeline.exists() or args.summary.exists()):
        parser.error("Choose two different output paths that do not yet exist")
    try:
        combine((args.endpoint_a, args.relay, args.endpoint_b), args.timeline, args.summary)
    except (OSError, ValueError) as error:
        parser.error(str(error))
