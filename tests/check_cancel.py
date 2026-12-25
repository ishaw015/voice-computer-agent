"""Offline check of cancelling (no Gemini, no quota): a local fake Gemini server streams slowly,
and the real planner, pipeline and executor run against it.

Run from the project folder:  .venv\\Scripts\\python tests\\check_cancel.py
It opens a small test window and really clicks its buttons: don't touch the mouse while it runs.
Nothing is written to bench/results (traces and the request counter are redirected)."""
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))  # project folder
sys.path.insert(0, str(HERE))
os.environ["GEMINI_API_KEY"] = "offline-test-key"  # the real key is never used or sent here

from fake_gemini import FakeGemini
from agent import config, executor as executor_mod, planner as planner_mod, timing, uia
from agent.executor import Executor
from agent.listener import Utterance
from agent.pipeline import Pipeline
from agent.planner import Planner, StreamHandle
from agent.safety import Safety

# ---- keep the real logs and request counter untouched
SAVED: list = []
timing.Trace.save = lambda self: SAVED.append(self)
planner_mod.count_request = lambda: 0

PY, WINDOW = sys.executable, str(HERE / "buttons_window.py")
CLICKS = Path(tempfile.gettempdir()) / "cancel_clicks.txt"
results: list[bool] = []
now = time.perf_counter


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {name}\n      {detail}")


def line(obj) -> str:
    return json.dumps(obj) + "\n"


# ---- what the fake Gemini answers, chosen by the instruction in the prompt
def prompt_text(raw: str) -> str:
    texts = re.findall(r'"text":\s*"((?:[^"\\]|\\.)*)"', raw)
    return "\n".join(json.loads(f'"{t}"') for t in texts)


def element_id(prompt: str, name: str) -> int:
    m = re.search(rf'(\d+) Button "{re.escape(name)}"', prompt)
    return int(m.group(1)) if m else 999


def choose(raw: str):
    p = prompt_text(raw)
    m = re.search(r"Instruction: (.*)", p)
    instr = m.group(1).strip() if m else ""
    click = lambda n: line({"a": "click", "id": element_id(p, n)})
    scripts = {
        "hello": [("headers_after", 0), ("line", line({"a": "none", "say": "hi"}))],
        "slow two lines": [("headers_after", 0), ("line", line({"a": "none", "say": "one"})),
                           ("pause", 5), ("line", line({"a": "none", "say": "two"}))],
        "slow headers": [("headers_after", 3), ("pause", 1), ("line", line({"a": "none", "say": "late"}))],
        "alpha wait then save": [("headers_after", 0), ("line", line({"a": "wait", "ms": 3000}) + click("Save"))],
        "beta click apply": [("headers_after", 0), ("line", click("Apply"))],
        "gamma click delete file": [("headers_after", 0), ("line", click("Delete file"))],
        "delta slow stream": [("headers_after", 0), ("pause", 5), ("line", click("Save"))],
        "epsilon slow headers": [("headers_after", 4), ("pause", 1), ("line", click("Save"))],
        "zeta stuck": [("headers_after", 0), ("line", line({"a": "wait", "ms": 100, "stuck": True}) + click("Save"))],
        "eta speculative save": [("headers_after", 0), ("pause", 5), ("line", click("Save"))],
    }
    return instr, scripts.get(instr, [("headers_after", 0), ("line", line({"a": "none", "say": "?"}))])


fake = FakeGemini(choose)
planner = Planner(base_url=fake.url)
TEXT = lambda s: [f"Instruction: {s}\n\n(no elements)"]

# ======================================================== A. planner + fake server
print("--- A. closing the Gemini stream ---")
acts = list(planner.stream(TEXT("hello")))
check("A1 fake server works: one action streamed", acts == [{"a": "none", "say": "hi"}], f"actions={acts}")

h = StreamHandle()
got, t = [], {}
for a in planner.stream(TEXT("slow two lines"), handle=h):
    got.append(a)
    t["cancel"] = now()
    h.cancel()  # cancel right after the first action, while the server is still "thinking"
t["end"] = now()
e = fake.entry("slow two lines")
time.sleep(0.2)
check("A2 cancel mid-stream: stream ends at once, server sees the hang-up, 2nd action never arrives",
      got == [{"a": "none", "say": "one"}] and t["end"] - t["cancel"] < 0.3 and e["hung_up"]
      and e["hung_up"] - t["cancel"] < 0.3 and e["lines_sent"] == 1,
      f"stream ended {1000 * (t['end'] - t['cancel']):.0f} ms after cancel; server saw hang-up "
      f"{1000 * (e['hung_up'] - t['cancel']):.0f} ms after; lines sent {e['lines_sent']}")

h = StreamHandle()
got, t0 = [], now()
threading.Timer(0.5, h.cancel).start()
got = list(planner.stream(TEXT("slow headers"), handle=h))
t_end = now() - t0
e = fake.entry("slow headers")
time.sleep(0.2)
check("A3 cancel BEFORE the server answers: nothing yielded; stream closed the moment headers arrive",
      got == [] and e["hung_up"] and e["headers"] and e["hung_up"] - e["headers"] < 0.3,
      f"cancelled at 500 ms; the reading thread was released at {1000 * t_end:.0f} ms; "
      f"server: headers at {1000 * (e['headers'] - t0):.0f} ms, hang-up at "
      f"{(1000 * (e['hung_up'] - t0)) if e['hung_up'] else float('nan'):.0f} ms. "
      f"LIMIT: the request cannot be closed before the server sends headers")

n_before = len(fake.log)
h = StreamHandle()
h.cancel()
got = list(planner.stream(TEXT("hello"), handle=h))
check("A4 cancelled before sending: no request reaches the server", got == [] and len(fake.log) == n_before,
      f"requests at server before/after: {n_before}/{len(fake.log)}")

# ======================================================== B. pipeline: never two commands acting
print("\n--- B. pipeline: a new command never acts while an old one can ---")
_real_do = Executor._do


def stuck_do(self, act, el):
    if act.get("stuck"):
        time.sleep(5)  # simulates a step that ignores cancelling
        return
    return _real_do(self, act, el)


Executor._do = stuck_do


def pipeline_case(name, first, second, gap, spec=False, expect_clicks=(), extra=None, settle=0.0):
    out = open(CLICKS, "w")
    win = subprocess.Popen([PY, "-u", WINDOW, "60"], stdout=out)
    SAVED.clear()
    safety = Safety()
    try:
        time.sleep(1.2)
        pipe = Pipeline(planner, Executor(safety), safety, use_fast_path=False, tag="offline-cancel")
        time.sleep(0.3)
        t0 = now()
        if spec:
            pipe.on_pause(first, t0)
        else:
            pipe.on_final(Utterance(first, t0, t0, t0), input_label="text")
        time.sleep(gap)
        t1 = now()
        pipe.on_final(Utterance(second, t1, t1, t1), input_label="text")
        time.sleep(settle)
        for ev in list(pipe.acting):
            ev.wait(15)
        pipe.wait_idle(15)
        time.sleep(0.6)
    finally:
        safety.stop.set()
        win.terminate(); win.wait(); out.close()
    clicks = [s.replace("CLICKED ", "") for s in CLICKS.read_text().splitlines() if s.strip()]
    traces = {tr.info.get("transcript"): tr for tr in SAVED}
    ok = clicks == list(expect_clicks)
    detail = f"window clicks={clicks}"
    if extra:
        ok2, d2 = extra(traces, t1)
        ok, detail = ok and ok2, detail + "; " + d2
    check(name, ok, detail)


def res(tr):
    return tr.info.get("results") if tr else None


def b1(traces, t1):
    a, b = traces.get("alpha wait then save"), traces.get("beta click apply")
    w = b.info.get("waited_for_previous_ms") if b else None
    return (res(a) and "cancelled" in res(a)[-1].get("why", "") and w is not None and w < 300,
            f"old: {res(a)}; new waited {w} ms for the old one to stop")


pipeline_case("B1 old command in a 3 s wait: it stops, Save never clicked, new command clicks Apply",
              "alpha wait then save", "beta click apply", 1.0, expect_clicks=["Apply"], extra=b1)


def b3(traces, t1):
    e = fake.entry("delta slow stream")
    hung = e["hung_up"] - t1 if e and e["hung_up"] else None
    return (hung is not None and hung < 0.3, f"old stream hung up {1000 * hung:.0f} ms after the new command" if hung is not None else "old stream never hung up")


pipeline_case("B2 old request still streaming: stream closed at once, only Apply clicked",
              "delta slow stream", "beta click apply", 1.0, expect_clicks=["Apply"], extra=b3)


def b4(traces, t1):
    b = traces.get("beta click apply")
    e = fake.entry("epsilon slow headers")
    w = b.info.get("waited_for_previous_ms") if b else None
    hung = (e["hung_up"] - t1) if e and e["hung_up"] else None
    return (w is not None and w < 300 and hung is not None,
            f"new command waited {w} ms; old request's connection closed {1000 * hung:.0f} ms after the new "
            f"command (when the server finally sent headers)" if hung is not None else f"waited {w} ms; no hang-up seen")


pipeline_case("B3 old request still waiting for the server: new command not held up, Save never clicked",
              "epsilon slow headers", "beta click apply", 1.0, expect_clicks=["Apply"], extra=b4, settle=3.5)


def b5(traces, t1):
    b = traces.get("beta click apply")
    r = res(b)
    return (r and "previous command still running" in r[-1].get("why", ""), f"new: {r}")


pipeline_case("B4 old command stuck in a step that ignores cancel: new command REFUSED, nothing clicked",
              "zeta stuck", "beta click apply", 0.5, expect_clicks=[], extra=b5)


def b6(traces, t1):
    e = fake.entry("eta speculative save")
    hung = e["hung_up"] - t1 if e and e["hung_up"] else None
    return (hung is not None and hung < 0.3,
            f"speculative stream hung up {1000 * hung:.0f} ms after the different final transcript" if hung is not None else "never hung up")


pipeline_case("B5 speculative request, final words differ: its stream closed at once, only Apply clicked",
              "eta speculative save", "beta click apply", 0.8, spec=True, expect_clicks=["Apply"], extra=b6)


def b7(traces, t1):
    g = traces.get("gamma click delete file")
    return (g is not None and "beta click apply" not in traces,
            f"question result: {res(g)}; 'beta click apply' started nothing")


# (these test utterances have no speech length, so classify_answer calls them unclear; spoken
#  commands during a question are covered in tests/check_answers.py)
pipeline_case("B6 words with no speech length while a question is open: unclear, nothing started or clicked",
              "gamma click delete file", "beta click apply", 1.0, expect_clicks=[], extra=b7)
Executor._do = _real_do

# ======================================================== C. executor: stopping inside a step
print("\n--- C. executor: cancel inside waits, questions and Start search ---")


def run_with_cancel(actions, cancel_at, snap=None, safety=None):
    snap = snap or uia.snapshot()  # before the timer starts, so cancel_at counts from the run itself
    ex = Executor(safety or Safety())
    flag = threading.Event()
    threading.Timer(cancel_at, flag.set).start()
    t0 = now()
    r = ex.run(actions, "test", snap, None, timing.Trace("offline"), None, cancelled=flag.is_set)
    return r, now() - t0


r, dt = run_with_cancel([{"a": "wait", "ms": 3000}, {"a": "none", "say": "after"}], 0.3)
check("C1 3 s wait cancelled at 300 ms: stops at once, next step not run",
      dt < 0.45 and len(r) == 1 and "cancelled" in r[0]["why"], f"took {1000 * dt:.0f} ms; results={r}")

out = open(CLICKS, "w")
win = subprocess.Popen([PY, "-u", WINDOW, "60"], stdout=out)
try:
    time.sleep(1.2)
    snap = uia.snapshot()
    did = next(e.id for e in snap.elements if e.name == "Delete file")
    r, dt = run_with_cancel([{"a": "click", "id": did}], 0.5, snap=snap)
    time.sleep(0.4)
finally:
    win.terminate(); win.wait(); out.close()
check("C2 confirmation question open, command cancelled at 500 ms: question dropped, nothing clicked",
      0.45 < dt < 0.7 and "cancelled" in r[-1]["why"] and CLICKS.read_text().strip() == "",
      f"took {1000 * dt:.0f} ms; results={r}; window clicks='{CLICKS.read_text().strip()}'")

presses, typed = [], []
real_press, real_type, real_fg = executor_mod.pyautogui.press, Executor._type, executor_mod.foreground_process
executor_mod.pyautogui.press = lambda k: presses.append(k)          # nothing really pressed
Executor._type = lambda self, text: typed.append(text)              # nothing really typed
executor_mod.foreground_process = lambda: "startmenuexperiencehost.exe"
old_timeout, config.APP_OPEN_TIMEOUT_S = config.APP_OPEN_TIMEOUT_S, 0.3
try:
    r, dt = run_with_cancel([{"a": "open", "app": "zzz test app"}], config.START_MENU_WAIT_S + 0.2)
    check("C3 Start search cancelled after typing: Enter never pressed, Start closed again",
          presses == ["win", "win"] and typed == ["zzz test app"] and "cancelled" in r[-1]["why"],
          f"keys={presses} typed={typed} results={r}")
    presses.clear(); typed.clear()
    r, dt = run_with_cancel([{"a": "open", "app": "zzz test app"}], 99)
    check("C4 same without cancel (control): Enter is pressed", presses == ["win", "enter"],
          f"keys={presses} results={r}")
finally:
    executor_mod.pyautogui.press, Executor._type, executor_mod.foreground_process = real_press, real_type, real_fg
    config.APP_OPEN_TIMEOUT_S = old_timeout

fake.close()
print(f"\n{sum(results)}/{len(results)} passed")
sys.stdout.flush()
os._exit(0)  # leftover timers/threads from cancelled work must not keep the test alive
