"""Offline test (c) for the local fast path: YOUR phrases, in YOUR voice. No Gemini requests,
no mouse or keyboard input.

1. Write tests/fastpath_voice_phrases.json yourself: a JSON list like
     [{"id": "fp01", "say": "click the privacy tab", "expect": "act",
       "action": {"a": "click", "name": "Privacy"}},
      {"id": "fp02", "say": "open the browser please", "expect": "gemini"}]
   expect: "act" (must act exactly as "action"), "gemini" (must not act locally) or "either".
   "action" is optional; without it the script shows what would happen and you judge it.
   Click targets must be names on the made-up screen in tests/fastpath_phrases.json ("screen"),
   apps a known app or one of its "start_menu" names.
2. Record:  .venv\\Scripts\\python bench\\record_tasks.py --takes 1 --tasks tests\\fastpath_voice_phrases.json
3. Check:   .venv\\Scripts\\python tests\\check_fastpath_voice.py

What Vosk HEARD is what the fast path gets, so a misheard phrase must hand over or still act correctly.
"""
from __future__ import annotations

import json
import os
import sys
import threading
from pathlib import Path

os.environ.setdefault("GEMINI_API_KEY", "offline-test-key")
HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

from agent import fastpath  # noqa: E402
from agent.listener import Listener, WavSource, load_model  # noqa: E402
from check_fastpath_phrases import DATA, allowed, canon, fake_snapshot  # noqa: E402

PHRASES = HERE / "fastpath_voice_phrases.json"
AUDIO = ROOT / "bench" / "audio"


def main() -> int:
    if not PHRASES.exists():
        print(f"Missing {PHRASES.name}: see the instructions at the top of this script.")
        return 2
    phrases = json.loads(PHRASES.read_text(encoding="utf-8"))
    snap = fake_snapshot()
    fastpath.load_shortcuts({n: f"C:/fake/{n}.lnk" for n in DATA["start_menu"]})
    load_model()
    listener = None
    counts = {"ok_local": 0, "ok_handover": 0, "missed": 0, "WRONG": 0, "judge": 0, "no_audio": 0}
    for p in phrases:
        wav = AUDIO / f"{p['id']}_1.wav"
        if not wav.exists():
            counts["no_audio"] += 1
            print(f"   no_audio     {p['say']!r}")
            continue
        src = WavSource(wav, realtime=False).start()
        if listener is None:
            listener = Listener(src)
        listener.source = src
        listener.calibrate()
        utt = listener.listen(threading.Event())
        heard = utt.text if utt else ""
        acts, info = fastpath.plan(heard, snap)
        got = [canon(a, snap) for a in acts] if acts else None
        expect = p.get("expect")
        options = [p["action"]] if "action" in p else []
        if got is None:
            verdict = "missed" if expect == "act" else ("ok_handover" if expect else "judge")
        elif expect == "gemini" or len(got) != 1:
            verdict = "WRONG"
        elif options:
            verdict = "ok_local" if any(allowed(o, got[0], snap) for o in options) else "WRONG"
        else:
            verdict = "judge"  # local action without a stated expectation: you decide
        counts[verdict] += 1
        shown = got if got else f"-> Gemini ({info.get('handover', '?')})"
        print(f"   {verdict:12} said {p['say']!r}\n{'':16}heard {heard!r}\n{'':16}{shown}")
    print("\nvoice: " + "  ".join(f"{k}={v}" for k, v in counts.items()))
    return 1 if counts["WRONG"] else 0


if __name__ == "__main__":
    sys.exit(main())
