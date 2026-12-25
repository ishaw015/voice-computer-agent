"""Offline check that the cached-token count Gemini reports is logged (no Gemini, no quota).
Run from the project folder:  .venv\\Scripts\\python tests\\check_cached_tokens.py"""
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
os.environ["GEMINI_API_KEY"] = "offline-test-key"

from fake_gemini import FakeGemini
from agent import planner as planner_mod
from agent.planner import Planner
from agent.timing import Trace

planner_mod.count_request = lambda: 0  # keep the real request counter untouched
SCRIPTS = {
    "with cache": [("usage", {"promptTokenCount": 5000, "cachedContentTokenCount": 4096}),
                   ("headers_after", 0), ("line", '{"a":"none","say":"ok"}\n')],
    "no cache": [("headers_after", 0), ("line", '{"a":"none","say":"ok"}\n')],
}
fake = FakeGemini(lambda raw: next(((k, v) for k, v in SCRIPTS.items() if k in raw), ("?", SCRIPTS["no cache"])))
planner = Planner(base_url=fake.url)
ok_all = True
for label, want in (("with cache", 4096), ("no cache", None)):
    tr = Trace("offline")
    list(planner.stream([f"Instruction: {label}"], tr))
    got = tr.info.get("tokens", {})
    ok = got.get("cached") == want and "cached" in got
    ok_all &= ok
    print(f"{'PASS' if ok else 'FAIL'}  {label}: logged tokens={got}")
fake.close()
print("2/2 passed" if ok_all else "FAILED")
