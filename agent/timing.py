"""Timers. Every command gets a Trace: named timestamps measured from the end of speech."""
from __future__ import annotations

import json
import time
from datetime import date, datetime

from . import config

now = time.perf_counter

# Order in which marks are printed.
ORDER = ["speech_end", "transcript_ready", "screen_ready", "ui_ready", "request_sent",
         "first_token", "plan_ready", "ask_asked", "ask_done", "confirm_asked", "confirm_done", "target_verified",
         "first_action", "done"]


class Trace:
    """Timestamps for one spoken command. The first value set for a mark wins."""

    def __init__(self, mode: str):
        self.mode = mode
        self.marks: dict[str, float] = {}
        self.info: dict = {}

    def mark(self, name: str, t: float | None = None) -> None:
        self.marks.setdefault(name, now() if t is None else t)

    def relative_ms(self) -> dict[str, float]:
        base = self.marks.get("speech_end")
        if base is None:
            return {}
        return {k: round((v - base) * 1000, 1) for k, v in self.marks.items()}

    def report(self) -> str:
        rel = self.relative_ms()
        parts = [f"{k} {rel[k]:+.0f}" for k in ORDER if k in rel and k != "speech_end"]
        label = "command start" if self.info.get("input") == "text" else "end of speech"
        return f"  ms after {label}: " + " | ".join(parts)

    def save(self):
        config.RESULTS_DIR.mkdir(parents=True, exist_ok=True)
        record = {"time": datetime.now().isoformat(timespec="seconds"), "mode": self.mode,
                  "model": config.MODEL, "ms": self.relative_ms(), **self.info}
        path = config.RESULTS_DIR / f"{self.mode}-{datetime.now():%Y%m%d}.jsonl"
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, default=str) + "\n")
        return path


def count_request() -> int:
    """Count Gemini generation requests per day, to keep an eye on the free quota."""
    config.RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    path = config.RESULTS_DIR / "usage.json"
    data = json.loads(path.read_text()) if path.exists() else {}
    key = date.today().isoformat()
    data[key] = data.get(key, 0) + 1
    path.write_text(json.dumps(data, indent=1))
    return data[key]
