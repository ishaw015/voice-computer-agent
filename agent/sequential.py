"""Sequential baseline: listen -> look -> think -> act, one step at a time, with timers.

Run (from the project folder):
    .venv\\Scripts\\python -m agent.sequential --mic-test   # check mic + transcripts, no actions
    .venv\\Scripts\\python -m agent.sequential              # live: speak commands
    .venv\\Scripts\\python -m agent.sequential --text "open notepad"
    .venv\\Scripts\\python -m agent.sequential --wav bench\\audio\\open_notepad.wav --auto-confirm no
"""
from __future__ import annotations

import argparse
import threading
from pathlib import Path

from . import config  # importing the package sets DPI awareness first
from . import uia, watcher
from .executor import Executor
from .listener import Listener, MicSource, WavSource, load_model
from .planner import Planner
from .safety import Safety, Stopped
from .timing import Trace, now

YES = {"yes", "confirm", "go ahead"}
NO = {"no", "cancel", "stop"}


def make_voice_confirm(source, threshold: float):
    yn = Listener(source, grammar=sorted(YES | NO) + ["[unk]"], threshold=threshold,
                  min_speech_ms=config.MIN_ANSWER_MS)

    def ask(done: threading.Event):
        source.flush()
        while not done.is_set():
            utt = yn.listen(done)
            if utt is None:
                return None
            if utt.text in YES:
                return True
            if utt.text in NO:
                return False
        return None
    return ask


def handle(text: str, trace: Trace, planner: Planner, executor: Executor) -> None:
    """Everything after the transcript, strictly one step after another."""
    trace.info["transcript"] = text
    print(f'\n> "{text}"')
    if len(text.strip()) < config.MIN_TRANSCRIPT_CHARS:
        print("  (ignored: too short; no request sent)")
        trace.info["skipped"] = "too short"
        return
    if text.strip() in YES | NO:  # a late answer to a question that already closed
        print("  (ignored: sounds like a late yes/no answer; no request sent)")
        trace.info["skipped"] = "late yes/no"
        return

    frame = watcher.grab()
    trace.mark("screen_ready")
    snap = uia.snapshot()
    trace.mark("ui_ready")
    trace.info.update(elements=len(snap.elements), truncated=snap.truncated, uia_ms=snap.ms)

    image, offset = None, (0, 0)
    if len(snap.elements) < config.MIN_ELEMENTS_BEFORE_SCREENSHOT:
        crop = frame.crop(*snap.rect) if snap.rect[2] > snap.rect[0] else frame
        image, offset = crop.png(), (crop.left, crop.top)
        trace.info["image_bytes"] = len(image)

    contents = planner.build_contents(text, snap, image)
    actions = planner.plan(contents, trace)
    trace.mark("plan_ready")
    trace.info["actions"] = actions
    if not actions:
        print("  (Gemini returned no usable action)")
    trace.info["results"] = executor.run(actions, text, snap, frame, trace, offset)


def finish(trace: Trace) -> None:
    print(trace.report())
    trace.save()


def mic_test(safety: Safety) -> None:
    source = MicSource().start()
    try:
        listener = Listener(source)
        print("Measuring room noise: stay quiet for a moment...")
        noise, threshold = listener.calibrate()
        print(f"Room noise level {noise:.0f}, speech threshold {threshold:.0f}. Now speak. Esc to quit.")
        while True:
            utt = listener.listen(safety.stop, on_partial=lambda p, t: print(f"   ...{p}", end="\r"))
            if utt is None:
                return
            lag = (utt.final_time - utt.speech_end) * 1000
            print(f'\n  heard: "{utt.text}"  ({(utt.speech_end - utt.speech_start):.1f}s of speech, '
                  f"transcript ready {lag:.0f} ms after you stopped)")
    finally:
        source.close()


def main(argv=None) -> None:
    p = argparse.ArgumentParser(description="Sequential baseline voice agent")
    p.add_argument("--mic-test", action="store_true", help="show transcripts only; no Gemini, no actions")
    p.add_argument("--text", help="run one typed instruction instead of speech (no speech timing)")
    p.add_argument("--delay", type=float, default=3.0, help="seconds to switch windows before --text runs")
    p.add_argument("--wav", nargs="+", type=Path, help="play these WAV files instead of the microphone")
    p.add_argument("--auto-confirm", choices=["yes", "no"], help="answer confirmations automatically")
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
    if args.mic_test:
        try:
            mic_test(safety)
        except (Stopped, KeyboardInterrupt):
            pass
        return

    planner = Planner()
    print(f"  Gemini connection warmed in {planner.warm():.1f}s (model {config.MODEL}, no quota used)")
    executor = Executor(safety)
    try:
        if args.text:
            print(f"Switch to the target window: running in {args.delay:.0f}s. Esc stops.")
            safety.sleep(args.delay)
            trace = Trace("sequential")
            trace.info.update(input="text", tag=args.tag)
            trace.mark("speech_end")
            trace.mark("transcript_ready")
            handle(args.text, trace, planner, executor)
            finish(trace)
        elif args.wav:
            for path in args.wav:
                source = WavSource(path).start()
                listener = Listener(source)
                listener.calibrate()
                utt = listener.listen(safety.stop)
                trace = Trace("sequential")
                trace.info.update(input=f"wav:{path.name}", tag=args.tag)
                if utt is None:
                    print(f"{path.name}: no speech detected")
                    trace.info["skipped"] = "no speech"
                    trace.save()
                    continue
                trace.mark("speech_end", utt.speech_end)
                trace.mark("transcript_ready", utt.final_time)
                handle(utt.text, trace, planner, executor)
                finish(trace)
        else:
            source = MicSource().start()
            listener = Listener(source)
            print("Measuring room noise: stay quiet for a moment...")
            noise, threshold = listener.calibrate()
            safety.voice_confirm = make_voice_confirm(source, threshold)
            print(f"Ready (noise {noise:.0f}, threshold {threshold:.0f}). Speak a command. Esc stops everything.")
            try:
                while True:
                    source.flush()  # baseline: ignore anything said while busy
                    utt = listener.listen(safety.stop)
                    if utt is None:
                        break
                    trace = Trace("sequential")
                    trace.info.update(input="mic", tag=args.tag)
                    trace.mark("speech_end", utt.speech_end)
                    trace.mark("transcript_ready", utt.final_time)
                    handle(utt.text, trace, planner, executor)
                    finish(trace)
            finally:
                source.close()
    except (Stopped, KeyboardInterrupt):
        print("Stopped.")


if __name__ == "__main__":
    main()
