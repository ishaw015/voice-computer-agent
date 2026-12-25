"""Record each benchmark command once in your own voice, so every test hears identical audio.

    .venv\\Scripts\\python bench\\record_tasks.py            # all tasks, 2 takes each
    .venv\\Scripts\\python bench\\record_tasks.py --takes 1 --only open_notepad
    .venv\\Scripts\\python bench\\record_tasks.py --takes 1 --tasks tests\\fastpath_voice_phrases.json

Files go to bench\\audio\\<id>_<take>.wav (git-ignored: they are your voice).
Each file starts with 1 s of silence: the agent measures room noise from it.
"""
from __future__ import annotations

import argparse
import array
import json
import sys
import time
import wave
from pathlib import Path

import sounddevice as sd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from agent import config  # noqa: E402

AUDIO = ROOT / "bench" / "audio"
LEAD_S, TOTAL_S = 1.0, 4.5   # silence before "speak now", total length
WARMUP_S = 1.0               # discarded: the mic sends near-silence right after opening


def record(path: Path) -> tuple[int, float]:
    block = config.SAMPLE_RATE * config.CHUNK_MS // 1000
    frames = bytearray()
    with sd.RawInputStream(samplerate=config.SAMPLE_RATE, channels=1, dtype="int16",
                           blocksize=block, latency="low") as s:
        for _ in range(int(WARMUP_S * 1000 / config.CHUNK_MS)):
            s.read(block)
        n = int(TOTAL_S * 1000 / config.CHUNK_MS)
        for i in range(n):
            if i == int(LEAD_S * 1000 / config.CHUNK_MS):
                print("   >>> SPEAK NOW <<<", flush=True)
            data, _ = s.read(block)
            frames += bytes(data)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(config.SAMPLE_RATE)
        w.writeframes(bytes(frames))
    samples = array.array("h", bytes(frames))
    peak = max(abs(x) for x in samples)
    lead = samples[: int(LEAD_S * config.SAMPLE_RATE)]
    lead_peak = max(abs(x) for x in lead) if lead else 0
    return peak, lead_peak


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--takes", type=int, default=2)
    p.add_argument("--only", nargs="*", help="task ids to record")
    p.add_argument("--tasks", default=str(ROOT / "bench" / "tasks.json"),
                   help="JSON list of {id, say}; e.g. tests/fastpath_voice_phrases.json")
    args = p.parse_args()
    tasks = json.loads(Path(args.tasks).read_text(encoding="utf-8"))
    if args.only:
        tasks = [t for t in tasks if t["id"] in args.only]
    AUDIO.mkdir(parents=True, exist_ok=True)
    print("For each command: press Enter, stay quiet until SPEAK NOW, then say it once, normally.\n")
    for t in tasks:
        for take in range(1, args.takes + 1):
            path = AUDIO / f"{t['id']}_{take}.wav"
            while True:
                input(f'[{t["id"]} take {take}] Say: "{t["say"]}"   (press Enter to start)')
                time.sleep(0.2)
                peak, lead_peak = record(path)
                problems = []
                if peak < 1000:
                    problems.append("very quiet: move closer or speak up")
                if peak >= 32000:
                    problems.append("clipped: too loud")
                if lead_peak > 2000:
                    problems.append("sound before SPEAK NOW")
                if not problems:
                    print(f"   saved {path.name} (peak {peak})\n")
                    break
                print(f"   problem: {', '.join(problems)}. Let's redo it.")
    print("Done.")


if __name__ == "__main__":
    main()
