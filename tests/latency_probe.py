"""What drives Gemini's wait? USES GEMINI REQUESTS: 4 prompt versions x ROUNDS rounds (default 5 = 20).
Nothing is executed: answers are only read. Same model and settings as the agent unless noted.

  A  minimal: no system text, one-line instruction
  B  the agent's real text prompt (system text + benchmark pad snapshot)
  C  B plus the agent's fallback screenshot of the benchmark pad (downscaled, as sent)
  D  B with Gemini's default thinking level instead of "minimal"

Each round sends A-D in a rotating order (drift over time hits every version alike), 3 s apart.
From the project folder:  .venv\\Scripts\\python tests\\latency_probe.py [rounds]"""
import json
import statistics
import sys
import time
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "bench"))
from google.genai import types

import run_bench
from agent import config, uia
from agent.planner import SYSTEM, Planner
from agent.timing import Trace
from agent.watcher import grab

ROUNDS = int(sys.argv[1]) if len(sys.argv) > 1 else 5
INSTRUCTION = "open notepad"
planner = Planner()
print(f"connection warmed in {planner.warm():.2f}s (no quota used)")

# the same screen the benchmark shows: the pad in front
pad = run_bench.BenchPad()
pad.reset("")
pad.focus()
time.sleep(0.5)
snap = uia.snapshot()
crop = grab().crop(*snap.rect)
small = crop.downscaled(config.SCREENSHOT_MAX_SIDE)
image = small.png()

base = dict(temperature=0, max_output_tokens=config.MAX_OUTPUT_TOKENS)
minimal = types.ThinkingConfig(thinking_level=config.THINKING_LEVEL)
VERSIONS = {
    "A": (types.GenerateContentConfig(**base, thinking_config=minimal), [f"Instruction: {INSTRUCTION}"]),
    "B": (types.GenerateContentConfig(**base, system_instruction=SYSTEM, thinking_config=minimal),
          Planner.build_contents(INSTRUCTION, snap)),
    "C": (types.GenerateContentConfig(**base, system_instruction=SYSTEM, thinking_config=minimal),
          Planner.build_contents(INSTRUCTION, snap, image)),
    "D": (types.GenerateContentConfig(**base, system_instruction=SYSTEM),  # default thinking
          Planner.build_contents(INSTRUCTION, snap)),
}
out = config.RESULTS_DIR / datetime.now().strftime("probe-%Y%m%d-%H%M%S.jsonl")
print(f"image sent in C: {small.width}x{small.height}, {len(image):,} bytes | results -> {out.name}")

rows = []
order = list(VERSIONS)
for r in range(ROUNDS):
    for v in order[r % 4:] + order[:r % 4]:
        cfg, contents = VERSIONS[v]
        planner.gen_config = cfg
        tr = Trace("probe")
        acts = list(planner.stream(contents, tr))
        end = time.perf_counter()
        m = tr.marks
        ms = lambda k: round((m[k] - m["request_sent"]) * 1000) if k in m and "request_sent" in m else None
        row = {"round": r + 1, "version": v, "time": datetime.now().isoformat(timespec="seconds"),
               "reply_start_ms": ms("response_open"), "first_token_ms": ms("first_token"),
               "end_ms": round((end - m["request_sent"]) * 1000) if "request_sent" in m else None,
               "tokens": tr.info.get("tokens"), "error": tr.info.get("error"), "actions": acts}
        rows.append(row)
        with open(out, "a", encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")
        print(f"  round {r + 1} {v}: reply starts {row['reply_start_ms']} ms, first token {row['first_token_ms']} ms, "
              f"end {row['end_ms']} ms, tokens {row['tokens']}, error {row['error']}")
        time.sleep(3)

print("\nversion  n  reply start median (min-max)   first token median (min-max)   tokens in")
for v in VERSIONS:
    rs = [x for x in rows if x["version"] == v and x["first_token_ms"] is not None]
    if not rs:
        print(f"  {v}  0  (no successful requests)")
        continue
    ro = [x["reply_start_ms"] for x in rs if x["reply_start_ms"] is not None]
    ft = [x["first_token_ms"] for x in rs]
    print(f"  {v}   {len(rs)}  {statistics.median(ro):6.0f} ({min(ro)}-{max(ro)})            "
          f"{statistics.median(ft):6.0f} ({min(ft)}-{max(ft)})            {rs[0]['tokens'].get('in')}")
