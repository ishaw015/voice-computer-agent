"""Offline checks (no Gemini, no quota; a local fake Gemini server counts requests):

Back pressure - nothing piles up when input arrives faster than it can be handled:
  BP1  the screen watcher keeps one frame, however many it grabs
  BP2  a burst of 5 commands: only the newest acts, never two at once, older streams closed
  BP3  speech recognition runs faster than real time, so microphone audio cannot back up
No Gemini calls during silence (pipeline listening loop, fast path off so any speech would call):
  SI1  10 s of quiet room noise         SI2  a 150 ms click
  SI3  a 400 ms noise burst             SI4  control: a real command recording does call

Run from the project folder:  .venv\\Scripts\\python tests\\check_backpressure_silence.py
It opens a small test window and really clicks its buttons: don't touch the mouse while it runs."""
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
os.environ["GEMINI_API_KEY"] = "offline-test-key"

from fake_gemini import FakeGemini
from agent import config, pipeline as pipeline_mod, planner as planner_mod, timing, watcher
from agent.executor import Executor
from agent.listener import Listener, Utterance, WavSource, load_model
from agent.pipeline import Pipeline, ScreenWatcher
from agent.planner import Planner
from agent.safety import Safety

SAVED: list = []
timing.Trace.save = lambda self: SAVED.append(self)
planner_mod.count_request = lambda: 0
TMP = Path(tempfile.gettempdir())
CLICKS = TMP / "bp_clicks.txt"
PY = sys.executable
results: list[bool] = []
now = time.perf_counter


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"\n      {detail}" if detail else ""))


def prompt_text(raw):
    return "\n".join(json.loads(f'"{t}"') for t in re.findall(r'"text":\s*"((?:[^"\\]|\\.)*)"', raw))


def choose(raw):
    p = prompt_text(raw)
    instr = (re.search(r"Instruction: (.*)", p) or [None, ""])[1].strip()
    m = re.search(r'(\d+) Button "(Save|Apply)"', p)
    def click(name):
        mm = re.search(rf'(\d+) Button "{name}"', p)
        return json.dumps({"a": "click", "id": int(mm.group(1)) if mm else 999}) + "\n"
    if instr.startswith("burst"):
        target = "Apply" if instr.endswith("5") else "Save"
        return instr, [("headers_after", 0), ("pause", 1.0), ("line", click(target))]
    return instr, [("headers_after", 0), ("line", '{"a":"none","say":"test"}\n')]


fake = FakeGemini(choose)
planner = Planner(base_url=fake.url)

# ======================================================== BP1 watcher keeps only the latest frame
print("--- back pressure ---")
grabs = []
real_grab = watcher.grab
pipeline_mod.watcher.grab = lambda *a: (grabs.append(1), real_grab(*a))[1]
stop = threading.Event()
w = ScreenWatcher(stop)
w.start()
w.poke()  # fast mode, as while someone speaks
time.sleep(3.0)
held = [v for v in (w.frame,) if v is not None]
frame, snap = w.latest()
age = (now() - snap.t) * 1000
stop.set()
pipeline_mod.watcher.grab = real_grab
check("BP1 watcher: many grabs, one frame kept, latest() fresh",
      len(grabs) >= 5 and len(held) == 1 and age < 1000,
      f"{len(grabs)} grabs in 3 s, frames held: {len(held)}, latest snapshot age {age:.0f} ms")

# ======================================================== BP2 burst of commands
acting_now, acting_max = [0], [0]
real_run = Executor.run


def counting_run(self, *a, **k):
    acting_now[0] += 1
    acting_max[0] = max(acting_max[0], acting_now[0])
    try:
        return real_run(self, *a, **k)
    finally:
        acting_now[0] -= 1


Executor.run = counting_run
out = open(CLICKS, "w")
win = subprocess.Popen([PY, "-u", str(HERE / "buttons_window.py"), "60"], stdout=out)
safety = Safety(auto_answer=False)
n0 = len(fake.log)
try:
    time.sleep(1.2)
    pipe = Pipeline(planner, Executor(safety), safety, use_fast_path=False, tag="offline-bp")
    time.sleep(0.3)
    for i in range(1, 6):
        t = now()
        pipe.on_final(Utterance(f"burst command {i}", t - 0.6, t, t), input_label="text")
        time.sleep(0.15)
    for ev in list(pipe.acting):
        ev.wait(15)
    pipe.wait_idle(15)
    time.sleep(1.5)
finally:
    safety.stop.set()
    win.terminate(); win.wait(); out.close()
Executor.run = real_run
clicks = [s.replace("CLICKED ", "") for s in CLICKS.read_text().splitlines() if s.strip()]
burst = fake.log[n0:]
closed = [e["label"] for e in burst if e["hung_up"]]
check("BP2 5 commands 150 ms apart: only the newest acts, never two at once, older streams closed",
      clicks == ["Apply"] and acting_max[0] == 1 and len(closed) == 4,
      f"window clicks={clicks}; most commands acting at once={acting_max[0]}; Gemini requests sent={len(burst)} "
      f"(one per command: each costs quota); streams closed early={closed}")

# ======================================================== BP3 recognition speed
load_model()
audio_s = wall_s = 0.0
for wav in sorted((ROOT / "bench" / "audio").glob("*.wav")):
    with wave.open(str(wav)) as f:
        audio_s += f.getnframes() / f.getframerate() + 2.0  # + the 2 s tail of silence WavSource adds
    src = WavSource(wav, realtime=False).start()
    lst = Listener(src)
    t = now()
    lst.calibrate()
    while lst.listen(threading.Event()) is not None:
        pass
    wall_s += now() - t
check("BP3 recognition runs faster than real time (so mic audio cannot back up)", audio_s / wall_s > 1.5,
      f"{audio_s:.1f} s of audio (16 recordings) processed in {wall_s:.1f} s = {audio_s / wall_s:.1f}x real time")

# ======================================================== silence: no Gemini calls
print("\n--- no Gemini calls during silence ---")


def make_wav(name, parts):
    """parts: list of (seconds, sigma) of gaussian noise."""
    path = TMP / name
    random.seed(11)
    samples = []
    for secs, sigma in parts:
        samples += [max(-32000, min(32000, int(random.gauss(0, sigma)))) for _ in range(int(16000 * secs))]
    with wave.open(str(path), "wb") as f:
        f.setnchannels(1); f.setsampwidth(2); f.setframerate(16000)
        f.writeframes(struct.pack(f"<{len(samples)}h", *samples))
    return path


def listen_through_pipeline(path):
    safety = Safety(auto_answer=False)
    pipe = Pipeline(planner, Executor(safety), safety, use_fast_path=False, tag="offline-silence")
    pauses = []
    n0 = len(fake.log)
    src = WavSource(path, realtime=True).start()  # real time, like a microphone
    lst = pipe.listener = Listener(src)
    lst.calibrate()
    finals = 0
    while True:
        utt = lst.listen(safety.stop, on_start=pipe.on_start, on_resume=pipe.on_resume,
                         on_pause=lambda text, t: (pauses.append(text), pipe.on_pause(text, t)))
        if utt is None:
            break
        finals += 1
        pipe.on_final(utt, input_label=f"wav:{path.name}")
        pipe.wait_idle(15)
    time.sleep(0.5)
    safety.stop.set()
    return len(fake.log) - n0, finals, pauses


cases = [
    ("SI1 10 s of quiet room noise", make_wav("si_quiet.wav", [(10, 30)]), 0),
    ("SI2 a 150 ms click (shorter than speech)", make_wav("si_click.wav", [(1.5, 30), (0.15, 8000), (1.5, 30)]), 0),
    ("SI3 a 400 ms noise burst", make_wav("si_burst.wav", [(1.5, 30), (0.4, 6000), (1.5, 30)]), 0),
]
for name, path, want in cases:
    calls, finals, pauses = listen_through_pipeline(path)
    check(f"{name}: no Gemini call", calls == want,
          f"Gemini requests={calls}; utterances={finals}; speculative pauses={pauses}")
calls, finals, pauses = listen_through_pipeline(ROOT / "bench" / "audio" / "open_settings_1.wav")
check("SI4 control: a real command recording does reach Gemini", calls >= 1,
      f"Gemini requests={calls} (final + any speculative); utterances={finals}; speculative pauses={pauses}")

fake.close()
print(f"\n{sum(results)}/{len(results)} passed")
sys.stdout.flush()
os._exit(0)
