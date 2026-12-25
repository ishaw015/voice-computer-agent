# Voice-controlled computer-use agent (Windows 11)

Say a command ("open notepad", "click the save button", "type hello world") and the agent does it on your screen.

**Built with:**
- **Hearing:** Vosk speech recognition, offline.
- **Seeing:** Windows UI Automation, with a screenshot only when needed.
- **Planning:** Gemini 3.5 Flash-Lite (free tier, streaming, minimal thinking).
- **Acting:** pyautogui, after checking every target first.

There are two versions, benchmarked on the same recordings:

| Version | What it does |
|---|---|
| `agent.sequential` | Baseline: listen → read the screen → ask Gemini → act, one step after another. |
| `agent.pipeline` | Concurrent: the screen is watched, speech is heard, Gemini is asked and actions run at the same time. It keeps only the latest frame, cancels outdated requests, can start a request at a pause in speech, and has a local fast path that skips Gemini for simple commands. |

- **Results:** [BENCHMARKS.md](BENCHMARKS.md).
- **Design:** [ARCHITECTURE.md](ARCHITECTURE.md).
- **Problems met along the way:** [CHALLENGES_LOG.md](CHALLENGES_LOG.md) (also as `CHALLENGES.docx`).

## Safety

- **Esc stops everything,** at any time.
- **Questions before risky actions:** delete, send, erasing text, opening or typing into a terminal, and Enter in chat or email windows all ask first. Only a clear spoken "yes" approves; noise or unclear speech approves nothing.
- **Enter:** it is never pressed unless you say the word "enter".
- **Target check before every click:** the target must be unchanged, visible and not covered. A moved target is found again only if exactly one element has its name.
- **Screenshot clicks** (for things with no accessible name) always ask first. They are refused if the window changed, moved or is no longer in front.
- **The local fast path** never opens Start-menu shortcuts whose names contain uninstall, remove, reset or repair. It hands anything unclear to Gemini.

## Requirements

- Windows 11, Python 3.12 (tested with 3.12.10), a microphone.
- A Gemini API key (free tier works): <https://aistudio.google.com/apikey>.
- About 40 MB for the Vosk model.

## Setup

PowerShell, in the project folder:

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
```

**Speech model.** Download `vosk-model-small-en-us-0.15.zip` from <https://alphacephei.com/vosk/models> and unzip it so that this folder exists:

```
models\vosk-model-small-en-us-0.15\
```

**API key.** Set it for your user account, then **restart the terminal (or VS Code)** so it is picked up:

```powershell
setx GEMINI_API_KEY "your-key-here"
```

Never commit the key. `.gitignore` already excludes `.env` files, keys, voice recordings, screenshots, `.venv` and `models`.

## Run

```powershell
.venv\Scripts\python -m agent.sequential --mic-test   # check the mic: transcripts only, no Gemini, no actions
.venv\Scripts\python -m agent.pipeline                # the concurrent agent (speak commands)
.venv\Scripts\python -m agent.sequential              # the baseline
```

Useful options (both versions):
- `--text "open notepad"` runs one typed command.
- `--wav file.wav` plays a recording instead of the microphone.
- `--tag name` labels the results.

The pipeline also has `--no-fast-path`, which always asks Gemini.

Every command is logged with its timings to `bench/results/`. The number of Gemini requests per day is counted in `bench/results/usage.json`.

## Benchmark

```powershell
.venv\Scripts\python bench\record_tasks.py           # record the 8 benchmark commands, 2 takes each (your voice)
.venv\Scripts\python bench\run_bench.py --estimate   # exact Gemini request count; no API calls
.venv\Scripts\python bench\run_bench.py              # full run: 16 recordings x 3 versions
```

**Before a full run:**
- close Notepad, Calculator and Settings;
- keep the Start button uncovered;
- don't touch the mouse or keyboard.

**How the benchmark stays safe:**
- Text tasks run only in a "Benchmark pad" window that the benchmark creates.
- Every risky confirmation is answered **no** automatically.
- - A "Did you mean …?" question about the task's expected action is answered **yes**. Any other is answered **no** and counted as a failure.

## Tests

The offline tests make no Gemini requests; a dummy key is enough:

```powershell
$env:GEMINI_API_KEY = "offline-test-key"
.venv\Scripts\python tests\check_answers.py
.venv\Scripts\python tests\check_backpressure_silence.py
.venv\Scripts\python tests\check_cancel.py
.venv\Scripts\python tests\check_refind.py              # opens a small test window and clicks inside it
.venv\Scripts\python tests\check_screenshot_click.py    # opens a small test window and clicks inside it
.venv\Scripts\python tests\check_downscale.py
.venv\Scripts\python tests\check_cached_tokens.py
.venv\Scripts\python tests\check_fastpath_phrases.py dev     # and: held
.venv\Scripts\python tests\check_fastpath_windows.py    # opens Settings and File Explorer; clicks only in its test window
```

**About the test scripts:**
- `check_answers.py` has 4 more tests that run only when given two WAV files of a spoken "yes" and "no".
- `tests\check_fastpath_voice.py` checks your own recorded phrases (see the instructions at the top of the script).
- Scripts named `*_live.py` and `latency_probe.py` **do** use Gemini requests; each states how many.

## Project layout

```
agent/        the agent (config, listener, watcher, uia, planner, executor, safety, fastpath,
              sequential, pipeline, timing)
bench/        recording, benchmark runner, task list, results (*.jsonl)
tests/        offline tests, test windows, a fake Gemini server, live checks
docs/         latency chart
```
