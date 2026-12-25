"""Offline check of what speech during a confirmation question does (no Gemini, no quota).
Only a clear yes approves; noise or unclear speech starts nothing; a clear new command drops
the pending action and runs with the normal checks.

Run from the project folder:  .venv\\Scripts\\python tests\\check_answers.py
Uses bench/audio recordings and a local fake Gemini server. It opens a small test window and
really clicks its buttons: don't touch the mouse while it runs. Nothing is written to bench/results."""
import json
import os
import random
import re
import struct
import subprocess
import sys
import tempfile
import threading
import time
import wave
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(HERE))
os.environ["GEMINI_API_KEY"] = "offline-test-key"  # the real key is never used or sent here

from fake_gemini import FakeGemini
from agent import config, planner as planner_mod, sequential, timing
from agent.executor import Executor
from agent.listener import Listener, Utterance, WavSource, load_model
from agent.pipeline import Pipeline
from agent.planner import Planner
from agent.safety import Safety, classify_answer

SAVED: list = []
timing.Trace.save = lambda self: SAVED.append(self)
planner_mod.count_request = lambda: 0
TMP = Path(tempfile.gettempdir())
CLICKS = TMP / "answers_clicks.txt"
results: list[bool] = []
now = time.perf_counter


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"\n      {detail}" if detail else ""))


# ======================================================== 1. the classifier
print("--- 1. classify_answer ---")
cases = [
    ("yes", 300, "yes"), ("yeah", 300, "yes"), ("yes please", 400, "yes"), ("go ahead", 400, "yes"),
    ("yes go ahead", 500, "yes"), ("confirm", 400, "yes"),
    ("no", 200, "no"), ("nope", 200, "no"), ("cancel", 300, "no"), ("no no", 300, "no"), ("stop", 300, "no"),
    ("open calculator", 600, "command"), ("click the apply button", 900, "command"),
    ("no open calculator", 800, "command"),
    ("", 0, "unclear"), ("the", 120, "unclear"), ("go", 150, "unclear"), ("ahead", 150, "unclear"),
    ("um", 100, "unclear"), ("please", 200, "unclear"), ("yesterday", 400, "unclear"),
    ("yes open notepad", 800, "unclear"), ("open calculator yes", 800, "unclear"),
    ("huh what", 150, "unclear"), ("open calculator", 150, "unclear"),
]
bad = [(t, ms, exp, classify_answer(t, ms)[0]) for t, ms, exp in cases if classify_answer(t, ms)[0] != exp]
check(f"{len(cases)} phrases classified as expected", not bad, f"wrong: {bad}" if bad else "")
check('"no, open calculator" keeps only the command', classify_answer("no open calculator", 800) == ("command", "open calculator"))

# ======================================================== 2. real audio, full recognizer
print("\n--- 2. real audio through the full recognizer (as used during a question) ---")
load_model()
noise_wav = TMP / "answers_noise_burst.wav"
random.seed(7)
with wave.open(str(noise_wav), "wb") as w:
    w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
    quiet = [int(random.gauss(0, 30)) for _ in range(int(16000 * 1.5))]
    burst = [max(-32000, min(32000, int(random.gauss(0, 6000)))) for _ in range(int(16000 * 0.4))]
    w.writeframes(struct.pack(f"<{len(quiet) * 2 + len(burst)}h", *(quiet + burst + quiet)))

audio =[("bench/audio/open_calculator_2.wav", "command"), ("bench/audio/open_notepad_1.wav", "command"),
         ("bench/audio/minimize_1.wav", "command"), (str(noise_wav), "nothing or unclear")]
for extra in sys.argv[1:]:  # optional: synthetic yes/no recordings, e.g. yn_yes.wav yn_no.wav
    audio.append((extra, "yes" if "yes" in Path(extra).name else "no"))


def hear(path):
    src = WavSource(ROOT / path if not Path(path).is_absolute() else Path(path), realtime=False).start()
    lst = Listener(src, min_speech_ms=config.MIN_ANSWER_MS)
    lst.calibrate()
    utt = lst.listen(threading.Event(), timeout=10)
    if utt is None:
        return None, "nothing", 0
    ms = (utt.speech_end - utt.speech_start) * 1000
    return utt.text, classify_answer(utt.text, ms)[0], ms


for path, expect in audio:
    text, kind, ms = hear(path)
    ok = kind in ("nothing", "unclear") if expect == "nothing or unclear" else kind == expect
    check(f"{Path(path).name}: expected {expect}", ok, f'heard "{text}" ({ms:.0f} ms) -> {kind}')

# ======================================================== 3. pipeline: speech while a question is open
print("\n--- 3. pipeline: speech while a confirmation question is open ---")


def prompt_text(raw):
    return "\n".join(json.loads(f'"{t}"') for t in re.findall(r'"text":\s*"((?:[^"\\]|\\.)*)"', raw))


def choose(raw):
    p = prompt_text(raw)
    instr = (re.search(r"Instruction: (.*)", p) or [None, ""])[1].strip()
    def click(name):
        m = re.search(rf'(\d+) Button "{re.escape(name)}"', p)
        return json.dumps({"a": "click", "id": int(m.group(1)) if m else 999}) + "\n"
    target = {"click delete file": "Delete file", "beta click apply": "Apply"}.get(instr)
    return instr, [("headers_after", 0), ("line", click(target) if target else '{"a":"none","say":"?"}\n')]


fake = FakeGemini(choose)
planner = Planner(base_url=fake.url)
PY, WINDOW = sys.executable, str(HERE / "buttons_window.py")


def utter(text, ms=600):
    t = now()
    return Utterance(text, t - ms / 1000, t, t)


def question_case(name, replies, expect_clicks, expect_requests, extra=None):
    """Start 'click delete file' (asks for confirmation), then say each reply in turn."""
    out = open(CLICKS, "w")
    win = subprocess.Popen([PY, "-u", WINDOW, "60"], stdout=out)
    SAVED.clear()
    safety = Safety()
    n0 = len(fake.log)
    asked_for = None
    try:
        time.sleep(1.2)
        pipe = Pipeline(planner, Executor(safety), safety, use_fast_path=False, tag="offline-answers")
        time.sleep(0.3)
        pipe.on_final(utter("click delete file"), input_label="text")
        t_end = now() + 5
        while not pipe.awaiting.is_set() and now() < t_end:
            time.sleep(0.02)
        asked_for = pipe.awaiting.is_set()
        for text, ms in replies:
            time.sleep(0.3)
            pipe.on_final(utter(text, ms), input_label="text")
        time.sleep(0.3)
        if pipe.awaiting.is_set():  # still waiting after the replies: end the question with a clear "no"
            pipe.on_final(utter("no", 200), input_label="text")
        for ev in list(pipe.acting):
            ev.wait(15)
        pipe.wait_idle(15)
        time.sleep(0.6)
    finally:
        safety.stop.set()
        win.terminate(); win.wait(); out.close()
    clicks = [s.replace("CLICKED ", "") for s in CLICKS.read_text().splitlines() if s.strip()]
    requests = [e["label"] for e in fake.log[n0:]]
    ok = asked_for and clicks == expect_clicks and requests == expect_requests
    detail = f"question asked={asked_for}; window clicks={clicks}; Gemini requests={requests}"
    if extra:
        ok2, d2 = extra({tr.info.get("transcript"): tr for tr in SAVED})
        ok, detail = ok and ok2, detail + "; " + d2
    check(name, ok, detail)


question_case("P1 clear yes approves: Delete file clicked", [("yes", 300)], ["Delete file"], ["click delete file"])
question_case("P2 clear no: nothing clicked", [("no", 200)], [], ["click delete file"])
question_case("P3 noise word 'the': nothing approved or started (then a clear no ends it)",
              [("the", 120)], [], ["click delete file"])
question_case("P4 'yes open notepad' (mixed): not a yes, not a command; nothing done",
              [("yes open notepad", 800)], [], ["click delete file"])
question_case("P5 'go' alone: not a yes", [("go", 150)], [], ["click delete file"])
question_case("P6 short 2-word sound (150 ms): not a command, nothing started",
              [("huh what", 150)], [], ["click delete file"])


def replaced(traces):
    d, b = traces.get("click delete file"), traces.get("beta click apply")
    why = (d.info.get("results") or [{}])[-1].get("why", "") if d else ""
    return ("cancelled" in why and b is not None and b.info.get("replaced_question") is True,
            f"pending action: '{why}'; new command marked replaced_question={b.info.get('replaced_question') if b else None}")


question_case("P7 clear new command: pending Delete dropped, new command runs and clicks Apply",
              [("beta click apply", 900)], ["Apply"], ["click delete file", "beta click apply"], extra=replaced)
question_case("P8 'no, <command>': pending dropped, the command runs",
              [("no beta click apply", 1000)], ["Apply"], ["click delete file", "beta click apply"], extra=replaced)

# ======================================================== 4. sequential: the spoken-answer step
print("\n--- 4. sequential: spoken answer from real audio (full recognizer + classify_answer) ---")


def seq_ask(path):
    src = WavSource(ROOT / path if not Path(path).is_absolute() else Path(path), realtime=False).start()
    cal = Listener(src)
    _, threshold = cal.calibrate()
    sequential.pending.clear()
    ask = sequential.make_voice_confirm(src, threshold)
    done = threading.Event()
    threading.Timer(15, done.set).start()
    return ask(done), sequential.pending.pop("utt", None)


r, p = seq_ask("bench/audio/open_calculator_2.wav")
check("S1 a command recording during the question: answer is no, and the command is queued to run next",
      r is False and p is not None, f"answer={r}; queued={p.text if p else None!r}")
r, p = seq_ask(str(noise_wav))
check("S2 noise burst: no approval, nothing queued", r is not True and p is None, f"answer={r}; queued={p}")
for extra in sys.argv[1:]:
    r, p = seq_ask(extra)
    want = "yes" in Path(extra).name
    check(f"S3 {Path(extra).name}: answer {'yes' if want else 'no'}", r is want and p is None, f"answer={r}; queued={p}")

fake.close()
print(f"\n{sum(results)}/{len(results)} passed")
sys.stdout.flush()
os._exit(0)
