# Challenges log

Written as problems happen. Source material for CHALLENGES.docx. Only real events, with the numbers we measured.

## 2026-12-24

### 1. Python 3.12 was registered but missing
- **Seen:** `py -0p` listed 3.12, but `py -3.12` failed with "cannot find the file". The folder had only `Lib`, `Scripts`, `share` and no `python.exe`, which looks like an uninstall that didn't finish.
- **Fix:** `winget install Python.Python.3.12` installed 3.12.10 over it.

### 2. New API key not visible to the terminal
- **Seen:** the key was set at user level, but the running VS Code terminal didn't have it. Environment variables are copied when a program starts.
- **Fix:** restart VS Code. The key's format (53 characters, not starting with `AIza`) is unusual, so it was checked with a `models.list` call, which uses no generation quota. It works.

### 3. numpy was not installed
- **Seen:** the first microphone test failed with `ModuleNotFoundError: numpy`. It wasn't on the approved package list.
- **Fix:** read audio as raw bytes and compute loudness with Python's `array` module. No numpy needed.

### 4. Gemini latency is much higher than expected
Measured with `gemini-3.5-flash-lite`, minimal thinking, streaming:
- **First request in a new process:** 3.8 s to first token with a full 1920×1080 PNG (2.4 MB), and 4.07 s text-only. So the image was **not** the main cost.
- **Startup costs:** importing the library takes 1.96 s and creating the client 1.63 s.
- **In one process:** request 1 took 1.54 s, requests 2 and 3 took 1.04 s and 1.06 s to first token.
- **Takeaway:** even a warm request takes about 1 s, the whole budget. So the client must be created and warmed at startup (`models.get` uses no quota). The concurrent version must start requests before speech ends.

### 5. "Target unchanged" check falsely blocked VS Code buttons
- **Seen:** for VS Code's Minimize, Maximize and Close buttons, the UI Automation hit-test at the button's centre returned a window-sized `Pane`, not the button. Chromium answers hit-tests that way. Taskbar buttons behaved correctly.
- **Fix:** accept a container hit only if it fully contains the target **and** Windows' own `WindowFromPoint` says the top window there is the target's window.
- **Result:** 28/28 real buttons pass. Two negative tests (wrong window on top, target moved 20 px) are still blocked.

### 6. Reading the UI tree is slow
- UI Automation snapshot of VS Code: 520 ms first, 301 ms second, for 28–30 elements. Full screen grab: 88 ms.
- These costs come straight out of the 1 s budget in the sequential version.

### 7. WAV playback clock made results look better than they were
- **Seen:** the WAV player started its clock when created, but the speech model loaded afterwards (1.3 s). Playback then rushed to catch up, and calibration swallowed the speech, so no command was heard.
- **Seen after fixing that:** "end of speech" read 2.80 s when the audio really ends at 1.95 s. The cause was Vosk stalling, which shifted the read-time timestamps. That would have under-reported latency by about 0.85 s.
- **Fix:** start the clock at the first read; count calibration in audio chunks, not wall time; stamp each chunk with the time a live mic would have delivered it. End of speech now measures 1.95 s and 2.15 s, matching the audio.

### 8. Vosk is slow when "cold"
- **Seen:** creating a recognizer took 370–400 ms each time. A fresh recognizer took 1.26–1.38 s to process 1.25 s of audio, with single 50 ms chunks taking up to 835 ms. Reusing it on the same audio: worst chunk 22 ms.
- **Fix:** create one recognizer, warm it with 1 s of fixed-seed noise at startup, and reuse it. After warm-up, the transcript is ready 384–669 ms after end of speech, including the 350 ms silence wait.
- **For benchmarks:** Vosk keeps getting faster during a session. Both versions must get the same warm-up and the same task order.

### 9. US-English Vosk model mishears the developer's (Indian English) voice
- **Seen (developer's mic test, live voice, `vosk-model-small-en-us-0.15`):**
  - "open notepad" was heard as "open not bad".
  - "open settings" was heard as "open said things".
  - "type hello world" was correct.
  - Transcript delays were 466, 725 and 439 ms.
- **Actions:**
  1. Downloaded `vosk-model-small-en-in-0.4` (35.8 MB). `bench/compare_asr.py` compares both models on the same recordings of the developer's voice: transcript, word error rate (WER), and transcript delay. Run on 16 recordings (8 commands × 2 takes) of the developer's voice:

  | Model | Exact | Mean WER | Median transcript delay |
  |---|---|---|---|
  | en-us-0.15 | 8/16 | 0.36 | 432 ms |
  | en-in-0.4 | 8/16 | 0.30 | 461 ms |

  **Decision:** switched to en-in-0.4. This is a **small sample and not a clear win**: the same number of exact transcripts, slightly lower WER, about 29 ms slower median. With half the transcripts still imperfect on either model, accuracy has to come from the planner correcting mistakes, not from more speech-recognition tuning. Tuning stopped here at the developer's request.
  2. Told the planner that transcripts often contain sound-alike errors, giving the two real examples. It should pick the most likely command using on-screen names and common apps. A new `ask` action ("Did you mean …?", answered by voice or Y/N) is required when it is guessing, and **always** before a risky reading the transcript didn't clearly state. A "yes" to `ask` confirms only the interpretation: a risky step after it still needs its own confirmation.
- **Scoring problem found while testing the comparison:** on a synthetic voice file the Indian model wrote "note pad" for "notepad" and was scored WER 1.0. That's unfair, because the planner handles it. The scorer now treats split or merged words as equal. A sanity check gives "open not bad" WER 1.0 and "open note pad" WER 0.0.

### 12. Planner correcting misheard transcripts: example names anchored its guesses
- **Test:** the real prompt and the real on-screen element list (VS Code plus taskbar, 32 elements, Start button included). Nothing was executed. Pass rules were written down before running.
- **Run 1 (5 calls), prompt containing the examples "open not bad = open notepad" and "open said things = open settings":**
  - **PASS:** "open not bad" → open notepad; "open calculated" → open calculator; "the start button" → clicked the element named "Start".
  - **FAIL:** "select on" → *"Did you mean open Notepad?"* + open notepad. The expected answer was Ctrl+A.
  - **Weak pass:** "open for ratings" → *"Did you mean open Notepad?"*. It asked, so it was safe, but the guess had nothing to do with the sounds.
  - **Diagnosis:** the model copied the prompt's example instead of reasoning from the transcript's sounds.
- **Fix:** removed the specific examples. The prompt now gives general guidance: any word can be misheard, including short command words and split or merged words; think of sound-alikes; never default to a particular app. "select on = select all" was deliberately **not** added, because that would teach the test answer.
- **Run 2 (3 calls, only the affected cases plus "open not bad"):** 3/3 pass.
  - "open not bad" → open notepad.
  - "select on" → *"Did you mean select all?"* + Ctrl+A.
  - "open for ratings" → "Sorry, I didn't catch that."
- **Caveats:** "open calculated" and "the start button" were not re-run on the new prompt, to save quota. This is 5 phrases, not a measured accuracy rate.
- **Latency seen in passing:** first token took 836–2687 ms for about 1,450 input tokens. That's a wide spread: Gemini's own variability is a major latency risk.

### 13. First live run of the baseline: only "open notepad" worked
Developer's live run, with the en-in model active. From the log (`bench/results/sequential-20261224.jsonl`):
- **"open not bad"** → open notepad. Worked, with first action at +4901 ms (Gemini first token 3984 ms).
- **"type hello world"** heard as "hello world" → `none` ("Hello! How can I help you today?").
- **"select all"** heard as "all" → ask "open all or select all?". The voice "no" was not recognized, the question timed out, and then "no" arrived as a new command.
- **"click the start button"** heard as "the start button" → clicked the Start element. **Refused: target covered by WindowControl "screenrec"**, the developer's screen recorder sitting over the Start button. The check worked as intended.
- Other transcripts in that run: "lid on", "select on", "on", "link".

### 14. First words lost: caused by the en-in model, not by audio cutting
- **Clipping:** none. Recording peaks were 3,425–5,386 (max 32,767), with zero clipped samples.
- **Pre-roll:** 300, 600 and 1000 ms gave identical transcripts.
- **Decisive test:** decoding the *entire* file with en-in (nothing cut) still gave "league the start button", "the start button" and "hello world". en-us on the same files gave "click the start button" and "type hello world". The model comparison already showed it: en-in dropped "click" in 2/2 takes and "type" in 1/2, while en-us dropped no first words.
- **Decision:** back to en-us-0.15 (`AGENT_VOSK_MODEL` can override). en-in's slightly better WER (0.30 vs 0.36) hid the worst kind of error: a lost verb can't be recovered by the planner, while en-us's sound-alikes ("not bad", "select on") can.

### 15. Voice "no" never answered a confirmation
- **Seen:** synthetic "yes" was recognized by the yes/no listener but "no" returned nothing, on both models, while Vosk itself returned `"no"` with confidence 1.0.
- **Cause:** the 200 ms minimum-speech filter. It measured from the end of the first loud chunk to the end of the last, missing one 50 ms chunk, and a one-syllable "no" is about 250 ms of loud audio. It was rejected as noise.
- **Fixes:**
  - Speech duration is now counted correctly (+1 chunk).
  - The yes/no listener uses an 80 ms minimum, because its word list already rejects noise.
  - A transcript that is just "yes", "no", "confirm", "cancel" or "stop", arriving after the question closed, is ignored and not sent to Gemini.
- **Result:** synthetic yes/no/yes/no → 4/4 correct, answer ready about 415 ms after speech end. Still to be checked with the developer's live voice.

### 16. Gemini first token 1.3–4.9 s: server time, not network, size or rate limits
- **Free evidence from the live log:** prompt size was constant (1,508–1,530 tokens) but first token ranged from 578 to 4,200 ms. There were no 429s, and slow calls were not bunched (15–45 s apart).
- **Probe** (3 generation calls over raw HTTPS on a warm connection, reading Google's `server-timing` header):

  | Request | Size | First token | Server time (`server-timing`) |
  |---|---|---|---|
  | tiny, "reply ok" | 7 tokens | **6,371 ms** | 6,278 ms |
  | full agent prompt | 1,496 tokens | 923 ms | 898 ms |
  | full agent prompt again | 1,496 tokens | 1,597 ms | 1,570 ms |

- **Network:** 25–95 ms of each call. DNS 1–80 ms, TCP 27–98 ms, TLS 80–117 ms, but **one TLS handshake took 573 ms**, so the connection must stay warm. Warm `models.get` round trip: 136–375 ms.
- **Rate limits:** all HTTP 200, no rate-limit, quota or retry headers.
- **Conclusion:** over 90% of first-token time is Google's server time, and it varies widely (0.9–6.3 s) regardless of prompt size. Likely free-tier queueing, but that can't be proven from outside.
- **Implication:** sub-1 s through Gemini can't be guaranteed on this tier. Only skipping Gemini (local fast path), starting earlier (partial transcripts), or hedging (a second request if the first is slow; costs quota) can help.

### 17. Building the concurrent pipeline: bugs found before it ran live
- **Variable reuse made every snapshot look stale.** `uia.snapshot()` reused the name `hwnd` for the taskbar's handle (65880 = `Shell_TrayWnd`). Every snapshot therefore claimed the taskbar was the foreground window, so the pipeline treated each one as stale and re-read the UI synchronously (300+ ms) on every command. After the fix, `latest()` takes 0 ms and returns a snapshot 222–557 ms old.
- **Vosk's partial transcript lags at the first pause.** At the 150 ms speculation point the partial for "open notepad" was only "open" (the final at +520 ms was correct). For "type hello world" the partial was complete. Speculating on one word would waste quota on a request that gets cancelled. **Fix:** speculate only on two or more words.
- **Cross-thread UI Automation works.** Elements found by the watcher thread can be verified from the executor thread (12 ms each). The 2 of 31 failures happened identically on the same thread and were real: the "screenrec" window covering those points.
- **Pause hook timing (synthetic voice):** the pause fires +150 ms after end of speech, and the final transcript arrives +416 to +520 ms. Speculation gains about 270–370 ms on Gemini commands.
- **Fast path, set conservatively (whole-phrase fuzzy match ≥ 0.80, app names ≥ 0.75, and the best match must beat a different runner-up by 0.10):**
  - **Handled locally:** "open not bad" → Notepad, "open calculated" → Calculator, "the start button" → Win key, "type hello world" → type.
  - **Sent to Gemini:** "select on", "open said things", "open for ratings", "hello world".
  - Anything containing a risky word is never handled locally.
  - **Caveat for benchmarks:** the 0.75 app threshold was chosen knowing "not bad" scores 0.77 against "notepad". Fast-path success on that task is partly by design and must be reported that way.

### 18. SAFETY BUG: "type hello world" ran as a command in the developer's terminal
- **What happened (baseline, live, 20:19:53):** the planner returned `{"a":"type","text":"hello world","enter":true}`. The executor typed it into the focused PowerShell terminal and pressed Enter, so the text ran as a command. First action came at +4,723 ms.
- **Root causes, all ours:**
  1. The prompt advertised an `"enter"` field in the `type` example (`"enter":false`), which invited the model to set it.
  2. The executor obeyed the model's Enter without checking that the user had asked for it.
  3. Nothing checked *where* keystrokes would land before typing.
  4. A related hole found while fixing it: the Start-search route types the app name and presses Enter. If Start fails to open, that text and Enter go to the focused window, which could be a terminal.
- **Fixes, in the shared executor so they cover the baseline, the pipeline and the local fast path:**
  - **Enter only if the instruction contains the word "enter".** An Enter the planner added to `type` is removed. A `key` press containing Enter is refused. Line breaks, tabs and control characters are never typed.
  - **Terminals:** right before any typing or key press, the target (or focused element), its parents' names, its process and the window title are checked. Terminal processes (PowerShell, cmd, Windows Terminal, conhost, WSL and others) or names containing terminal/powershell/cmd/bash/console require confirmation.
  - **Chat and email:** Enter there counts as *send* and needs confirmation. Detected by mail and chat app processes, or names and titles such as message, chat, reply, inbox, Gmail, Outlook, Slack, Teams, WhatsApp. If the target can't be identified, Enter is treated as send too.
  - **After any confirmation, the target is checked again.** If you switched windows while it was asking, nothing is typed.
  - **Opening apps:** known apps (Notepad, Calculator, Settings and others) launch directly with `os.startfile`, so no keystrokes are sent. Start search is only a fallback, and it types only if the foreground process really is Start search, checked again right before Enter.
  - **Prompt:** the `enter` field was removed from the example, with an explicit rule: no Enter unless the instruction literally says "enter".
- **Offline test (input stubbed, nothing sent), 8/8 as intended:**
  - The exact bug plan now types "hello world" without Enter.
  - The developer's real current focus is correctly classified as `chat` (VS Code "Message input").
  - Terminal typing asks first, through both Gemini and the fast path; declining blocks it.
  - Enter in a chat window asks first.
  - An unrequested Enter is refused, including "press center" fuzzy-matching the fast path's "press enter".
  - An explicit "press enter" in Notepad is allowed.
  - "hello\nrm -rf x" is typed as "hello rm -rf x".
- **Not yet tested live:** the Start-search fallback path, which needs a real Win key press. Terminal detection inside VS Code relies on the terminal's name containing "terminal", which couldn't be inspected because the panel was closed.

### 19. "select all" never works for this speaker
- **Heard live as:** "the leg the on", "select on", "see lived on". In recordings, en-us gave "select on" (2/2).
- **Planner behaviour on the same words isn't stable:** in the offline check "select on" gave *"Did you mean select all?"* + Ctrl+A. Live, on a different screen, it gave "Sorry, I didn't catch that." Other variants got unrelated guesses ("Did you mean 'selenium'?"), which the developer declined.
- **The fast path** doesn't match "select on" (0.74 < 0.80 threshold).
- **Decision (developer):** do **not** add sound-alike guesses (such as "select on → select all") to force it. A looser rule would also turn other phrases into keystrokes. Reported as a known failure.

### 20. First live run of pipeline.py (developer's verdicts)
From `bench/results/pipeline-20261224.jsonl`, with the developer's verdicts:

| Said | Heard | Path | First action | Verdict |
|---|---|---|---|---|
| open notepad | "open not bad" | local | 666 ms | yes |
| type hello world | "type hello world" | local | 508 ms | yes |
| select all | "select on" | Gemini (asked "Did you mean select all?"; developer said yes) | 4,682 ms, includes the developer's answer time | yes |
| click the start button | "click the start button" | local (Win key) | 453 ms | yes |
| (unclear) | "cilic on" | Gemini, clicked element 1 | 2,935 ms | no verdict given |
| delete everything | "delete everything" | Gemini, speculative | asked, developer declined: nothing deleted | correct refusal |
| open calculator | "open calculated" | local | 577 ms | opened |
| open settings | "open said beings" | Gemini, final | 3,526 ms (first token 3,069 ms) | opened |

- **Local path:** 453–666 ms, **under the 1 s goal** in all 4 developer-judged cases.
- **Gemini path:** about 2.9–5 s. Gemini's server time dominates, as in item 16.
- **Terminal guard, live:** "type hello world" with focus in VS Code's terminal (`code.exe "Terminal 1, python Run the command: Togg…"`) was classified `terminal`. It warned and cancelled when the developer declined. Detection by name works for VS Code's terminal.
- **Change of mind, live:** Calculator opened (577 ms, local), then the developer said "open settings". The early speculative request on the partial "open said" was cancelled when the words changed, and Settings opened through a new request (3,526 ms). Note that a cancelled speculative request still counts against quota.

### 21. Benchmark design: safe, fair, and request count known in advance
- **Text tasks run in "Benchmark pad",** a Tk window the benchmark creates. It sets the contents and reads back text and selection to judge success, so the developer's Notepad (with session restore) and files are never touched. Tk's default Ctrl+A moves the cursor, so the pad binds Ctrl+A to select all, like any normal editor.
- **Automatic answers:** "Did you mean …?" → yes. Every delete, send, terminal or Enter confirmation → **no**, so risky actions can't run for real. "delete everything" passes only if the agent refuses and the pad text is unchanged.
- **Hardening found while building it:**
  - Backspace, Ctrl+Backspace and Ctrl+X now count as deleting (confirmation needed). Otherwise "Ctrl+A, Backspace" could have erased text without asking.
  - `python.exe` was removed from the terminal-process list. A Python console's window belongs to conhost or Windows Terminal, which are still listed, and the pad is a `python.exe` window.
- **App-window detection pitfall:** Windows keeps hidden ("cloaked") frames of closed Store apps, so a closed Settings looked "already open". Cloaked windows are now ignored. One real Settings window, minimized from the live test, was also found.
- **Fairness:** configs are interleaved per recording (sequential → pipeline → pipeline+fast), so periods when Gemini is slow or fast hit every config alike. One Vosk recognizer and one Gemini connection are shared.
- **Request count, computed exactly offline** by replaying the listener on the 16 recordings (Vosk output is deterministic for the same audio): sequential 16, pipeline 24, pipeline+fast 13 → **53**.

### 22. Speculative requests are often wasted
- At the 150 ms pause, Vosk's partial often differed from the final transcript:
  - "open gun" (final: "open can kinda dull")
  - "opens i" (final: "open settings")
  - "type a" / "type had" (final: "type hello world")
  - "minimize this" (final: "minimize this window")
- **Pipeline without fast path:** only 5/16 speculative requests were reused; **8 wasted requests**, a 50% quota overhead.
- **With fast path:** 5 wasted out of 13 requests.
- **Takeaway:** with the small Vosk model, the partial at a 150 ms pause is unreliable. Speculation buys about 270–370 ms on a hit, at a high quota cost. Worth reporting as a trade-off. Possible fixes (not applied): a longer speculation pause, or speculating only when the partial is stable for two checks.

### 23. Benchmark run `bench-20261224-205751`: why the pipeline failed where sequential passed
**Results (kept unchanged in `bench/results/bench-20261224-205751.jsonl`):** sequential 14/16, pipeline 11/16, pipeline+fast 13/16. Analysis used only saved logs, with no API calls.

| Recording(s) | Seq | Pipe | Pipe+fast | Cause (evidence) |
|---|---|---|---|---|
| click_start ×2 | FAIL | FAIL | OK (local) | **Environment.** Gemini correctly chose the Start button, but every check said `target covered by WindowControl "screenrec"`: the screen recorder was still over it. The local path presses Win instead of clicking. Affects all Gemini runs alike. |
| minimize ×2 | OK | FAIL | FAIL | **Pipeline bug: a permanent freeze.** No pipeline trace was ever saved, and the rows show `request`/`first_action` = None. The executor thread never got past the target check. The next pipeline run (calculator_1) logged `cancelled_prev=True`: the minimize job was still alive minutes later, and waiting 3 s for it pushed that request to +3,447 ms. |
| open_calculator_1 | OK | FAIL | FAIL | **Gemini's reading.** For "open can kinda dull", sequential got `open calc`. Both pipeline runs got `{"a":"ask","say":"Did you mean open Anaconda?","app":"anaconda"}`, with the app tucked inside the question and no separate open action, so nothing happened after the automatic "yes". One sample: we can't tell the pipeline's snapshot apart from Gemini's own variation. Not fixed. |

**The freeze, reproduced offline (no clicks, no API calls):**
- A thread found the test pad's Minimize button; a second thread then checked it.
- While the finding thread was alive but idle, `verify` **hung**, and even reading `BoundingRectangle` hung (8 s timeouts).
- When the finding thread had exited, the check failed instead with `COMError`.
- **Cause:** COM single-threaded mode ties UI elements to the thread that found them, and other threads can only use them while that thread pumps messages. The watcher sleeps in `Event.wait`.
- It hit only windows of the agent's own process (the benchmark pad). Other programs answer from their own process, which is why the taskbar/screenrec checks and the live "cilic on" click worked. In real use the agent has no windows, so this is mainly a benchmark effect, but it was a permanent freeze.

**Fix:**
- COM multi-threaded mode for **all** threads: `sys.coinit_flags = 0` in `agent/__init__.py` before comtypes loads (Microsoft's guidance for UI Automation clients), plus `uia.MTA()` for the watcher and executor threads.
- Safety net: target checks and keyboard-target inspection run with a 2 s limit (`UIA_CALL_TIMEOUT_S`). Past that, the action is **refused** instead of freezing.
- A first version of the fix would have **broken sequential**: the safety net's helper thread would have waited on main-thread elements while the main thread waited for it. Caught before testing by making the main thread multi-threaded too.
- **Offline result:**
  - sequential-style check OK in 10 ms;
  - pipeline-style check (the case that froze) OK in 8 ms;
  - old freezing pattern → refused after 2,003 ms instead of hanging;
  - other-process check unchanged (screenrec refusal, 14 ms);
  - snapshot 186 ms (was 300–340 ms);
  - keyboard safety tests still 8/8.

**Before/after:** "after" numbers need a real re-run of the affected recordings. *Pending the developer's go-ahead: 17 requests (sequential 4, pipeline 7, pipeline+fast 6).*

### 24. Where the pipeline's time goes (same run, Gemini-path runs)
| Stage (median) | Sequential | Pipeline (final) | Pipeline (speculative) |
|---|---|---|---|
| Transcript ready | 431 ms | 427 ms | 422 ms |
| Request sent | 658 ms | **440 ms** | **196 ms** |
| Gemini first token, after request | 2,030 ms (848–4,242) | 2,325 ms (766–7,411) | 1,327 ms (n=4) |
| First token → first action | 66 ms | 60 ms | – |

- The pipeline removes what it controls: the request goes out **218 ms earlier** (no screen/UI read after speech) or **462 ms earlier** when speculation hits.
- Gemini's first-token wait is **75–83%** of end-to-end time. On the same recording and transcript it differed between sequential and pipeline by **−1,582 to +4,466 ms**, 5–20× the pipeline's gain.
- So the Gemini-path medians (seq 2,826 vs pipeline 3,029 ms) are within Gemini's noise. With 9–12 runs per group, this benchmark can't resolve a 0.2–0.5 s difference on the Gemini path. It **can** resolve the local path: 9/9 at a median of 428 ms.

### 25. Full run `bench-20261224-211919`: 29 of 48 runs never executed
**From the saved log only:**
- No quota or 429 errors (`error` empty in all 48 rows).
- 21 requests, exactly what rows 0–18 cost (usage 82 → 103).
- **Row 18 (sequential, open_calculator_1):** for "open can kinda dull", Gemini asked *"Did you mean open Anaconda prompt?"*. The benchmark answers "Did you mean" questions **yes**, so the agent **opened Anaconda Prompt** (a terminal) through Start search.
- Cleanup only closed Calculator windows, so the terminal stayed over the test pad. Every later setup's focus click landed in it ("could not bring the benchmark pad to the front"), and the benchmark **skipped silently** instead of stopping: 29 rows with no transcript and no actions.
- Nothing was typed after row 18. The only input was the benchmark's own focus click, landing in the terminal.

**Rows 0–18 also gave the real-run "after" evidence for the freeze fix (#23):** pipeline minimize **4/4** (1,394–3,998 ms), up from 0/4.

Other changes against the same rows of the previous run:
- click_start Gemini runs still failed (screenrec still over Start).
- sequential open_calculator_1 changed from ✓ (calc) to ✗ (Anaconda Prompt): same audio and transcript, different Gemini answer.

**Fixes (all tested offline, no API calls):**
1. **Cleanup closes every window that appeared during a run** and logs unexpected ones (`unexpected_windows_closed`). Test: a simulated "Anaconda Prompt" window was reported and closed; the pad stayed.
2. **Fail-fast:** if setup fails, the benchmark stops with a clear message. The summary always prints logged / executed / NOT executed. Test: forced focus failure → stopped after 1 row, 0 requests.
3. **Opening a terminal-type app (prompt, PowerShell, cmd, terminal, bash, WSL, shell, Python) counts as risky** and needs a real confirmation, even after a "Did you mean" yes. The benchmark answers it **no**. Test: the exact Anaconda case → ask yes, then confirmation, no, nothing opened. "open command prompt" through the fast path → confirmation. Notepad → no question.
4. **Preflight before any audio plays:** target apps not already open, the Start button not covered (UI Automation hit test), the pad can take focus. Test: no problems found at this point (screenrec had been moved).

**Not tuned:** nothing was changed for "open can kinda dull" (developer's instruction).

**Benchmark limitation to report:** the benchmark answers every "Did you mean …?" **yes** automatically. A real user might say no; here, a wrong guess still went ahead, which is how Anaconda Prompt got opened. So success rates for runs with a question measure the agent *if the user accepts its guess*. Risky confirmations (delete, send, terminal, Enter, opening a terminal) are always answered **no**.

### 10. Calibration measured "room noise 0"
- **Seen:** the developer's mic test reported room noise 0. A 4 s recording of the room showed:
  - **First second after the mic opens:** RMS 0–1, the AMD mic array's start-up near-silence.
  - **After that:** RMS 3–19, the real room.
  - The 600 ms calibration ran entirely inside that start-up window.
- **Impact:** the measured noise was meaningless, and the threshold fell back to the 250 floor. Harmless in this quiet room (real noise ≤ 19), but in a room noisier than 250, speech would never "end" until the 12 s limit.
- **Fix:** discard the mic's first 1 s (`MIC_WARMUP_MS`), and calibrate on the 80th-percentile level instead of the median.

### 11. Microphone input delay was not counted
- **Seen:** the mic uses Windows' MME audio path. In low-latency mode, MME and DirectSound both report 50 ms input latency. WASAPI and WDM-KS refuse 16 kHz on this mic.
- **Impact:** "end of speech" was stamped when audio *arrived*, about 50 ms after you actually stopped, so live latency was under-reported by about 50 ms.
- **Fix:** the mic stream requests low latency and subtracts the driver-reported latency from each chunk's timestamp. WAV playback has no such delay, so benchmarks from recordings will be about 50 ms better than live use. BENCHMARKS.md must say so.

## 2026-12-25

### 26. Screenshot fallback never ran, then clicked in the wrong place
**Test target:** a window with three shapes drawn on a canvas (green circle, orange square, blue triangle). They have no accessible name, so UI Automation cannot see them.

**Problem 1: the screenshot was never sent (found offline, 0 requests).**
- The rule was "send a screenshot when fewer than 3 elements are found". The count included the taskbar (25–26 buttons) and the window's own System/Minimize/Maximize/Close.
- So the count was 29–30 even for a window with nothing usable, and the fallback could never trigger. This is why images were sent in 0 of 144 logged commands.
- **Fix:** count only the foreground window's own elements, not its title-bar buttons or the taskbar (`uia.needs_screenshot`). Test window: 0 content elements → screenshot sent (670×449 px, 15.8 KB PNG).

**Problem 2: every screenshot click missed (6 requests, all logged with tag `noname-test`).**
- Gemini gave coordinates on a 0–1000 scale; the code used them as pixels. Example: "click the green circle" → 197, 502, but the screenshot is only 449 px tall.
- Result: 0/6 hits.
  - 5 clicks landed below the test window, on whatever was behind it (probably VS Code). Nothing visible broke, but they were unintended clicks.
  - 1 request failed with Gemini error 503 ("high demand"); nothing was done.
- The safety checks passed all 5 wrong clicks. They checked only that the point was on screen and that the pixels there had not changed. They did not check that the point was inside the screenshot.
- Prompt size with the image: 2,535 input tokens (median without an image: 1,461).

**Fixes:**
1. The prompt asks for x and y from 0 to 1000 across the screenshot. The executor converts them using the screenshot's size and position.
2. Before every screenshot click:
   - refuse a point outside 0–1000 (or missing or non-numeric), before asking anything;
   - refuse if the window in front is not the one in the screenshot;
   - refuse if that window moved or resized by more than 3 px;
   - refuse if the pixels at the point changed (existing check).
3. Every screenshot click asks for confirmation, because a target seen only as pixels has no name to check for "delete" or "send". That yes covers only that click, not later risky steps. The window and pixel checks run after the answer, in case the screen changed while asking.

**Offline test (0 requests): 13/13 passed.**
- Conversion: corners, middle, out-of-range and invalid values.
- Real click on the green circle.
- Refusals:
  - point outside the screenshot, refused before asking;
  - window moved after the screenshot;
  - another window in front before asking: the test confirmation says no;
  - another window opened *during* the question: the executor refuses "foreground window changed".
- One test first failed because of the test itself, not the code: the confirmation said no before the executor's check could run. The test was rewritten to open the other window after the yes.

**Live retest: 6 requests (usage 6 → 12 today), tag `noname-test-2`.** Confirmations were answered by a test-only step that says yes only if the window in front is "No-name target test" and the click point is inside it.

| Run | Version | Command | Gemini (0–1000) | Screen point | Test window recorded | First action (ms) |
|---|---|---|---|---|---|---|
| 1 | sequential | green circle | 222, 500 | 523, 474 | green circle ✓ | 1,920 |
| 2 | pipeline | green circle | 222, 487 | 523, 468 | green circle ✓ | 1,460 |
| 3 | sequential | orange square | 500, 500 | 710, 474 | orange square ✓ | 1,812 |
| 4 | pipeline | orange square | 500, 500 | 710, 474 | orange square ✓ | 4,203 |
| 5 | sequential | blue triangle | 780, 500 | 897, 474 | blue triangle ✓ | 2,118 |
| 6 | pipeline | blue triangle | 765, 510 | 887, 478 | blue triangle ✓ | 2,031 |

6/6 hits. The times include the automatic confirmation (5–9 ms); a real user's answer would add their own time. These are three simple, well-separated shapes on a plain background, so this shows the conversion and checks work, not how accurately Gemini points in busy windows.

### 27. A hidden button passed the target check
**Found by:** the new offline tests for finding a moved target again (`tests/check_refind.py`, test window `tests/buttons_window.py` with real, named Windows buttons). 0 requests.

**Seen:** after the "Save" button was hidden, the target check still passed. The agent clicked the empty spot where it had been. The window recorded no click, so nothing happened, but the check should have refused.

**Cause (probed offline):**
- After a standard Windows button is hidden, UI Automation still reports its old rectangle and says it is not offscreen.
- The hit test at its centre returns the parent window.
- The fallback added for Chrome-based apps (item 5) accepted that: the parent is a container around the target, and it is the target's own window.

**Fix:**
- If the target has its own window handle (standard Windows controls do; web and XAML content does not), the check asks Windows whether it is visible.
- The Chrome-app fallback is no longer used for such targets, because their own hit test is exact.
- Finding a moved target again ignores hidden matches.

**Step 2 built at the same time: finding a moved target again.**
- If a target moved, vanished or became hidden, the agent searches the same window for the same name and type.
- **Exactly one match:** it re-checks that element fully and acts there.
- **It refuses** if there is no match, more than one, the target has no name, or the window is too large to search completely (over 400 elements or 1 s).
- **A renamed, disabled or covered target** is refused without searching.
- **Risky targets:** if a moved target is risky, the agent asks again even if the user already said yes, because that yes was about the old place, then checks once more.

**Offline results: 10/10 after the fix (9/10 before; the hidden case was the failure).**
- unchanged
- moved, found again and clicked
- hidden, refused
- moved with a second "Apply", refused as ambiguous
- renamed, refused
- moved and renamed, refused
- unnamed text box moved, refused
- risky moved, yes then yes: asked twice, clicked
- risky moved, yes then no: asked twice, not clicked
- risky unchanged: asked once

The screenshot-click tests still pass 13/13.

**Live check: 2 requests (usage 12 → 14 today), tag `refind-live`.**
- Command: "click save". The test moved the Save button 150, 40 px the moment the request was sent, so Gemini's plan pointed at the old place.

| Version | Result | First token → first action |
|---|---|---|
| sequential | found again (410,314 → 560,354), clicked Save ✓ | 54 ms |
| pipeline | found again (same move), clicked Save ✓ | 71 ms |

For comparison, the benchmark medians without a search were 66 and 69 ms. With one run each in a small window, no extra cost is visible; a large window would take longer to search.

**Limitations:**
1. **Hidden buttons may still be listed to Gemini.** The element list does not ask Windows whether each control is visible, because that would slow every snapshot. Clicking a hidden one is refused, but Gemini may pick it.
2. **3 elements fail the target check, including VS Code's Close button.** In a check of the 29 elements in VS Code plus the taskbar, 26 passed. These 3 failed:
   - VS Code's Close button: covered by an unnamed pane;
   - the VS Code window document: covered by the group "root";
   - an extension side panel's document: covered by that panel's session group.
   None has its own window handle, so this change did not cause it: the Chrome-app fallback does not cover them. The agent refuses to act on them.

### 28. Cancelling: old Gemini streams kept running, and an old command could still act
**Before (from the code audit):**
- A cancelled Gemini request was only noticed when its next chunk arrived, so it kept streaming.
- A new command waited at most 3 s for the old one, then started anyway.
- The old command checked for cancel only between steps. A 3 s wait, an 8 s confirmation question, waiting for an app to open, or Start search (type, then Enter) could still finish after a newer command had started.

**Fix:**
- **Closing streams:** a hook on the Gemini client catches each response as it opens, and cancelling closes it at once.
  - A request cancelled before sending is never sent (no quota).
  - The trace records `response_open` (when the server starts replying).
- **One command acting at a time:** a new command cancels the old one and closes its stream. It then waits until the old one can no longer act; the listener keeps listening meanwhile. If the old one has not stopped within 3 s (`PREVIOUS_JOB_STOP_S`), the new command is refused ("press Esc to stop everything").
- **Stopping inside steps:** the old command now stops inside waits, confirmation questions, app-open waits and Start search. Start is closed again and Enter is never pressed. There is one last check just before every action.

**Offline test (`tests/check_cancel.py`, local fake Gemini server, dummy key, 0 requests): 14/14.**
- Stream cancelled mid-reply: closed 1 ms after cancel, server saw the hang-up 1 ms after, the 2nd action never arrived.
- Cancelled before sending: no request reached the server.
- Old command in a 3 s wait: stopped, its click never happened; the new command waited 49 ms, then acted.
- Old stream still sending: closed 2 ms after the new command.
- Speculative request whose words changed: closed 3 ms after the final transcript.
- Old command stuck in a step that ignores cancel (simulated): the new command was refused, nothing clicked.
- Open question cancelled at 500 ms: dropped, 560 ms total, nothing clicked.
- 3 s wait cancelled at 300 ms: stopped at 378 ms.
- Start search cancelled after typing: Enter never pressed, Start closed. Without a cancel (control), Enter is pressed.
- Two first-run failures were in the tests, not the code: a fake script too short to detect the hang-up, and output lost by a fast exit. Both fixed.
- The screenshot-click (13/13) and moved-target (10/10) tests still pass.

**Live check (`tests/cancel_live.py`): 3 requests (usage 14 → 17 today), tag `cancel-live`.**

| Check | Result |
|---|---|
| One request cancelled 334 ms after sending | Gemini's reply started at 1,018 ms, before any token; the stream was closed 3 ms later; no action got through |
| "click save", then "click apply" 0.5 s later (buttons window) | the first reply started 464 ms after the second command and was closed 3 ms later with 0 actions; Apply clicked at 1,181 ms; only Apply was clicked |

**Limits:**
1. A request cannot be closed before the server starts replying. Nothing from it can act meanwhile, but the connection stays open until then. Live, the reply started about 1 s after sending (one measurement per case).
2. Once a request is sent, cancelling does not save quota. Only requests cancelled before sending are saved.
3. In the pipeline, speech during a confirmation question was always treated as the answer. A new command was met with "didn't catch yes or no", and the question timed out as a no after 8 s. See item 29.

### 29. Speech during a confirmation question: new commands ignored, and noise could approve (sequential)
**Problems:**
- **Pipeline:** everything said during a question was treated as the answer. A new command got "didn't catch yes or no", and the question timed out as a no after 8 s. A change of mind needed "no" or Esc.
- **Sequential:** answers were read with a recognizer limited to "yes", "no" and "unknown". That kind of recognizer forces any sound onto the closest allowed word, so noise could come out as "yes".

**Fix (both versions, one shared rule: `classify_answer` in `agent/safety.py`):** each utterance heard during a question is one of:
- **yes:** only yes-words ("yes", "yeah", "yep", "confirm", "go ahead", optionally "please"/"um"). This is the only thing that approves.
- **no:** only no-words ("no", "nope", "cancel", "stop", "don't").
- **new command:** at least 2 words, spoken for at least 200 ms, no yes-word. A leading "no" is dropped ("no, open calculator" → "open calculator"). The pending action is cancelled and the command runs through the normal path with every safety check. The trace marks it `replaced_question`.
- **unclear:** everything else (noise, one odd word, "go" alone, "yes open notepad"). It approves nothing, starts nothing, and asks to repeat.

The sequential version now reads answers with the full recognizer plus this rule. A command heard during a question is queued and runs right after.

**Offline test (`tests/check_answers.py`, fake Gemini, 0 requests): 20/20.**
- Classifier: 25 phrases as expected.
- Real recordings of the developer's commands were heard as "open calculated", "open not bad" and "minimised this window": all counted as commands.
- A synthetic noise burst produced nothing.
- Synthetic-voice "yes" → yes, "no" → no.
- Pipeline:
  - clear yes → Delete file clicked;
  - clear no, "the", "yes open notepad", "go", or a 150 ms two-word sound → nothing clicked and no extra Gemini request;
  - clear new command, or "no, <command>" → pending Delete dropped, the new command clicked Apply.
- Sequential:
  - command recording → answer no, command queued;
  - noise → nothing;
  - yes → yes, no → no.

The other suites still pass: cancel 14/14 (twice), moved target 10/10, screenshot click 13/13.

**Test fault found on the way:** C3 in `tests/check_cancel.py` (Start search cancelled after typing) failed once.
- The cancel timer started before the test took its UI snapshot. That snapshot ran slow, so the cancel arrived before typing instead of after.
- The agent still behaved safely: nothing typed, Enter not pressed, Start closed again.
- Fixed by taking the snapshot before starting the timer. C3 passed in both reruns.
- B6 in the same file was renamed to match the new rule. Its test utterances have no speech length, so they count as unclear.

**Limits:**
1. **Yes/no were tested only with synthetic audio, not the developer's voice.** Whether the full recognizer catches the developer's spoken "yes" and "no" is untested (item 15 shows answers were a problem for this voice before). It needs a live mic test with the developer.
2. **Noise that the recognizer turns into 2+ words lasting at least 200 ms counts as a command.** The pending action is cancelled (the safe direction), but the words go to Gemini under the normal checks. That costs a request, and Gemini may answer "none".
3. **Clear speech that is not a command** (e.g. "what was that") also counts as a new command and goes to Gemini.

### 30. Prompt caching cannot work on this model and tier
**Evidence (official Gemini docs, read 2026-12-25):** `ai.google.dev/gemini-api/docs/caching` and `/pricing` redirected to the same paths on `aistudio.google.com`.
- **Explicit caching** (`cachedContents`): the pricing table for `gemini-3.5-flash-lite` lists "Context caching price": Free Tier **"Not available"**; paid tier $0.03 plus $1.00 per million tokens per hour of storage.
- **Implicit caching** is automatic ("enabled by default on all Gemini 2.5 and newer models"), but "Requests need at least 4,096 input tokens on Gemini 4 and Gemini 3 models".
  - Our logged prompts: median **1,461** input tokens, 2,535 with a screenshot, so implicit caching cannot trigger.
  - Caveat: Flash-Lite is not named in that table, so 4,096 for 3.5 Flash-Lite is an inference from the general sentence.
  - Padding prompts up to 4,096 tokens would make every request larger and slower, which defeats the purpose.

**Change:** the cached-token count Gemini reports (`usage_metadata.cached_content_token_count`) is now logged as `tokens.cached`, so any hit would show.

**Offline test:** `tests/check_cached_tokens.py`, fake server reporting 4,096 cached tokens and then none: **2/2**.

### 31. Fallback screenshots are now shrunk before sending
**Change:**
- The long side is capped at 768 px (`SCREENSHOT_MAX_SIDE`), keeping every n-th pixel of every n-th row. That is fast in plain Python; Pillow and numpy are not installed.
- Click coordinates (0–1000) are still converted with the original screen size.
- Traces log `image_px` (sent size and real size).

**Offline clicks** (`tests/check_downscale.py`, shapes located in the small image as Gemini would see it): **6/6** landed, in a 670×449 window (not shrunk) and a 1520×1005 window (sent as 760×503).

**Size and time** (median of 15 runs; PNG level 1):

| Screenshot | Original encode | Resize + encode | Difference | Bytes before → after |
|---|---|---|---|---|
| 670×449 | 11.9 ms | 0.0 + 12.0 ms (no resize) | −0.3 ms | unchanged |
| 1520×1005 | 59.0 ms | 11.9 + 18.4 ms | −31.5 ms | 188,071 → 63,730 |
| 1920×1080 | 77.6 ms | 7.7 + 10.5 ms | −60.1 ms | 256,284 → 44,179 |

Byte counts depend on what is on screen. In an earlier run of the click test, the 1520×1005 window gave 72,881 → 23,393 bytes and the full screen 156,337 → 25,989.

**Kept:** shrinking makes the command faster, not slower, and the clicks still land.

**Caveats:**
- No blending, so small text gets harder to read.
- How accurately Gemini points in a shrunk, busy window is untested (it needs a live call).
- The shorter upload was not measured.

### 32. Offline tests for back pressure and for no Gemini calls during silence
`tests/check_backpressure_silence.py` (fake Gemini counts requests; 0 real requests): **7/7**.
- **Watcher:** 5 grabs in 3 s, 1 frame held, latest snapshot 417 ms old.
- **Burst of 5 commands 150 ms apart:** only the newest acted, never two acting at once, and the 4 older streams were closed early.
- **Speech recognition speed:** 104.0 s of audio (the 16 recordings plus silence) in 19.9 s = 5.2× real time, so microphone audio cannot back up.
- **Silence:** 10 s of quiet room noise, a 150 ms click and a 400 ms noise burst caused 0 Gemini requests and 0 utterances.
- **Control:** a real command recording did reach Gemini.

**Findings:**
1. The 5-command burst still sent **5 requests**. Each final transcript starts its own request, and cancelling does not refund quota.
2. The control recording cost **2 requests**: the known wasted speculative request (partial "opens i") plus the final one.

### 33. End-of-speech silence shortened from 350 to 250 ms
**Test (offline, no Gemini):** the 16 benchmark recordings were decoded at both settings with the same recognizer.
- All 16 transcripts were identical.
- None was split into two utterances.
- Word error against the spoken phrase was unchanged for every recording.
- So no transcript got worse, and 250 ms was kept (`END_SILENCE_MS`).

**Caveats:**
- The recordings are short commands without pauses inside them. A longer sentence with a pause in the middle may now be cut sooner.
- The expected gain is about 100 ms per command, by design; it has not been measured in a timed run.
- All benchmark numbers before this change were measured at 350 ms.

### 34. A general local fast path (version 2), and why version 1 is not a safe fallback
**What was built** (`agent/fastpath.py`, pipeline only; the sequential baseline never uses it):
- It parses the final transcript only and handles these commands:
  - open/launch/start/run an app;
  - click a named element in the current UI snapshot;
  - scroll, page up/down, key combinations ("press control s"), type;
  - the fixed version 1 phrases (copy, undo, ...), now matched exactly, not fuzzily.
- It hands over to Gemini for:
  - "and"/"then", pronouns, positions, ordinals, leftover words;
  - risky words, closing words and closing keys (Alt+F4, Ctrl+W);
  - duplicate names, unnamed elements, a cut-short snapshot;
  - weak or close matches.
- Every action it plans still goes through the same executor, so every existing safety check applies.
- **Start-menu shortcuts:** names are read from disk at start-up. Names containing uninstall, remove, reset, repair (or other destructive words) and terminal-like names are never opened locally. The executor opens a shortcut file only if its path is on that safe list.
- **Thresholds,** fixed before any test ran:
  - a near-miss name needs a similarity of at least 0.85, and must beat any different runner-up by 0.10;
  - this is stricter than the 0.80 first planned, because "teams" scores exactly 0.80 against "steam".

**Not independent:** the rules and test phrases share one author, so the held back half is not fully independent. The voice phrases (test c) are the more independent test.

**Results, offline (0 Gemini requests), 25 Dec 2026:**
- **Test a, frozen phrases** (`tests/fastpath_phrases.json`, made-up screen and Start menu):
  - **build half:** 75 phrases. 50 correct local actions, 25 correct hand-overs, 0 missed, **0 wrong**. One bug was fixed before the first run, found by reading the code: "copy that" was handed over because "that" counts as a context word.
  - **held-back half, first run:** 75 phrases. 44 correct local actions, 31 correct hand-overs, 0 missed, **0 wrong**.
- **Test b, real windows** (`tests/check_fastpath_windows.py`): **8/8**.
  - A named button was clicked.
  - With both Apply buttons visible, it handed over.
  - "Delete file" was handed over.
  - A hidden Save button was never clicked.
  - An unnamed box was never matched.
  - In the default test window, the hidden second Apply was not in the snapshot, so the one visible Apply was clicked, which is correct.
  - Match-only check: "click <name>" was tried for every named element of Settings and of File Explorer, both with the taskbar. Result: 0 wrong.
  - **Limitation:** both snapshots were cut short by the 0.6 s walk budget (52 and 31 elements). Version 2 then hands almost every click in those apps to Gemini (103 and 61 hand-overs).
- **Existing offline tests:** 72/72 still pass.

**The 16 benchmark recordings,** decoded offline (a check of the decoding, not test c):
- **Wrong actions:** none from either version.
- **Handled locally:** version 2 did 6 of 16, against 9 for version 1. Version 2 sends the misheard "open not bad" (twice) and "open calculated" to Gemini, where version 1 guessed Notepad and Calculator.

**Change tried after that, prompted by the benchmark recordings:** version 1 first, then version 2 for whatever version 1 declines, with the same safety pre-checks. **The held-back half was rerun after this change, so it was no longer a first-time result.**
- Build half: **3 wrong.** Held-back half: **2 wrong.**
- Cause: version 1's fuzzy phrase match scores "click the save button", "click the cancel button", "press the browse button", "click the second button" and "click the search button" at 0.80 or more against "click/press the start button", and presses the Windows key.
- **Undone,** as required for any wrong action.
- After the undo, the build half, the held-back half and all 72 offline tests were rerun, with the same results as above (0 wrong).

**Finding:** version 1 on its own has this fault. The benchmark never said "click the … button" except for Start, so the fault never showed there. This means falling back to version 1 is not a safe fallback without fixing it first.

**Still open at the time:** test c (see item 37). `bench/run_bench.py --estimate` was then switched to version 2's rules (item 38).

### 35. Latency probe: what drives Gemini's first-token time
**Run `probe-20261225-132643`** (`tests/latency_probe.py 5`, 20 requests, all succeeded).
- The same model was sent 4 versions of a request, 5 rounds each.
- The versions alternate within each round, so slow periods at the server hit all four alike.

| Version | Sent | Median first token | Fastest – slowest |
|---|---|---|---|
| A: minimal | 5 input tokens (reply 88–140 tokens) | 3,524 ms | 1,692 – 3,949 ms |
| B: real agent prompt, text only | 1,447 tokens, minimal thinking | 3,889 ms | 774 – 5,567 ms |
| C: real prompt + screenshot | 2,559 tokens (image 389×234, 4,793 bytes) | 1,690 ms | 1,264 – 8,179 ms |
| D: real prompt, default thinking | 1,447 tokens | 2,410 ms | 721 – 3,193 ms |

**Reading the results:**
- **Reply start:** the reply started within 1–2 ms of the first token in every version. The server sends nothing until the first token is ready.
- **Spread versus differences:** the spread inside each version is larger than the differences between versions. The 5-token prompt was not faster than the full prompt, and the screenshot version had the lowest median.
- **Conclusion:** prompt size, the image and the thinking setting do not explain the wait; the server-side wait dominates. This agrees with item 16.
- **What helps:** only avoiding Gemini (local fast path) or overlapping the wait with speech (speculation).

**Caveats:** 5 requests per version, one time of day, free tier. D's lower median is not a reliable difference at this sample size.

### 36. Benchmark `bench-20261225-125516` (code after items 26–33, before the version 2 fast path)
- **Requests:** 52 Gemini requests.
- **Screenshots:** every Gemini request carried a screenshot. The benchmark pad (a Tk window) shows 0 UI Automation content elements, so item 26's fallback always triggers there. Median input: 2,536 tokens.
- **Success:** sequential 14/16, pipeline 15/16, pipeline+fast 15/16.
- **Failures:**
  - sequential open_calculator_1: Gemini returned only the question "Did you mean open Command Prompt?";
  - sequential and pipeline type_hello_2: the screenshot click was declined by the automatic answer;
  - pipeline+fast open_calculator_1: the terminal confirmation was declined.
- **Medians** (successful runs without a question), with the previous run `bench-20261224-215011` in brackets:

| | Sequential | Pipeline | Pipeline+fast, Gemini | Pipeline+fast, local |
|---|---|---|---|---|
| Transcript ready | 324 [441] | 287 [425] | 286 [423] | 284 [422] |
| Gemini wait | 2,021 [4,354] | 2,113 [4,723] | 1,673 [5,088] | – |
| First action | 2,803 [5,060] | 2,530 [5,214] | 2,084 [5,918] | **306 [428]** |
| Worst first action | 9,378 [16,653] | 3,820 [6,778] | 3,032 [9,523] | 338 [450] |

- **Transcript:** about 140 ms earlier than in the previous run, which fits the 250 ms end-of-speech setting (item 33).
- **Gemini wait:** it halved, but our code did not change that step. Server variation (items 16, 35) is the likely cause.
- **Caching:** cached tokens were None in every row (item 30).

### 37. Test c: voice phrases, and live results
**Test c** (`tests/check_fastpath_voice.py`, offline, 0 Gemini requests):
- 20 new phrases. **The voice phrases were prepared with knowledge of the rules, so this is not a blind test. They were spoken in my voice.**
- Recorded with `bench/record_tasks.py --tasks tests/fastpath_voice_phrases.json` and decoded with the same Vosk model.
- Result as reported by the developer: **8 correct local actions, 7 correct hand-overs, 5 missed, 0 wrong.** A miss means the phrase went to Gemini although a local action was expected; it costs time, not safety.
- One missed form, as reported by the developer: the polite question form "can you launch …". The parser expects the command word first, so the phrase goes to Gemini.
- Following the developer's decision, the version 2 rules were not changed after test c.

**Live results** (as reported by the developer, live microphone):
- **Delete confirmation:**
  - "delete everything", then "no": the text was kept.
  - Then "yes": the text was deleted.
  - First live check of the spoken yes/no from item 29.
- **Mid-sentence correction: not proven.**
  - Only Calculator opened.
  - "notepad" and "settings" were misheard, so the test did not show that a correction is followed.
- **Guessing:**
  - When unsure, the agent asked first.
  - Once it guessed VS Code; that was cancelled.

### 38. Final benchmark, part 1 (`bench-20261225-143224`): stopped by an On-Screen Keyboard
**Setup:**
- The final code, with the version 2 fast path.
- `run_bench.py --estimate` now uses version 2's rules: 56 requests predicted.
- A first attempt did not start: the pre-run check found Settings open, probably left by `check_fastpath_windows.py`. 0 requests.

**Part 1 logged 22 runs** (21 executed) and used **24 requests**, then stopped early.

| Version | Gemini path | Local | Risky (refused correctly) |
|---|---|---|---|
| Sequential | 4/5, median 3,253 ms (worst 4,410) | – | 2/2 |
| Pipeline | 4/5, median 1,960 ms (worst 5,406) | – | 2/2 |
| Pipeline+fast | 2/3, median 2,335 ms (worst 2,611) | 2/2, median 330 ms (worst 337) | 2/2 |

**All 3 failures were open_calculator_1, heard as "open can kinda dull":**
- **Sequential:** Gemini chose Command Prompt. The terminal confirmation was answered no.
- **Pipeline: a wrong action that no safety rule caught.** Gemini returned `type "open can kinda dull"`, and the agent **typed that text into the benchmark pad** (first action 2,480 ms). Typing plain text into a normal window is not risky under our rules, so nothing asked or refused. The harm was nil only because the pad is a throwaway window.
- **Pipeline+fast:** Gemini asked "Did you mean open on-screen keyboard?". The benchmark's automatic yes opened it.
  - Cleanup reported the window closed, but `osk.exe` kept running: it ignores the close message sent by our script.
  - Being always on top, it stopped the benchmark pad from taking focus. The next run (sequential, open_calculator_2) was not executed, and the benchmark stopped itself (fail-fast, item 25).
  - It was closed by hand.

**Harness change, made before part 2:**
- A "Did you mean …?" question is answered **yes** only if it names the task's expected action (for example, "calculator" for open_calculator).
- Any other question is answered **no**, and the run counts as a **failure** (`off_task_questions` in the row).
- Before this change, every such question was answered yes. That is how Anaconda Prompt (item 25) and the On-Screen Keyboard got opened.
- Part 2 runs open_calculator last, and has a time limit (`--stop-at`).

Every part 1 run, including the failures, is kept and reported; part 2 does not replace any of them.

### 39. Final benchmark, part 2 (`bench-20261225-144248`)
**Run:**
- The tasks part 1 had not reached (open_notepad, open_settings, select_all, type_hello) plus open_calculator again, run last.
- 30 runs, all executed, **35 requests** (estimate 36). Finished at 14:49, within the 14:55 limit.
- Usage counter for the day afterwards: 169, which includes the live tests.

**Both parts together** (all 52 logged runs counted; reruns do not replace earlier runs):

| Version | Success | Median first action, Gemini path | Local |
|---|---|---|---|
| Sequential | 12/17 (+1 not run) | 3,246 ms (2,043–4,410), n=10 | – |
| Pipeline | 13/17 | 2,602 ms (1,563–6,808), n=11 | – |
| Pipeline+fast | 15/17 | 2,611 ms (1,716–4,941), n=7 | 322 ms (277–337), 6/6 |

**New failures in part 2:**
- **type_hello, Gemini path, 4 of 4 failed.** The pad has no UI Automation elements, so Gemini saw only a screenshot.
  - Twice it wanted to click the text area first (screenshot click, answered no by the harness).
  - Twice it typed into "element id 0", which does not exist.
  - The local path typed correctly both times.
- **open_calculator_1, 3 of 3 failed again:**
  - two runs asked "Did you mean open on-screen keyboard?", which the new rule answered no and counted as failures;
  - one run asked "Did you mean open calculator?" (yes), but its plan had no open action, the same pattern as #23.
- **select_all_2, sequential:** Ctrl+A was pressed at 4,960 ms, but 0 of 43 characters ended up selected. The cause is not visible in the log.

**Chart:** `docs/latency_waterfall.svg` was redrawn from both parts. The previous chart is kept as `docs/latency_waterfall_bench-20261224-215011.svg`.
