"""Subprocess client that runs Seed-VC in .venv-vc without polluting VoiceLink's .venv."""
import json
import subprocess
import threading
from pathlib import Path

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
ROOT = Path(__file__).resolve().parent
DEFAULT_VC_PYTHON = ROOT / ".venv-vc" / "Scripts" / "python.exe"
DEFAULT_SEED_VC_DIR = ROOT / "seed-vc"
WORKER_SCRIPT = ROOT / "seed_vc_worker.py"


def seed_vc_available(vc_python=DEFAULT_VC_PYTHON, seed_vc_dir=DEFAULT_SEED_VC_DIR):
    return Path(vc_python).is_file() and (Path(seed_vc_dir) / "inference.py").is_file()


class SeedVCCloner:
    """Keeps a warm Seed-VC worker process alive for fast repeated voice cloning."""

    def __init__(self, vc_python=DEFAULT_VC_PYTHON, seed_vc_dir=DEFAULT_SEED_VC_DIR):
        self.vc_python = Path(vc_python)
        self.seed_vc_dir = Path(seed_vc_dir)
        self._lock = threading.Lock()
        self._proc = None
        self.device = ""

    def _ensure_started(self, on_status=None):
        if self._proc is not None and self._proc.poll() is None:
            return
        if not seed_vc_available(self.vc_python, self.seed_vc_dir):
            raise RuntimeError(
                "Seed-VC environment (.venv-vc and seed-vc/) is not installed yet."
            )
        if on_status:
            on_status("Starting Seed-VC worker...")
        self._proc = subprocess.Popen(
            [str(self.vc_python), "-u", str(WORKER_SCRIPT), "--seed-vc-dir", str(self.seed_vc_dir)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=NO_WINDOW,
        )
        while True:
            line = self._proc.stdout.readline()
            if not line:
                err = (self._proc.stderr.read() or "").strip()
                self._proc = None
                raise RuntimeError(err.splitlines()[-1] if err else "Seed-VC worker exited unexpectedly.")
            line = line.strip()
            if not line.startswith("{"):
                continue
            event = json.loads(line)
            kind = event.get("type")
            if kind == "status" and on_status:
                on_status(event.get("message", ""))
            elif kind == "ready":
                self.device = event.get("device", "")
                if on_status:
                    on_status(f"Seed-VC ready on {self.device}.")
                return
            elif kind == "error":
                raise RuntimeError(event.get("error", "Seed-VC failed to load."))

    def clone(self, source_wav, target_wav, output_wav, diffusion_steps=20, on_status=None):
        with self._lock:
            self._ensure_started(on_status=on_status)
            req = {
                "cmd": "clone",
                "source": str(Path(source_wav).resolve()),
                "target": str(Path(target_wav).resolve()),
                "output": str(Path(output_wav).resolve()),
                "diffusion_steps": int(diffusion_steps),
            }
            self._proc.stdin.write(json.dumps(req) + "\n")
            self._proc.stdin.flush()
            while True:
                line = self._proc.stdout.readline()
                if not line:
                    err = (self._proc.stderr.read() or "").strip()
                    self._proc = None
                    raise RuntimeError(err.splitlines()[-1] if err else "Seed-VC worker crashed during cloning.")
                line = line.strip()
                if not line.startswith("{"):
                    continue
                event = json.loads(line)
                kind = event.get("type")
                if kind == "status" and on_status:
                    on_status(event.get("message", ""))
                elif kind == "cloned":
                    return Path(event["output"]), float(event["seconds"]), float(event["elapsed"])
                elif kind == "error":
                    raise RuntimeError(event.get("error", "Voice cloning failed."))

    def shutdown(self):
        proc = self._proc
        self._proc = None
        if proc is not None and proc.poll() is None:
            try:
                proc.stdin.write(json.dumps({"cmd": "quit"}) + "\n")
                proc.stdin.flush()
                proc.wait(timeout=2)
            except Exception:
                proc.kill()
