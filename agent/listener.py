"""Microphone (or a WAV file) -> Vosk speech-to-text, with our own end-of-speech detection.

"End of speech" = the time the last 50 ms audio chunk louder than the speech
threshold was captured (arrival time minus the driver's reported input latency). An utterance is finished after END_SILENCE_MS of quiet.
That silence wait is part of the measured latency: no system can know you have
stopped talking before it hears the silence.
"""
from __future__ import annotations

import array
import json
import math
import queue
import random
import threading
import time
import wave
from collections import deque
from dataclasses import dataclass
from typing import Callable

import sounddevice as sd
from vosk import KaldiRecognizer, Model, SetLogLevel

from . import config
from .timing import now

SetLogLevel(-1)
BLOCK = config.SAMPLE_RATE * config.CHUNK_MS // 1000  # samples per chunk

_model: Model | None = None
_model_lock = threading.Lock()


def load_model() -> Model:
    global _model
    with _model_lock:
        if _model is None:
            _model = Model(str(config.VOSK_MODEL_PATH))
    return _model


def rms(chunk: bytes) -> float:
    samples = array.array("h", chunk)
    if not samples:
        return 0.0
    return math.sqrt(sum(s * s for s in samples) / len(samples))


# ---------------------------------------------------------------- audio sources

class MicSource:
    """Live microphone. Each chunk is stamped with the time it arrived."""

    def __init__(self):
        self._q: queue.Queue = queue.Queue()
        self._stream = sd.RawInputStream(samplerate=config.SAMPLE_RATE, blocksize=BLOCK,
                                         channels=1, dtype="int16", latency="low",
                                         callback=self._callback)
        # Audio reaches us this long after it was spoken (driver-reported; 50 ms here).
        # We subtract it so "end of speech" is when you stopped, not when we heard it.
        self.latency = float(self._stream.latency)
        self._skip = config.MIC_WARMUP_MS // config.CHUNK_MS
        self.finished = False

    def _callback(self, data, frames, time_info, status):
        if self._skip > 0:  # near-silent start-up audio from the mic driver
            self._skip -= 1
            return
        self._q.put((bytes(data), now() - self.latency))

    def start(self):
        self._stream.start()
        return self

    def close(self):
        self._stream.stop()
        self._stream.close()

    def flush(self):
        """Throw away audio that arrived while we were busy."""
        while True:
            try:
                self._q.get_nowait()
            except queue.Empty:
                return

    def read(self, timeout: float = 0.2):
        try:
            return self._q.get(timeout=timeout)
        except queue.Empty:
            return None


class WavSource:
    """Plays a 16 kHz mono WAV at real-time pace as if it were the microphone, then silence.

    Used by the benchmark so both versions hear exactly the same audio.
    """

    def __init__(self, path, tail_silence_s: float = 2.0, realtime: bool = True):
        with wave.open(str(path), "rb") as w:
            if (w.getframerate(), w.getnchannels(), w.getsampwidth()) != (config.SAMPLE_RATE, 1, 2):
                raise ValueError(f"{path}: needs 16 kHz, mono, 16-bit WAV")
            data = w.readframes(w.getnframes())
        step = BLOCK * 2
        self._chunks = [data[i:i + step] for i in range(0, len(data), step)]
        self._chunks += [bytes(step)] * int(tail_silence_s * 1000 / config.CHUNK_MS)
        self._i = 0
        self._t0 = 0.0
        self.realtime = realtime
        self.latency = 0.0  # a recording has no driver delay (live mic: ~50 ms more)

    @property
    def finished(self) -> bool:
        return self._i >= len(self._chunks)

    def start(self):
        return self

    def close(self):
        pass

    def flush(self):
        pass

    def read(self, timeout: float = 0.2):
        if self.finished:
            return None
        if not self._t0:  # the playback clock starts at the first read, not at creation
            self._t0 = now()
        if self.realtime:
            delay = self._t0 + (self._i + 1) * config.CHUNK_MS / 1000 - now()
            if delay > 0:
                time.sleep(delay)
        chunk = self._chunks[self._i]
        self._i += 1
        # Stamp with the moment a live microphone would have delivered this chunk,
        # so a slow step later cannot shift "end of speech" and flatter the results.
        return chunk, self._t0 + self._i * config.CHUNK_MS / 1000


# ---------------------------------------------------------------- recognition

@dataclass
class Utterance:
    text: str
    speech_start: float
    speech_end: float   # arrival time of the last chunk that contained speech
    final_time: float   # when the final transcript was ready


class Listener:
    def __init__(self, source, grammar: list[str] | None = None, threshold: float | None = None,
                 min_speech_ms: int | None = None):
        self.source = source
        self.model = load_model()
        self.grammar = json.dumps(grammar) if grammar else None
        # A yes/no word list already rejects noise, so short answers ("no" ~250 ms) may pass.
        self.min_speech_ms = min_speech_ms if min_speech_ms is not None else config.MIN_SPEECH_MS
        self.threshold = threshold or config.MIN_ENERGY
        self.noise = 0.0
        # Creating a recognizer costs ~400 ms and a fresh one decodes slower than real
        # time at first, so we make ONE, warm it up, and reuse it for every utterance.
        self._rec = self._recognizer()
        self._warm_up()

    def _recognizer(self) -> KaldiRecognizer:
        if self.grammar:
            return KaldiRecognizer(self.model, config.SAMPLE_RATE, self.grammar)
        return KaldiRecognizer(self.model, config.SAMPLE_RATE)

    def _warm_up(self, seconds: float = 1.0) -> None:
        rnd = random.Random(0)  # fixed seed: identical warm-up for every run
        samples = array.array("h", (rnd.randint(-3000, 3000) for _ in range(int(config.SAMPLE_RATE * seconds))))
        data = samples.tobytes()
        for i in range(0, len(data), BLOCK * 2):
            self._rec.AcceptWaveform(data[i:i + BLOCK * 2])
        self._rec.FinalResult()  # also resets it

    def calibrate(self) -> tuple[float, float]:
        """Measure room noise (stay quiet!) and set the speech threshold from it."""
        levels = []
        wanted = config.NOISE_CALIBRATION_MS // config.CHUNK_MS  # count chunks, not wall time
        while len(levels) < wanted:
            item = self.source.read()
            if item is None:
                if self.source.finished:
                    break
                continue
            levels.append(rms(item[0]))
        if levels:
            self.noise = sorted(levels)[min(len(levels) - 1, int(len(levels) * config.NOISE_PERCENTILE))]
            self.threshold = max(config.MIN_ENERGY, self.noise * config.NOISE_MULTIPLIER)
        return self.noise, self.threshold

    @staticmethod
    def _feed(rec: KaldiRecognizer, chunk: bytes, parts: list[str]) -> None:
        if rec.AcceptWaveform(chunk):  # Vosk closed a segment by itself; keep its text
            seg = json.loads(rec.Result()).get("text", "")
            if seg:
                parts.append(seg)

    def listen(self, stop: threading.Event,
               on_partial: Callable[[str, float], None] | None = None,
               timeout: float | None = None,
               on_start: Callable[[float], None] | None = None,
               on_pause: Callable[[str, float], None] | None = None,
               on_resume: Callable[[float], None] | None = None) -> Utterance | None:
        """Block until one utterance ends and return it.

        Optional hooks (used by the concurrent pipeline):
          on_start(t)        speech began
          on_pause(text, t)  SPEC_SILENCE_MS of quiet mid-utterance, with the partial transcript
          on_resume(t)       speech continued after an on_pause
        Returns None when `stop` is set, when `timeout` passes with no speech,
        or when a WAV source runs out.
        """
        paused = False
        pre_roll: deque[bytes] = deque(maxlen=max(1, config.PRE_ROLL_MS // config.CHUNK_MS))
        rec = self._rec
        in_speech = False
        parts: list[str] = []
        last_partial = ""
        start = last_voiced = t = 0.0
        deadline = None if timeout is None else now() + timeout

        while not stop.is_set():
            if not in_speech and deadline is not None and now() > deadline:
                return None
            item = self.source.read()
            if item is None:
                if not self.source.finished:
                    continue
                if not in_speech:
                    return None
                # file ended mid-speech: treat as silence
                chunk, t = bytes(BLOCK * 2), t + config.CHUNK_MS / 1000
            else:
                chunk, t = item
            voiced = rms(chunk) > self.threshold

            if not in_speech:
                pre_roll.append(chunk)
                if not voiced:
                    continue
                rec.Reset()
                in_speech, parts, last_partial, start, paused = True, [], "", t, False
                if on_start is not None:
                    on_start(t)
                for c in pre_roll:
                    self._feed(rec, c, parts)
            else:
                self._feed(rec, chunk, parts)

            if voiced:
                last_voiced = t
                if paused:
                    paused = False
                    if on_resume is not None:
                        on_resume(t)
            elif (not paused and on_pause is not None
                  and (t - last_voiced) * 1000 >= config.SPEC_SILENCE_MS):
                paused = True
                partial = json.loads(rec.PartialResult()).get("partial", "")
                on_pause(" ".join(parts + [partial]).strip(), t)
            if on_partial is not None:
                partial = json.loads(rec.PartialResult()).get("partial", "")
                text = " ".join(parts + [partial]).strip()
                if text and text != last_partial:
                    last_partial = text
                    on_partial(text, t)

            if (t - last_voiced) * 1000 >= config.END_SILENCE_MS or t - start > config.MAX_UTTERANCE_S:
                final = json.loads(rec.FinalResult()).get("text", "")
                text = " ".join(parts + [final]).strip()
                # both stamps mark chunk ends, so add one chunk to count the first chunk too
                speech_ms = (last_voiced - start) * 1000 + config.CHUNK_MS
                in_speech = False  # FinalResult() already reset the recognizer
                pre_roll.clear()
                if text and text != "[unk]" and speech_ms >= self.min_speech_ms:
                    return Utterance(text, start, last_voiced, now())
        return None
