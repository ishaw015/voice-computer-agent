"""Concurrent pipeline: watching, listening, inference and execution all run at once.

    main thread      microphone -> Vosk; never pauses while a command runs
    watcher thread   keeps only the LATEST screenshot + UI element list
    request threads  Gemini calls; a speculative one starts at the first pause in speech
    executor thread  runs each action as soon as it streams in; checks the target first

Rules
  * Nothing is executed until the FINAL transcript confirms it.
  * A speculative request whose text no longer matches is cancelled.
  * A new command cancels the one still running (newest instruction wins).
  * Simple commands use a local fast path (no Gemini call). Logged as path="local" so
    benchmarks can report it separately. --no-fast-path turns it off.
  * Esc stops everything; delete/send still need confirmation.

Run (from the project folder):
    .venv\\Scripts\\python -m agent.pipeline
    .venv\\Scripts\\python -m agent.pipeline --text "open notepad"
    .venv\\Scripts\\python -m agent.pipeline --wav bench\\audio\\open_notepad_1.wav --no-fast-path
"""
from __future__ import annotations

import argparse
import difflib
import queue
import re
import threading
from pathlib import Path

import uiautomation as auto

from . import config  # importing the package sets DPI awareness first
from . import fastpath, uia, watcher
from .executor import Executor
from .listener import Listener, MicSource, Utterance, WavSource, load_model
from .planner import Planner, StreamHandle
from .safety import Safety, Stopped, classify_answer
from .sequential import NO, YES
from .timing import Trace, now

# ======================================================================= local fast path
# Fixed, harmless commands. Nothing here deletes, sends or closes anything.
APPS = {
    "notepad": "notepad", "calculator": "calculator", "settings": "settings", "paint": "paint",
    "file explorer": "file explorer", "explorer": "file explorer", "edge": "microsoft edge",
    "chrome": "google chrome", "word": "word", "excel": "excel", "command prompt": "command prompt",
    "terminal": "terminal", "task manager": "task manager", "snipping tool": "snipping tool",
    "camera": "camera", "clock": "clock", "photos": "photos",
}
KEY_PHRASES = {
    "select all": "ctrl+a", "copy": "ctrl+c", "copy that": "ctrl+c", "paste": "ctrl+v",
    "undo": "ctrl+z", "redo": "ctrl+y", "save": "ctrl+s", "save the file": "ctrl+s",
    "new tab": "ctrl+t", "press enter": "enter", "go back": "alt+left", "show desktop": "win+d",
    "switch window": "alt+tab", "open start menu": "win", "start menu": "win",
    "click the start button": "win", "press the start button": "win",
}
SCROLLS = {"scroll down": "down", "scroll up": "up"}


def _norm(text: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9 ]", " ", text.lower()).split())


def _best(s: str, options: dict[str, str], threshold: float) -> str | None:
    """Best fuzzy match, or None if too weak or if a runner-up with a DIFFERENT result is close."""
    scored = sorted(((difflib.SequenceMatcher(None, s, o).ratio(), o) for o in options), reverse=True)
    if not scored or scored[0][0] < threshold:
        return None
    top_score, top = scored[0]
    for score, other in scored[1:]:
        if options[other] != options[top] and score >= top_score - config.FAST_PATH_MARGIN:
            return None  # ambiguous: let Gemini decide
    return top


def fast_path(text: str) -> list[dict] | None:
    t = _norm(text)
    if not t or re.search(config.RISKY_WORDS, t, re.I):
        return None  # risky words always go through Gemini + confirmation
    m = re.fullmatch(r"(?:type|write) (.+)", t)
    if m:
        return [{"a": "type", "text": m.group(1)}]
    phrases = {**KEY_PHRASES, **SCROLLS}
    hit = _best(t, phrases, config.FAST_PATH_PHRASE_MIN)
    if hit:
        if hit in SCROLLS:
            return [{"a": "scroll", "dir": SCROLLS[hit], "amount": 5}]
        return [{"a": "key", "keys": KEY_PHRASES[hit]}]
    m = re.fullmatch(r"(?:open|launch|start|run) (.+)", t)
    if m:
        squashed = {k.replace(" ", ""): v for k, v in APPS.items()}  # "note pad" == "notepad"
        app = _best(m.group(1).replace(" ", ""), squashed, config.FAST_PATH_APP_MIN)
        if app:
            return [{"a": "open", "app": squashed[app]}]
    return None


# ======================================================================= watcher thread
class ScreenWatcher(threading.Thread):
    """Keeps only the latest frame and UI snapshot. Fast while you speak, slow when idle."""

    def __init__(self, stop: threading.Event):
        super().__init__(daemon=True, name="watcher")
        self.stop = stop
        self.lock = threading.Lock()
        self.frame: watcher.Frame | None = None
        self.snap: uia.Snapshot | None = None
        self.active_until = 0.0
        self.wake = threading.Event()

    def poke(self):
        self.active_until = now() + config.WATCH_ACTIVE_S
        self.wake.set()

    def run(self):
        with uia.MTA():  # multi-threaded: other threads may safely use the elements we find
            while not self.stop.is_set():
                try:
                    frame, snap = watcher.grab(), uia.snapshot()
                    with self.lock:
                        self.frame, self.snap = frame, snap  # replace: only the latest is kept
                except Exception as e:
                    print(f"  (watcher: {e.__class__.__name__}: {e})")
                self.wake.clear()
                active = now() < self.active_until
                self.wake.wait(config.WATCH_FAST_S if active else config.WATCH_IDLE_S)

    def latest(self, trace: Trace | None = None) -> tuple[watcher.Frame, uia.Snapshot]:
        with self.lock:
            frame, snap = self.frame, self.snap
        if (snap is None or frame is None or snap.hwnd != uia.foreground_hwnd()
                or now() - snap.t > config.SNAPSHOT_MAX_AGE_S):
            frame, snap = watcher.grab(), uia.snapshot()  # stale or another window in front
            if trace:
                trace.info["sync_snapshot"] = True
            with self.lock:
                self.frame, self.snap = frame, snap
        if trace:
            trace.info["snapshot_age_ms"] = round((now() - snap.t) * 1000)
        return frame, snap


# ======================================================================= Gemini request
class Request:
    """One Gemini call in its own thread. Actions are queued as they stream in."""

    def __init__(self, planner: Planner, text: str, frame, snap, stop: threading.Event,
                 speculative: bool):
        self.text, self.frame, self.snap, self.speculative = text, frame, snap, speculative
        self.cancel = threading.Event()
        self.trace = Trace("request")
        self.handle = StreamHandle(self.trace)
        self.q: queue.Queue = queue.Queue()
        self.collected: list[dict] = []
        self.image, self.shot = None, None
        if uia.needs_screenshot(snap):
            crop = frame.crop(*snap.rect) if snap.rect[2] > snap.rect[0] else frame
            small = crop.downscaled(config.SCREENSHOT_MAX_SIDE)  # what Gemini sees
            self.image, self.shot = small.png(), (crop.left, crop.top, crop.width, crop.height)  # shot: real size
            self.image_px = [small.width, small.height, crop.width, crop.height]
        self._stop = stop
        self._planner = planner
        self.thread = threading.Thread(target=self._run, daemon=True, name="request")
        self.thread.start()

    def _run(self):
        try:
            contents = self._planner.build_contents(self.text, self.snap, self.image)
            for act in self._planner.stream(contents, self.trace, handle=self.handle,
                                            cancelled=lambda: self.cancel.is_set() or self._stop.is_set()):
                if self.cancel.is_set():
                    break  # never hand on an action that arrived after the cancel
                self.collected.append(act)
                self.q.put(act)
        except Exception as e:  # never leave the executor waiting
            self.q.put({"a": "none", "say": f"planner error: {e.__class__.__name__}"})
        finally:
            self.q.put(None)

    def abort(self) -> None:
        """Cancel now: close the Gemini stream and release whoever waits for actions."""
        self.cancel.set()
        self.handle.cancel()
        self.q.put(None)

    def actions(self):
        """Generator for the executor: yields each action the moment it arrives."""
        while True:
            try:
                item = self.q.get(timeout=0.1)
            except queue.Empty:
                if self._stop.is_set() or self.cancel.is_set():
                    return
                continue
            if item is None or self.cancel.is_set():
                return
            yield item


# ======================================================================= the pipeline
class Pipeline:
    def __init__(self, planner: Planner, executor: Executor, safety: Safety, use_fast_path: bool, tag: str):
        self.planner, self.executor, self.safety = planner, executor, safety
        self.use_fast_path, self.tag = use_fast_path, tag
        self.stop = safety.stop
        self.watch = ScreenWatcher(self.stop)
        self.watch.start()
        self.spec: Request | None = None
        self.job: threading.Thread | None = None
        self.job_cancel = threading.Event()
        self.job_req: Request | None = None
        self.acting: list[threading.Event] = []  # one per command; set once it can no longer act
        self.answers: queue.Queue = queue.Queue()
        self.awaiting = threading.Event()
        self.listener: Listener | None = None
        self.input_label = "mic"
        self.last_trace: Trace | None = None  # for the benchmark
        safety.voice_confirm = self._voice_answer
        if use_fast_path:
            n = fastpath.load_shortcuts()  # names only, read once from the Start-menu folders
            print(f"  fast path: {n} Start-menu shortcuts usable (uninstall/remove/reset/repair excluded)")

    # ------------------------------------------------ listener hooks (main thread)
    def on_start(self, t: float):
        self.watch.poke()  # fresh screen while you speak

    def on_pause(self, text: str, t: float):
        if (self.awaiting.is_set() or len(text.split()) < config.SPEC_MIN_WORDS
                or text in YES | NO):
            return  # one word is usually an unfinished partial: wait, don't spend quota
        if self.use_fast_path and fastpath.plan(text, self.watch.latest()[1])[0]:
            return  # will be handled locally: don't spend quota
        if self.spec is not None and _norm(self.spec.text) == _norm(text):
            return  # same words as the request already running
        self._cancel_spec("text changed")
        frame, snap = self.watch.latest()
        self.spec = Request(self.planner, text, frame, snap, self.stop, speculative=True)
        print(f'  (speculating on "{text}")')

    def on_resume(self, t: float):
        pass  # keep the speculative request: it is cancelled only if the words change

    def _cancel_spec(self, why: str):
        if self.spec is not None:
            self.spec.abort()
            print(f'  (cancelled speculative request "{self.spec.text}": {why})')
            self.spec = None

    # ------------------------------------------------ final transcript (main thread)
    def on_final(self, utt: Utterance, input_label: str | None = None):
        replaced_question = False
        if self.awaiting.is_set():  # a confirmation question is open
            kind, command = classify_answer(utt.text, (utt.speech_end - utt.speech_start) * 1000)
            if kind in ("yes", "no"):
                self.answers.put(kind == "yes")
                return
            if kind == "unclear":
                print(f'  ("{utt.text}": not a clear yes, no or new command; nothing done. Please repeat.)')
                return
            # A clear new command: the pending action is dropped (the newest instruction wins,
            # below) and the new command runs with every normal check.
            print("  (new command during the question: dropping the pending action)")
            utt = Utterance(command, utt.speech_start, utt.speech_end, utt.final_time)
            replaced_question = True
        text = utt.text.strip()
        trace = Trace("pipeline")
        trace.info.update(input=input_label or self.input_label, tag=self.tag, transcript=text,
                          fast_path_enabled=self.use_fast_path)
        if replaced_question:
            trace.info["replaced_question"] = True
        trace.mark("speech_end", utt.speech_end)
        trace.mark("transcript_ready", utt.final_time)
        self.last_trace = trace
        print(f'\n> "{text}"')
        if len(text) < config.MIN_TRANSCRIPT_CHARS or text in YES | NO:
            self._cancel_spec("not a command")
            print("  (ignored: too short or a late yes/no; no request sent)")
            trace.info["skipped"] = "too short / late yes-no"
            trace.save()
            return

        if self.job is not None and self.job.is_alive():  # newest instruction wins
            self.job_cancel.set()  # stops it between steps, inside waits and questions
            if self.job_req is not None:
                self.job_req.abort()  # and closes its Gemini stream now
            trace.info["cancelled_previous"] = True
        # The new job (below) waits for every older one to end before it acts. The listener
        # (this thread) does not wait, so speech is still heard meanwhile.
        self.acting = [e for e in self.acting if not e.is_set()]
        older = list(self.acting)
        done_acting = threading.Event()
        self.acting.append(done_acting)

        req: Request | None = None
        acts = None
        if self.use_fast_path:
            frame, snap = self.watch.latest(trace)  # names are matched against this snapshot
            acts, trace.info["fast_match"] = fastpath.plan(text, snap)
        if acts:
            self._cancel_spec("handled locally")
            trace.info["path"] = "local"
            trace.mark("plan_ready")
            source, shot = iter(acts), None
            trace.info["actions"] = acts
        else:
            if self.spec is not None and _norm(self.spec.text) == _norm(text) and not self.spec.cancel.is_set():
                req, trace.info["path"] = self.spec, "gemini-speculative"
            else:
                self._cancel_spec("final transcript differs")
                frame, snap = self.watch.latest(trace)
                req = Request(self.planner, text, frame, snap, self.stop, speculative=False)
                trace.info["path"] = "gemini-final"
            self.spec = None
            frame, snap, shot = req.frame, req.snap, req.shot  # ids and points refer to this snapshot
            source = req.actions()
        trace.info.update(elements=len(snap.elements), truncated=snap.truncated, uia_ms=snap.ms)
        trace.mark("ui_ready", snap.t)
        trace.mark("screen_ready", frame.t)

        self.job_cancel = threading.Event()
        self.job_req = req
        self.job = threading.Thread(target=self._execute, daemon=True, name="executor",
                                    args=(trace, text, source, snap, frame, shot, req, self.job_cancel,
                                          older, done_acting))
        self.job.start()

    # ------------------------------------------------ executor thread
    def _wait_for_older(self, older, trace, req, cancel) -> bool:
        """Never act while an older command still can. True = safe to act now."""
        if not older:
            return True
        deadline = now() + config.PREVIOUS_JOB_STOP_S
        for e in older:
            e.wait(max(0.0, deadline - now()))
        waited = round((now() - (deadline - config.PREVIOUS_JOB_STOP_S)) * 1000)
        trace.info["waited_for_previous_ms"] = waited
        if all(e.is_set() for e in older):
            return True
        why = (f"previous command still running after {config.PREVIOUS_JOB_STOP_S:.0f}s: "
               "not acting (press Esc to stop everything)")
        print(f"  ! {why}")
        trace.info["results"] = [{"a": None, "ok": False, "why": why}]
        cancel.set()
        if req is not None:
            req.abort()
        return False

    def _execute(self, trace, text, source, snap, frame, shot, req, cancel, older=(), done_acting=None):
        try:
            if self._wait_for_older(older, trace, req, cancel):
                with uia.MTA():
                    trace.info["results"] = self.executor.run(source, text, snap, frame, trace, shot,
                                                              cancelled=cancel.is_set)
        except Stopped:
            return
        except Exception as e:
            trace.info["error"] = f"{e.__class__.__name__}: {e}"
            print(f"  ! executor error: {e}")
        finally:
            if done_acting is not None:
                done_acting.set()  # from here on this command cannot act: a newer one may start
        if req is not None:
            # an aborted request may still be waiting for the server: don't hold up the log for it
            req.thread.join(timeout=0.5 if req.cancel.is_set() else 10)
            for k in ("request_sent", "response_open", "first_token", "cancelled"):
                if k in req.trace.marks:
                    trace.marks[k] = req.trace.marks[k]
            trace.info.update({k: v for k, v in req.trace.info.items()
                               if k in ("tokens", "error", "requests_today", "cancelled")})
            trace.info["actions"] = req.collected
            trace.info["speculative"] = req.speculative
            if req.image:
                trace.info["image_bytes"] = len(req.image)
                trace.info["image_px"] = req.image_px
        print(trace.report() + f"  [{trace.info.get('path')}]")
        trace.save()

    def wait_idle(self, timeout: float = 30.0):
        if self.job is not None:
            self.job.join(timeout)

    # ------------------------------------------------ spoken yes/no (runs inside confirm)
    def _voice_answer(self, done: threading.Event):
        while not self.answers.empty():
            self.answers.get_nowait()
        self.awaiting.set()
        old = self.listener.min_speech_ms if self.listener else None
        if self.listener:
            self.listener.min_speech_ms = config.MIN_ANSWER_MS
        try:
            while not done.is_set():
                try:
                    return self.answers.get(timeout=0.1)  # True / False, already classified in on_final
                except queue.Empty:
                    continue
            return None
        finally:
            self.awaiting.clear()
            if self.listener and old is not None:
                self.listener.min_speech_ms = old


# ======================================================================= entry point
def main(argv=None) -> None:
    p = argparse.ArgumentParser(description="Concurrent pipeline voice agent")
    p.add_argument("--text", help="run one typed instruction instead of speech (no speech timing)")
    p.add_argument("--delay", type=float, default=3.0, help="seconds to switch windows before --text runs")
    p.add_argument("--wav", nargs="+", type=Path, help="play these WAV files instead of the microphone")
    p.add_argument("--auto-confirm", choices=["yes", "no"], help="answer confirmations automatically")
    p.add_argument("--no-fast-path", action="store_true", help="always ask Gemini (for fair comparison)")
    p.add_argument("--tag", default="", help="label stored with each result")
    args = p.parse_args(argv)

    auto_answer = None if args.auto_confirm is None else args.auto_confirm == "yes"
    if args.wav and auto_answer is None:
        auto_answer = False  # never let a recording approve a delete or send
    safety = Safety(auto_answer=auto_answer)

    print("Loading speech model...")
    t = now()
    load_model()
    print(f"  Vosk ready in {now() - t:.1f}s")
    planner = Planner()
    print(f"  Gemini connection warmed in {planner.warm():.1f}s (model {config.MODEL}, no quota used)")
    pipe = Pipeline(planner, Executor(safety), safety, use_fast_path=not args.no_fast_path, tag=args.tag)
    print(f"  fast path: {'on' if pipe.use_fast_path else 'off'}")
    hooks = dict(on_start=pipe.on_start, on_pause=pipe.on_pause, on_resume=pipe.on_resume)
    try:
        if args.text:
            print(f"Switch to the target window: running in {args.delay:.0f}s. Esc stops.")
            safety.sleep(args.delay)
            t0 = now()
            pipe.on_final(Utterance(args.text, t0, t0, t0), input_label="text")
            pipe.wait_idle()
        elif args.wav:
            listener = None
            for path in args.wav:
                src = WavSource(path).start()
                if listener is None:
                    listener = pipe.listener = Listener(src)
                listener.source = src
                listener.calibrate()
                utt = listener.listen(safety.stop, **hooks)
                if utt is None:
                    print(f"{path.name}: no speech detected")
                    continue
                pipe.on_final(utt, input_label=f"wav:{path.name}")
                pipe.wait_idle()  # benchmark: one command at a time
        else:
            source = MicSource().start()
            listener = pipe.listener = Listener(source)
            print("Measuring room noise: stay quiet for a moment...")
            noise, threshold = listener.calibrate()
            print(f"Ready (noise {noise:.0f}, threshold {threshold:.0f}). Speak a command. Esc stops everything.")
            try:
                while True:  # never flushes: speech during a running command is still heard
                    utt = listener.listen(safety.stop, **hooks)
                    if utt is None:
                        break
                    pipe.on_final(utt)
            finally:
                source.close()
    except (Stopped, KeyboardInterrupt):
        print("Stopped.")


if __name__ == "__main__":
    main()
