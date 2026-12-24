"""Compare Vosk models on the same recordings of your voice (no Gemini, no actions).

    .venv\\Scripts\\python bench\\compare_asr.py

For each model and recording it reports the transcript, word error rate against
the expected text, and the delay from end of speech to final transcript
(real-time playback, same end-of-speech detection as the agent).
Results are appended to bench\\results\\asr-compare.jsonl.
"""
from __future__ import annotations

import json
import sys
import threading
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import agent  # noqa: E402,F401  (DPI awareness, package setup)
from agent import config  # noqa: E402
from agent.listener import Listener, WavSource  # noqa: E402
from vosk import Model  # noqa: E402

MODELS = ["vosk-model-small-en-us-0.15", "vosk-model-small-en-in-0.4"]


def norm(s: str) -> list[str]:
    return "".join(c if c.isalnum() or c == " " else " " for c in s.lower()).split()


def merge_splits(ref: list[str], hyp: list[str]) -> list[str]:
    """'note pad' -> 'notepad' when the reference has 'notepad' (and the reverse), so a
    spelling split is not scored as two errors."""
    refset, out, i = set(ref), [], 0
    while i < len(hyp):
        if i + 1 < len(hyp) and hyp[i] + hyp[i + 1] in refset:
            out.append(hyp[i] + hyp[i + 1])
            i += 2
            continue
        out.append(hyp[i])
        i += 1
    return out


def same(ref: str, hyp: str) -> bool:
    return "".join(norm(ref)) == "".join(norm(hyp))


def wer(ref: str, hyp: str) -> float:
    r, h = norm(ref), norm(hyp)
    h = merge_splits(r, h)
    r = merge_splits(h, r)
    d = list(range(len(h) + 1))
    for i in range(1, len(r) + 1):
        prev, d[0] = d[0], i
        for j in range(1, len(h) + 1):
            cur = min(d[j] + 1, d[j - 1] + 1, prev + (r[i - 1] != h[j - 1]))
            prev, d[j] = d[j], cur
    return d[len(h)] / max(1, len(r))


def main():
    import argparse
    p = argparse.ArgumentParser()
    p.add_argument("--audio", type=Path, default=ROOT / "bench" / "audio", help="folder of <id>_<take>.wav files")
    p.add_argument("--no-save", action="store_true", help="don't append to the results file")
    args = p.parse_args()
    tasks = {t["id"]: t["say"] for t in json.loads((ROOT / "bench" / "tasks.json").read_text())}
    wavs = sorted(args.audio.glob("*.wav"))
    wavs = [w for w in wavs if w.stem.rsplit("_", 1)[0] in tasks]
    if not wavs:
        sys.exit("No recordings yet. Run bench\\record_tasks.py first.")
    out = config.RESULTS_DIR / "asr-compare.jsonl"
    config.RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    summary = {}
    for name in MODELS:
        import agent.listener as L
        L._model = Model(str(ROOT / "models" / name))   # swap the shared model
        listener = Listener(WavSource(wavs[0]))         # one warmed recognizer per model
        rows = []
        print(f"\n=== {name} ===")
        for w in wavs:
            ref = tasks[w.stem.rsplit("_", 1)[0]]
            src = WavSource(w).start()
            listener.source = src
            listener.calibrate()
            u = listener.listen(threading.Event())
            hyp = u.text if u else ""
            delay = round((u.final_time - u.speech_end) * 1000) if u else None
            e = wer(ref, hyp)
            rows.append({"model": name, "file": w.name, "expected": ref, "heard": hyp,
                         "wer": round(e, 3), "exact": same(ref, hyp), "transcript_ms": delay})
            mark = "OK " if same(ref, hyp) else "   "
            print(f"  {mark}{w.name:24} heard {hyp!r:32} WER {e:.2f}  transcript +{delay} ms")
        if not args.no_save:
            with open(out, "a", encoding="utf-8") as f:
                for r in rows:
                    f.write(json.dumps({"time": datetime.now().isoformat(timespec="seconds"), **r}) + "\n")
        delays = sorted(r["transcript_ms"] for r in rows if r["transcript_ms"] is not None)
        summary[name] = (sum(r["exact"] for r in rows), len(rows),
                         sum(r["wer"] for r in rows) / len(rows),
                         delays[len(delays) // 2] if delays else None, delays[-1] if delays else None)
    print("\nmodel                          exact   mean WER   median / worst transcript delay")
    for name, (ok, n, mw, med, worst) in summary.items():
        print(f"{name:30} {ok:2}/{n:<3}  {mw:8.2f}   {med} / {worst} ms")
    if not args.no_save:
        print(f"\nSaved to {out}")


if __name__ == "__main__":
    main()
