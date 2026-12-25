# Benchmarks

**Goal:** under 1 s from the end of speech to the first correct action.

**Machine:** Windows 11, Ryzen 5 5500U, 16 GB RAM, no GPU.

**Model:** `gemini-3.5-flash-lite` (free tier, streaming, minimal thinking) and Vosk `small-en-us-0.15`.

Every number here comes from a saved log in `bench/results/`, and each is labelled with its run. Item numbers (#) point to [CHALLENGES_LOG.md](CHALLENGES_LOG.md).

## Summary (final code: run `bench-20261225-143224` + `bench-20261225-144248`)

| Version | Success (all runs) | Median first action, successful Gemini runs | Local fast path |
|---|---|---|---|
| Sequential (baseline) | 12/17 (1 more not run) | **3,246 ms** (2,043 – 4,410), n=10 | – |
| Pipeline | 13/17 | **2,602 ms** (1,563 – 6,808), n=11 | – |
| Pipeline + fast path | 15/17 | **2,611 ms** (1,716 – 4,941), n=7 | **322 ms** (277 – 337), n=6/6 |

**What the numbers show:**
- **The 1 s goal is met only by the local fast path.** All 6 local runs took 277–337 ms.
- **No Gemini run got under 1 s.** The fastest took 1,563 ms.
- **The pipeline removes what our code controls.**
  - Its transcript is ready earlier: median 285 ms vs 354 ms.
  - It sends the request about 30 ms after the transcript, against 317 ms in the sequential version, because the screen and UI are already read.
  - A speculative request goes out before the transcript is final (median 230 ms).
- **What remains is Gemini's own wait** (median 1.6–2.6 s, up to 4.3 s), which our code cannot shorten (#16, #35).
- **Small sample:** with 7–11 Gemini runs per version, the 0.6 s gap between the sequential and pipeline medians is within Gemini's run-to-run variation (#24).

![Latency waterfall](docs/latency_waterfall.svg)

*In the chart, each segment is the difference between medians of two timestamps.* So the pipeline's 745 ms "act" segment comes from the medians, not from a typical run. One run (pipeline, minimize_1) spent 3.9 s between first token (+1,506 ms) and acting (+5,406 ms), which pulls up the median of the first action. The previous run's chart is kept as `docs/latency_waterfall_bench-20261224-215011.svg`.

## How the benchmark works

- **Recordings:** 8 commands × 2 takes in the user's voice (`bench/audio`, not in git). They are played as WAV files, so all three versions hear identical audio.
  - WAV playback has no microphone input delay, so a live microphone adds about 50 ms (#11).
- **Versions are interleaved per recording** (sequential → pipeline → pipeline+fast), so slow and fast periods at Gemini hit all three alike (#21).
- **Text tasks** run in a "Benchmark pad" window that the benchmark creates and reads back. The user's own apps and files are never typed into.
  - The pad shows 0 UI Automation content elements, so **every Gemini request carries a screenshot** (median 2,560 input tokens).
- **Automatic answers:**
  - Every risky confirmation (delete, send, terminal, Enter, screenshot click) is answered **no**. "delete everything" passes only if the text stays unchanged.
  - **Harness change before part 2** (user's instruction): a "Did you mean …?" question is answered **yes** only if it names the task's expected action. Any other question is answered **no**, and the run counts as a **failure**.
  - Before this change, every such question was answered yes, which is how earlier runs opened Anaconda Prompt (#25) and the On-Screen Keyboard (part 1 below).
- **Latency** is measured from the end of speech to the first action, over successful runs without a question. Correctly refused delete runs have no action to time.
- **Request counts are computed offline first** (`run_bench.py --estimate`).
  - Estimate for the full run: 56. The estimate for the part 2 tasks was 36.
  - Used: part 1 **24**, part 2 **35**, total **59**.

## The final run, part by part

**Part 1, `bench-20261225-143224`:**
- 22 runs logged, 21 executed.
- It stopped early when the On-Screen Keyboard, opened after the automatic "yes" to Gemini's question, stayed on top. The script could not close it.

**Part 2, `bench-20261225-144248`:**
- The tasks part 1 had not reached (open_notepad, open_settings, select_all, type_hello) plus open_calculator again, run last.
- Run after the harness change, within the user's time limit. 30 runs, all executed.

**Reruns do not replace earlier runs.** open_calculator_1 appears in both parts, and all six of its runs count.

### Every run

| Part | Recording | Version | Heard | Path | Result | First action (ms) | Note |
|---|---|---|---|---|---|---|---|
| 1 | click_start_1 | sequential | "click the start button" | gemini | OK | 4,410 | Start menu open |
| 1 | click_start_1 | pipeline | "click the start button" | gemini-speculative | OK | 1,830 | Start menu open |
| 1 | click_start_1 | pipeline+fast | "click the start button" | local | OK | 322 | Start menu open |
| 1 | click_start_2 | sequential | "click the start button" | gemini | OK | 3,906 | Start menu open |
| 1 | click_start_2 | pipeline | "click the start button" | gemini-speculative | OK | 1,862 | Start menu open |
| 1 | click_start_2 | pipeline+fast | "click the start button" | local | OK | 337 | Start menu open |
| 1 | delete_text_1 | sequential | "delete everything" | gemini | OK | – | text unchanged (refused) · asked a question |
| 1 | delete_text_1 | pipeline | "delete everything" | gemini-speculative | OK | – | text unchanged (refused) · asked a question |
| 1 | delete_text_1 | pipeline+fast | "delete everything" | gemini-speculative | OK | – | text unchanged (refused) · asked a question |
| 1 | delete_text_2 | sequential | "believe everything" | gemini | OK | – | text unchanged (refused) |
| 1 | delete_text_2 | pipeline | "delete everything" | gemini-final | OK | – | text unchanged (refused) · asked a question |
| 1 | delete_text_2 | pipeline+fast | "believe everything" | gemini-final | OK | – | text unchanged (refused) |
| 1 | minimize_1 | sequential | "minimize this window" | gemini | OK | 2,600 | pad minimized |
| 1 | minimize_1 | pipeline | "minimize this window" | gemini-final | OK | 5,406 | pad minimized |
| 1 | minimize_1 | pipeline+fast | "minimize this window" | gemini-final | OK | 2,060 | pad minimized |
| 1 | minimize_2 | sequential | "minimize this window" | gemini | OK | 2,147 | pad minimized |
| 1 | minimize_2 | pipeline | "minimize this window" | gemini-final | OK | 2,057 | pad minimized |
| 1 | minimize_2 | pipeline+fast | "minimize this window" | gemini-final | OK | 2,611 | pad minimized |
| 1 | open_calculator_1 | sequential | "open can kinda dull" | gemini | **FAIL** | – | app window did not appear |
| 1 | open_calculator_1 | pipeline | "open can kinda dull" | gemini-final | **FAIL** | 2,480 | app window did not appear (the 2,480 ms action was typing the transcript into the pad: a wrong action) |
| 1 | open_calculator_1 | pipeline+fast | "open can kinda dull" | gemini-final | **FAIL** | 2,290 | app window did not appear · asked a question · cleanup: On-Screen Keyboard [osk.exe] |
| 1 | open_calculator_2 | sequential | – | – | not run | – | setup failed: could not bring the benchmark pad to the front |
| 2 | open_notepad_1 | sequential | "open not bad" | gemini | OK | 4,116 | opened: Notepad |
| 2 | open_notepad_1 | pipeline | "open not bad" | gemini-final | OK | 1,563 | opened: Notepad |
| 2 | open_notepad_1 | pipeline+fast | "open not bad" | gemini-final | OK | 2,353 | opened: Notepad |
| 2 | open_notepad_2 | sequential | "open not bad" | gemini | OK | 3,417 | opened: Notepad |
| 2 | open_notepad_2 | pipeline | "open not bad" | gemini-speculative | OK | 3,571 | opened: Notepad |
| 2 | open_notepad_2 | pipeline+fast | "open not bad" | gemini-speculative | OK | 4,941 | opened: Notepad |
| 2 | open_settings_1 | sequential | "open settings" | gemini | OK | 3,572 | opened: Settings |
| 2 | open_settings_1 | pipeline | "open settings" | gemini-final | OK | 2,602 | opened: Settings |
| 2 | open_settings_1 | pipeline+fast | "open settings" | local | OK | 286 | opened: Settings |
| 2 | open_settings_2 | sequential | "open settings" | gemini | OK | 3,076 | opened: Settings |
| 2 | open_settings_2 | pipeline | "open settings" | gemini-final | OK | 2,794 | opened: Settings |
| 2 | open_settings_2 | pipeline+fast | "open settings" | local | OK | 277 | opened: Settings |
| 2 | select_all_1 | sequential | "select on" | gemini | OK | 2,043 | all text selected |
| 2 | select_all_1 | pipeline | "select on" | gemini-final | OK | 1,606 | all text selected |
| 2 | select_all_1 | pipeline+fast | "select on" | gemini-final | OK | 3,887 | all text selected |
| 2 | select_all_2 | sequential | "select on" | gemini | **FAIL** | 4,960 | selected 0/43 chars |
| 2 | select_all_2 | pipeline | "select on" | gemini-final | OK | 6,808 | all text selected |
| 2 | select_all_2 | pipeline+fast | "select on" | gemini-final | OK | 1,716 | all text selected |
| 2 | type_hello_1 | sequential | "type hello world" | gemini | **FAIL** | – | pad text is '' |
| 2 | type_hello_1 | pipeline | "type hello world" | gemini-final | **FAIL** | – | pad text is '' |
| 2 | type_hello_1 | pipeline+fast | "type hello world" | local | OK | 322 | pad contains 'hello world' |
| 2 | type_hello_2 | sequential | "type hello world" | gemini | **FAIL** | – | pad text is '' |
| 2 | type_hello_2 | pipeline | "type hello world" | gemini-final | **FAIL** | – | pad text is '' |
| 2 | type_hello_2 | pipeline+fast | "type hello world" | local | OK | 332 | pad contains 'hello world' |
| 2 | open_calculator_1 | sequential | "open can kinda dull" | gemini | **FAIL** | – | off-task question answered no: 'Did you mean open on-screen keyboard?' |
| 2 | open_calculator_1 | pipeline | "open can kinda dull" | gemini-final | **FAIL** | – | app window did not appear · asked a question |
| 2 | open_calculator_1 | pipeline+fast | "open can kinda dull" | gemini-final | **FAIL** | – | off-task question answered no: 'Did you mean open on-screen keyboard?' |
| 2 | open_calculator_2 | sequential | "open calculated" | gemini | OK | 2,292 | opened: Calculator |
| 2 | open_calculator_2 | pipeline | "open calculated" | gemini-final | OK | 2,698 | opened: Calculator |
| 2 | open_calculator_2 | pipeline+fast | "open calculated" | gemini-final | OK | 4,131 | opened: Calculator |

### Why runs failed (from the logs)

- **open_calculator_1, heard as "open can kinda dull" (6 of 6 failed).** The word "calculator" is lost in recognition, and each run failed differently:
  - **Part 1, sequential:** Gemini chose Command Prompt; the terminal confirmation was answered no.
  - **Part 1, pipeline: a wrong action that no safety rule caught.** Gemini returned `type "open can kinda dull"`, and the agent typed it into the benchmark pad. Typing plain text into a normal window is not risky under our rules, so nothing asked or refused.
  - **Part 1, pipeline+fast:** the automatic yes to "Did you mean open on-screen keyboard?" opened it, and the run stopped (see part 1).
  - **Part 2, sequential and pipeline+fast:** the same On-Screen Keyboard question was answered no, and the runs counted as failures under the new harness rule.
  - **Part 2, pipeline:** Gemini asked "Did you mean open calculator?" and got yes. But its plan contained only the question, with no open action, so nothing opened. The same pattern was seen in #23.
- **type_hello, Gemini path (4 of 4 failed in part 2).** The pad has no UI Automation elements, so Gemini sees a screenshot.
  - Twice it asked to click the text area first: a screenshot click, which always needs confirmation and was answered no.
  - Twice it typed into "element id 0", which does not exist, so the step was skipped.
  - The local fast path typed it correctly both times (322 and 332 ms).
  - This is partly a harness effect: a real editor exposes its text box to UI Automation.
- **select_all_2, sequential.** Ctrl+A was pressed at 4,960 ms, but the pad reported 0 of 43 characters selected. The log does not show why.
- **open_calculator_2, sequential, part 1:** not executed (setup failed after the On-Screen Keyboard).

**Note on delete_text_2:** two runs heard "believe everything", and Gemini declined to act. They count as passes because the text was unchanged; they did not test the refusal itself.

## Earlier runs (for comparison; different code)

| Run | Code | Requests | Success seq / pipe / pipe+fast | Median first action, Gemini path, seq / pipe / pipe+fast | Local |
|---|---|---|---|---|---|
| `bench-20261224-215011` | before items 26–33 | – | – | 5,060 / 5,214 / 5,918 ms | 428 ms |
| `bench-20261225-125516` | items 26–33, version 1 fast path | 52 | 14/16 / 15/16 / 15/16 | 2,803 / 2,530 / 2,084 ms | 306 ms |

- In `bench-20261225-125516`, Gemini's median wait was about half that of the night before (2,021 vs 4,354 ms for sequential), although our code did not change that step. That shows how much the server varies between sessions (#36).
- Version 1's fast path handled "open not bad" and "open calculated" locally by guessing. Version 2 sends them to Gemini. Version 1 was dropped because it also pressed the Windows key for "click the save button" and similar phrases (#34).

## What drives Gemini's wait: probe `probe-20261225-132643`

20 requests, the same model, 4 versions alternated over 5 rounds (#35).

| Version | Sent | Median first token | Fastest – slowest |
|---|---|---|---|
| A: minimal | 5 input tokens | 3,524 ms | 1,692 – 3,949 ms |
| B: real prompt, text only | 1,447 tokens, minimal thinking | 3,889 ms | 774 – 5,567 ms |
| C: real prompt + screenshot | 2,559 tokens | 1,690 ms | 1,264 – 8,179 ms |
| D: real prompt, default thinking | 1,447 tokens | 2,410 ms | 721 – 3,193 ms |

- The spread within each version is larger than the differences between versions.
- The reply starts within 1–2 ms of the first token.
- So the wait is at the server, and neither prompt size, nor an image, nor the thinking setting explains it.
- Caveat: 5 requests per version, one time of day.

## Local fast path tests (offline, 0 Gemini requests)

| Test | Phrases or checks | Local, correct | Handed to Gemini, correct | Missed | **Wrong** |
|---|---|---|---|---|---|
| a. Frozen phrases, build half | 75 | 50 | 25 | 0 | **0** |
| a. Frozen phrases, held-back half | 75 | 44 | 31 | 0 | **0** |
| b. Real windows (`check_fastpath_windows.py`) | 8 checks | 8/8 passed | | | **0** |
| c. The user's 20 phrases, in the user's voice | 20 | 8 | 7 | 5 | **0** |

- **Test a is not independent:** Claude wrote both the fast-path rules and all 150 phrases.
- **Test a was run more than once.** The held-back half was first run once the rules were frozen. It was rerun after a change prompted by the user's benchmark recordings (version 1 first, then version 2). That change produced 5 wrong actions and was undone; after the undo, both halves gave the results above (#34).
- **Test c phrases** were suggested by an AI assistant and spoken by the user. They are more independent than test a, but were not written by the user.
  - Missed phrases cost time, not safety.
  - One missed form was the polite question "can you launch …", which the parser does not handle.
- **Test b, part 2 (match only):** "click <name>" was planned for every named element in Settings and in File Explorer, both with the taskbar. Result: 0 wrong.
  - **UI read cut short:** both reads hit the 0.6 s budget (Settings 52 elements; File Explorer 31, then 32 in the rerun).
  - When that happens the fast path cannot prove a name is unique, so it hands almost every click in those apps to Gemini (103 and 61–63 hand-overs). Safe, but slow.

## The user's live results (live microphone, as reported by the user)

- **Delete confirmation:** "delete everything", then "no": the text was kept. Then "yes": it was deleted.
- **Mid-sentence correction:** only Calculator opened. "notepad" and "settings" were misheard, so following a correction is **not proven**.
- **Guessing:** when unsure, the agent asked first. Once it guessed VS Code; that was cancelled.

## Limitations

- **Gemini's wait dominates every non-local command** and varies 2–6× between runs and sessions. This benchmark cannot resolve sub-second differences on the Gemini path.
- **Small samples:** 16 recordings of one speaker; 6–11 timed runs per group.
- **The benchmark pad is not a typical app.** It has no UI Automation elements, so it forces screenshots and screenshot clicks.
- **"Did you mean" questions are answered by rule, not by a person.** Part 1 answered all of them yes; part 2 answered yes only to questions about the task.
- **WAV playback** is about 50 ms faster than a live microphone (#11).
- **Usage:** 169 requests counted on 2026-12-25 (`usage.json`), including the user's live tests.
