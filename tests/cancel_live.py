"""Live check of cancelling. USES GEMINI REQUESTS:
    stream    1 request: send one real request, cancel it 300 ms later; shows when Gemini's reply
              starts (response_open) and when the cancelled stream is really closed.
    pipeline  2 requests: on tests/buttons_window.py, "click save" then "click apply" 0.5 s later.
              Only Apply may be clicked. Risky confirmations are answered no.
From the project folder:  .venv\\Scripts\\python tests\\cancel_live.py stream|pipeline"""
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))  # project folder
from agent import uia
from agent.executor import Executor
from agent.listener import Utterance
from agent.pipeline import Pipeline
from agent.planner import Planner, StreamHandle
from agent.safety import Safety
from agent.timing import Trace

now = time.perf_counter
mode = sys.argv[1]
planner = Planner()
print(f"connection warmed in {planner.warm():.2f}s (no quota used)")

if mode == "stream":
    trace = Trace("cancel-live")
    trace.info.update(tag="cancel-live", transcript="open notepad (cancelled after 300 ms)")
    contents = planner.build_contents("open notepad", uia.snapshot())
    h = StreamHandle(trace)
    t = {}

    def cancel_later():
        while "request_sent" not in trace.marks:
            time.sleep(0.005)
        time.sleep(0.3)
        t["cancel"] = now()
        h.cancel()

    threading.Thread(target=cancel_later, daemon=True).start()
    got = list(planner.stream(contents, trace, handle=h))
    t["released"] = now()
    sent = trace.marks["request_sent"]
    ms = lambda k: f"{1000 * (trace.marks[k] - sent):.0f} ms" if k in trace.marks else "never"
    print(f"actions yielded: {got}")
    print(f"after sending: cancel at {1000 * (t['cancel'] - sent):.0f} ms | reply started (response_open) "
          f"{ms('response_open')} | first_token {ms('first_token')} | reading thread released at "
          f"{1000 * (t['released'] - sent):.0f} ms | info: {trace.info.get('cancelled')}")
    trace.save()
else:
    clicks = Path(tempfile.gettempdir()) / "cancel_live_clicks.txt"
    out = open(clicks, "w")
    win = subprocess.Popen([sys.executable, "-u", str(HERE / "buttons_window.py"), "40"], stdout=out)
    safety = Safety(auto_answer=False)
    try:
        time.sleep(1.5)
        pipe = Pipeline(planner, Executor(safety), safety, use_fast_path=False, tag="cancel-live")
        time.sleep(0.5)
        t0 = now()
        pipe.on_final(Utterance("click save", t0, t0, t0), input_label="text")
        first = pipe.job_req
        time.sleep(0.5)
        t1 = now()
        pipe.on_final(Utterance("click apply", t1, t1, t1), input_label="text")
        for ev in list(pipe.acting):
            ev.wait(20)
        pipe.wait_idle(20)
        first.thread.join(10)
        time.sleep(0.6)
        m = first.trace.marks
        rel = lambda k: f"{1000 * (m[k] - t1):+.0f} ms" if k in m else "never"
        print(f"first request ('click save'), relative to the second command: reply started {rel('response_open')}, "
              f"first token {rel('first_token')}, closed {rel('cancelled')}; actions it delivered: {first.collected}")
    finally:
        safety.stop.set()
        win.terminate(); win.wait(); out.close()
    print("window reported:", clicks.read_text().strip().replace("\n", "; ") or "no click")
