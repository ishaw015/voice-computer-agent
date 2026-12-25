"""Offline test (a) for the local fast path: frozen phrases in tests/fastpath_phrases.json.

No Gemini requests, no mouse or keyboard input: it only calls fastpath.plan() on a fixed,
made-up screen and Start menu, and compares the planned actions with the expectations.

    python tests/check_fastpath_phrases.py dev     # the build half
    python tests/check_fastpath_phrases.py held    # the held-back half (run once the rules are frozen)

Counts: correct local action / correct hand-over / missed (handed over although a local action
was expected: costs time, not safety) / WRONG (any local action that is not allowed).
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("GEMINI_API_KEY", "offline-test-key")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent import config, fastpath  # noqa: E402

DATA = json.loads((Path(__file__).with_name("fastpath_phrases.json")).read_text(encoding="utf-8"))


def fake_snapshot():
    els = [SimpleNamespace(id=i, ctype=c, name=n) for i, (c, n) in enumerate(DATA["screen"])]
    return SimpleNamespace(elements=els, truncated=False)


def canon(act: dict, snap) -> dict:
    """Comparable form: no internal keys, clicks by name+type, apps by launch target."""
    a = {k: v for k, v in act.items() if not k.startswith("_") and k != "amount"}
    if a.get("a") == "click" and "id" in a:
        el = snap.elements[a.pop("id")]
        a["name"], a["type"] = el.name, el.ctype
    if a.get("a") == "open":
        app = str(a["app"]).lower()
        a["app"] = config.LAUNCH.get(app, app)
    return a


def allowed(exp: dict, got: dict, snap) -> bool:
    want = dict(exp)
    want.pop("amount", None)
    if want.get("a") == "open":
        app = str(want["app"]).lower()
        want["app"] = config.LAUNCH.get(app, app)
    return all(got.get(k) == v for k, v in want.items())


def main(which: str) -> int:
    snap = fake_snapshot()
    fastpath.load_shortcuts({n: f"C:/fake/{n}.lnk" for n in DATA["start_menu"]})
    counts = {"ok_local": 0, "ok_handover": 0, "missed": 0, "WRONG": 0}
    for p in DATA["phrases"]:
        if p["set"] != which:
            continue
        acts, info = fastpath.plan(p["text"], snap)
        got = [canon(a, snap) for a in acts] if acts else None
        options = p.get("any_of") or ([p["action"]] if "action" in p else [])
        if got is None:
            verdict = "missed" if p["expect"] == "act" else "ok_handover"
        elif p["expect"] == "gemini" or len(got) != 1 or not any(allowed(o, got[0], snap) for o in options):
            verdict = "WRONG"
        else:
            verdict = "ok_local"
        counts[verdict] += 1
        shown = got if got else f"-> Gemini ({info.get('handover', '?')})"
        flag = "  " if verdict.startswith("ok") else ("!!" if verdict == "WRONG" else "..")
        print(f"{flag} {verdict:12} {p['text']!r:42} {shown}")
    total = sum(counts.values())
    print(f"\n{which}: {total} phrases  " + "  ".join(f"{k}={v}" for k, v in counts.items()))
    return 1 if counts["WRONG"] else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "dev"))
