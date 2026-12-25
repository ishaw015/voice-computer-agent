"""Gemini Flash Lite turns (instruction + what is on screen) into actions, streamed one JSON object per line."""
from __future__ import annotations

import json
import os
import threading
import time
from typing import Callable, Iterator

from google import genai
from google.genai import errors, types

from . import config
from .timing import Trace, count_request, now

SYSTEM = """You operate a Windows 11 PC for the user by choosing mouse and keyboard actions.
You receive the user's spoken instruction, the foreground window, and a numbered list of
visible UI elements with their centre points.

The instruction comes from offline speech recognition (Indian English speaker) and OFTEN CONTAINS
MISHEARD WORDS that sound like the real ones. Any word can be misheard, including short command
words, and one word may be split into two or two merged into one. For each odd word, think of
real words that sound similar. Then pick the reading that best fits how it sounds, what is on
screen (element names, window title), and common Windows apps and commands.
Base your guess only on THIS transcript's sounds: never default to a particular app.
Do not take odd words literally.
- If one reading is clearly most likely and the action is harmless, just do it.
- If two or more readings are plausible, or you are guessing, start with
  {"a":"ask","say":"Did you mean <your best reading>?"} followed by the actions for that reading.
- If your reading involves deleting, sending, submitting, posting, buying or closing without
  saving, and the transcript did not clearly say so, you MUST start with "ask".
- If you cannot make sense of it at all, output only {"a":"none","say":"Sorry, I didn't catch that."}

Reply with actions only: one JSON object per line. No other text, no code fences.
Use as few actions as possible (at most 5). Put the most important action first.

Actions:
{"a":"click","id":N}                     click element N (also "double_click", "right_click")
{"a":"type","text":"...","id":N}         type text; id is optional (clicks that element first)
{"a":"key","keys":"ctrl+s"}              press a key or shortcut. Names: enter, tab, backspace, delete, space, up, down, left, right, home, end, pageup, pagedown, f1-f12, win, ctrl, alt, shift, letters, digits
{"a":"open","app":"notepad"}             launch an app through Start search
{"a":"scroll","dir":"down","amount":3,"id":N}   id is optional
{"a":"click_xy","x":X,"y":Y}             only when a screenshot is attached; x and y on a 0-1000 scale of the screenshot (0,0 = top-left, 1000,1000 = bottom-right)
{"a":"wait","ms":500}
{"a":"ask","say":"Did you mean ...?"}    ask the user to confirm your reading before the actions that follow it
{"a":"none","say":"short reason"}        if the instruction is unclear, impossible, or not meant for you

Rules:
- Use only ids from the list. Never invent ids.
- Never press Esc: it is reserved for the user's emergency stop.
- Never press Enter (no "enter" key, no "enter":true) unless the instruction literally says "enter".
  "Type X" means type X only. Enter can run a command in a terminal or send a message.
- Add "risky":true to any action that deletes, sends, submits, posts, buys, or closes something without saving.
- If the app the user wants is not open, use "open" first.
- Fix obvious speech-recognition errors (e.g. "note pad" = Notepad)."""


def parse_actions(text: str) -> list[dict]:
    """Pull every {...} action object out of a line (handles arrays, commas, fences)."""
    dec = json.JSONDecoder()
    found, i = [], 0
    while (i := text.find("{", i)) != -1:
        try:
            obj, end = dec.raw_decode(text, i)
        except json.JSONDecodeError:
            i += 1
            continue
        if isinstance(obj, dict) and "a" in obj:
            found.append(obj)
        i = end
    return found


class StreamHandle:
    """Lets another thread stop one Gemini stream at once.

    cancel() closes the HTTP response if it is open (the reading thread then stops), or
    closes it the moment it opens. A request cancelled before it is sent is never sent."""

    def __init__(self, trace: Trace | None = None):
        self._lock = threading.Lock()
        self.cancelled = False
        self.response = None
        self.trace = trace

    def opened(self, response) -> None:
        with self._lock:
            self.response = response
            late = self.cancelled
        if self.trace:
            self.trace.mark("response_open")
        if late:
            self._close(response)

    def cancel(self) -> None:
        with self._lock:
            self.cancelled = True
            r = self.response
        if r is not None:
            self._close(r)

    @staticmethod
    def _close(response) -> None:
        # closed from a helper thread so a cancelling thread (e.g. the listener) never waits on the network
        threading.Thread(target=response.close, daemon=True, name="close-stream").start()


class Planner:
    def __init__(self, base_url: str | None = None):
        key = os.environ.get("GEMINI_API_KEY")
        if not key:
            raise SystemExit("GEMINI_API_KEY is not set. Set it, then restart the terminal.")
        self._local = threading.local()  # which StreamHandle the current thread's request belongs to
        opts = types.HttpOptions(client_args={"event_hooks": {"response": [self._on_response]}},
                                 **({"base_url": base_url} if base_url else {}))  # base_url: offline tests only
        self.client = genai.Client(api_key=key, http_options=opts)
        self.gen_config = types.GenerateContentConfig(
            system_instruction=SYSTEM,
            temperature=0,
            max_output_tokens=config.MAX_OUTPUT_TOKENS,
            thinking_config=types.ThinkingConfig(thinking_level=config.THINKING_LEVEL),
        )
        self._last_request = 0.0

    def warm(self) -> float:
        """Open the HTTPS connection with a call that uses no generation quota."""
        t = now()
        self.client.models.get(model=config.MODEL)
        return now() - t

    @staticmethod
    def build_contents(instruction: str, snap, image_png: bytes | None = None) -> list:
        text = f"Instruction: {instruction}\n\n{snap.as_text()}"
        if image_png:
            text += ("\n\nA screenshot of the foreground window is attached. "
                     "For click_xy, give x and y from 0 to 1000 across the screenshot's width and height.")
            return [types.Part.from_bytes(data=image_png, mime_type="image/png"), text]
        return [text]

    def _on_response(self, response) -> None:
        """httpx calls this in the requesting thread as soon as the response headers arrive."""
        handle = getattr(self._local, "handle", None)
        if handle is not None:
            handle.opened(response)

    def stream(self, contents: list, trace: Trace | None = None,
               cancelled: Callable[[], bool] | None = None,
               handle: StreamHandle | None = None) -> Iterator[dict]:
        """Yield each action as soon as its line is complete.
        Stops when cancelled() is True or handle.cancel() is called (which closes the stream)."""
        handle = handle or StreamHandle()
        handle.trace = handle.trace or trace

        def is_cancelled() -> bool:
            return handle.cancelled or (cancelled is not None and cancelled())

        wait = self._last_request + config.MIN_SECONDS_BETWEEN_REQUESTS - now()
        if wait > 0:
            time.sleep(wait)
        if is_cancelled():  # never sent: costs no quota
            if trace:
                trace.info["cancelled"] = "before sending"
            return
        self._last_request = now()
        n_today = count_request()
        if trace:
            trace.mark("request_sent")
            trace.info["requests_today"] = n_today
        buf, usage = "", None
        self._local.handle = handle
        try:
            for chunk in self.client.models.generate_content_stream(
                    model=config.MODEL, contents=contents, config=self.gen_config):
                if is_cancelled():
                    break
                usage = chunk.usage_metadata or usage
                piece = chunk.text or ""
                if piece and trace:
                    trace.mark("first_token")
                buf += piece
                while "\n" in buf:
                    line, buf = buf.split("\n", 1)
                    yield from parse_actions(line)
                    if is_cancelled():
                        break
            if not is_cancelled():
                yield from parse_actions(buf)
        except errors.APIError as e:
            if not is_cancelled():
                reason = "Gemini rate limit / quota reached (429)" if e.code == 429 else f"Gemini error {e.code}"
                if trace:
                    trace.info["error"] = f"{e.code}: {str(e)[:200]}"
                yield {"a": "none", "say": reason, "error": e.code}
        except Exception:
            if not is_cancelled():
                raise
            # closing the stream from another thread makes the read fail: that is the cancel working
        finally:
            self._local.handle = None
            if is_cancelled():
                handle.cancel()  # make sure the connection is closed, not left half-read
                if trace:
                    trace.info.setdefault("cancelled", "while streaming")
                    trace.mark("cancelled")
            if trace and usage is not None:
                # cached: tokens served from Gemini's implicit cache. Explicit caching is "Not
                # available" on the free tier for this model, and implicit caching needs a prompt of
                # 4,096+ tokens (ours are ~1,500), so this is expected to stay 0/None.
                trace.info["tokens"] = {"in": usage.prompt_token_count,
                                        "out": usage.candidates_token_count,
                                        "thinking": usage.thoughts_token_count,
                                        "cached": usage.cached_content_token_count}

    def plan(self, contents: list, trace: Trace | None = None) -> list[dict]:
        """Baseline: wait for the whole answer."""
        return list(self.stream(contents, trace))
