# Architecture

**Goal:** go from the end of a spoken command to the first correct action in under 1 s.

**Constraints:**
- Windows 11 on a Ryzen 5 5500U, 16 GB RAM, no GPU.
- Gemini's free tier.

**Two versions, sharing every component except the control flow:**
- **sequential:** the baseline;
- **pipeline:** the concurrent version.

Numbers below come from runs in `bench/results/`; the run is named each time. The item numbers (#) point to [CHALLENGES_LOG.md](CHALLENGES_LOG.md).

## Components (`agent/`)

| Module | Job |
|---|---|
| `listener.py` | Microphone (or WAV) → Vosk `small-en-us-0.15`. Energy-based end of speech: 250 ms of silence (`END_SILENCE_MS`). Reports a **pause** at 150 ms (used for speculation) and the **final** transcript. One warmed recognizer is reused (#8). The first 1 s of mic audio is discarded (#10). The driver's 50 ms input delay is subtracted from timestamps (#11). |
| `watcher.py` | `mss` screen grab. Keeps **only the latest frame**. Screenshots are downscaled to 768 px on the long side before upload (#31). |
| `uia.py` | UI Automation snapshot of the foreground window plus the taskbar: up to 80 interactive elements, 0.6 s walk budget. Also: `verify()`, which checks the target is unchanged, visible and not covered (#5, #27), and `refind()` for moved targets (#27). |
| `planner.py` | Gemini 3.5 Flash-Lite: streaming, minimal thinking, actions as JSON lines, so the first action can run before the reply is complete. The HTTPS connection is warmed at start without using quota (#4). `StreamHandle.cancel()` closes a stream from any thread (#28). |
| `executor.py` | Turns actions into pyautogui input, after the safety checks below. |
| `safety.py` | Esc hotkey (stop everything), confirmations by voice or Y/N, and `classify_answer` (yes / no / new command / unclear, #29). |
| `fastpath.py` | Local planner for simple commands; pipeline only (see below). |
| `sequential.py` / `pipeline.py` | The two control flows. |
| `timing.py` | One trace per command with millisecond timestamps (`speech_end`, `transcript_ready`, `request_sent`, `first_token`, `first_action`, …), saved as JSON lines. Counts requests per day. |

## Sequential baseline

```
listen ──► final transcript ──► grab screen + read UI ──► ask Gemini ──► act (step by step)
```

Every stage waits for the one before it. Reading the UI costs 186–340 ms (#6, #23), and that time adds directly to the delay.

## Concurrent pipeline

```
main thread       mic → Vosk ──pause (150 ms)──► speculative request ─┐
                     │                                                 │ (reused if the final
                     └──final transcript──► fast path? ──yes──► act   │  words are the same)
                                               │no                     │
                                               └──► Gemini request ◄───┘
watcher thread    keeps the latest frame + UI snapshot (polled faster while you speak)
executor thread   runs actions as they stream in; one command acts at a time
```

- **Screen and UI read before you finish speaking.** The watcher refreshes when speech starts, so at the final transcript a snapshot is already there (`latest()` takes 0 ms, #17).
- **Speculation.** At a 150 ms pause, a request goes out on the partial transcript if it has two or more words. It is reused only if the final transcript is identical; otherwise it is cancelled.
  - **Gain:** 270–370 ms on a hit (#17).
  - **Cost:** the small Vosk model's partials are often wrong ("opens i" for "open settings"), so many speculative requests are wasted. In the request estimates, 8 of 24 pipeline requests were wasted (#22).
- **Newest instruction wins.** A new command cancels the old one: its Gemini stream is closed at once, and the old command stops inside waits, questions and Start search (#28).
  - The new command acts only once the old one can no longer act. If the old one does not stop within 3 s, the new one is refused.
  - The listener keeps listening meanwhile.
- **Threads use COM multi-threaded mode** (#23). An earlier single-threaded setup froze permanently when one thread checked an element found by another.

## Safety layers (shared by both versions)

1. **Esc** stops everything; a forced exit follows if a step does not stop in time.
2. **Target check before every click.** The element must have the same name, type and position. It must be visible (hidden native controls are refused, #27) and not covered: the hit test at its centre must return it, or a container in its own window (Chromium, #5).
   - A moved target is searched for again in the same window. Only exactly one element with that name and type is accepted.
   - A moved risky target asks again (#27).
3. **Risky actions ask first:**
   - delete, send, Backspace/Ctrl+X;
   - typing into or opening a terminal;
   - Enter in chat or email windows (#18, #21).
   Only a clear spoken "yes" (or Y) approves; anything unclear approves nothing (#29).
4. **Enter** is pressed only if the instruction contains the word "enter" (#18).
5. **Screenshot clicks.** Elements with no accessible name are clicked from 0–1000 coordinates in a screenshot.
   - Every one asks first.
   - Refused if the point is outside the screenshot, the window in front changed, the window moved or resized, or the pixels changed (#26).
6. **Opening apps.** Known apps start directly (`os.startfile`). Start search types only if Start really has focus, and never presses Enter for a cancelled command (#18, #28).

**Known gap:** a wrong but harmless-looking action is not caught. In run `bench-20261225-143224`, Gemini's reply `type "open can kinda dull"` was typed into the benchmark pad (#38).

## Local fast path (pipeline only)

Gemini's first token takes 0.7–8 s on this tier, and prompt size, image and thinking setting do not explain the spread (#16, #35). So the only way under 1 s is to skip Gemini for commands that can be planned exactly. `fastpath.plan(text, snapshot)` returns actions only when every check passes; otherwise the command goes to Gemini.

**Handled locally:**
- open/launch/start/run X, where X is a known app or a Start-menu shortcut name;
- click/press/tap/select X [button | tab | link | menu | checkbox | box | item], where X is the name of **exactly one** element in the current snapshot;
- scroll and page up/down;
- key combinations ("press control s");
- type X;
- a few fixed phrases (copy, undo, …).

**Handed to Gemini:**
- "and"/"then", pronouns, positions, ordinals, leftover words;
- risky, destructive and closing words or keys;
- duplicate or unnamed targets;
- a snapshot that was cut short;
- weak matches: a near-miss name needs a similarity ≥ 0.85, and must beat any different runner-up by 0.10.

**Start-menu shortcuts** named uninstall, remove, reset or repair are never opened locally. The executor accepts a shortcut path only from that safe list.

Every local action goes through the same executor and safety checks as a Gemini action.

**Tests** (#34, #37):

| Test | Result |
|---|---|
| Frozen phrases, build half | 75 phrases, 0 wrong |
| Frozen phrases, held-back half | 75 phrases, 0 wrong |
| Real windows | 8/8 |
| 20 voice phrases, spoken by the developer | 8 local, 7 handed over, 5 missed, 0 wrong |

- The rules and test phrases share one author, so the held back half is not fully independent.
- The voice phrases were prepared with knowledge of the rules, so this is not a blind test. They were spoken by the developer.

**Limits:**
- In Settings and File Explorer, the UI read hits its 0.6 s budget (52 and 31–32 elements). The fast path then cannot prove a name is unique, so clicks there go to Gemini.
- Polite forms such as "can you launch …" are not parsed.
- Misheard names ("open not bad") go to Gemini instead of being guessed. The old version 1 rules did guess those. They also pressed the Windows key for "click the save button", which is why v1 was dropped (#34).

## Quota

- **Requests per day** are counted in `bench/results/usage.json`.
- **Commands that never reach Gemini:** silence and noise send nothing (#32); late "yes"/"no" and very short transcripts are ignored.
- **Cancelling** saves quota only before a request is sent (#28).
- **Prompt caching** is not available on this model and tier (#30).
- **Request counts** for the benchmark are computed offline before any run (`run_bench.py --estimate`).
