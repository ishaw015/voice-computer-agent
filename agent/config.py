"""All tunable settings in one place."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RESULTS_DIR = ROOT / "bench" / "results"

# --- Gemini ---
MODEL = os.environ.get("AGENT_MODEL", "gemini-3.5-flash-lite")
THINKING_LEVEL = "minimal"
MAX_OUTPUT_TOKENS = 200
# Set above 0 to space out requests and protect the free-tier quota.
MIN_SECONDS_BETWEEN_REQUESTS = 0.0

# --- Speech (Vosk) ---
# US English, even though en-in scored slightly better on WER (0.30 vs 0.36, 16 recordings).
# en-in drops the FIRST WORD ("click", "type") even when decoding the whole file, and a lost
# verb cannot be recovered; en-us errors are sound-alikes the planner can correct.
VOSK_MODEL_NAME = os.environ.get("AGENT_VOSK_MODEL", "vosk-model-small-en-us-0.15")
VOSK_MODEL_PATH = ROOT / "models" / VOSK_MODEL_NAME
SAMPLE_RATE = 16000
CHUNK_MS = 50                # audio arrives in 50 ms pieces
MIC_WARMUP_MS = 1000         # the AMD mic sends near-silence for ~1 s after opening: discard it
NOISE_CALIBRATION_MS = 600   # room noise is measured for this long at start
NOISE_PERCENTILE = 0.8       # use a loud-ish noise level, not the median
NOISE_MULTIPLIER = 3.0       # speech = louder than 3x the room noise...
MIN_ENERGY = 250             # ...and never quieter than this
PRE_ROLL_MS = 300            # audio kept from just before speech starts
END_SILENCE_MS = 250         # this much silence means "finished speaking" (was 350: all 16 recordings gave identical transcripts at 250)
MIN_SPEECH_MS = 200          # shorter sounds are ignored (clicks, coughs)
MIN_ANSWER_MS = 80           # yes/no answers may be short; classify_answer rejects noise (a new command still needs MIN_SPEECH_MS)
MAX_UTTERANCE_S = 12
MIN_TRANSCRIPT_CHARS = 3     # shorter transcripts never reach Gemini

# --- Screen / UI Automation ---
MAX_UI_ELEMENTS = 80
MAX_NAME_CHARS = 60
UIA_MAX_DEPTH = 14
UIA_TIME_BUDGET_S = 0.6      # stop walking the window's UI tree after this
INCLUDE_TASKBAR = True
TASKBAR_TIME_BUDGET_S = 0.2
MIN_ELEMENTS_BEFORE_SCREENSHOT = 3   # fewer than this: send a screenshot too
SCREENSHOT_MAX_SIDE = 768    # fallback screenshots are shrunk so their long side is at most this
UIA_CALL_TIMEOUT_S = 2.0     # a target check that takes longer is treated as failed (refuse)
RECT_TOLERANCE_PX = 3       # target may move this much and still count as unchanged
PREVIOUS_JOB_STOP_S = 3.0   # a cancelled command must stop acting within this, or the new one is refused
REFIND_TIME_BUDGET_S = 1.0  # moved target: search its window this long for the same name + type
REFIND_MAX_ELEMENTS = 400   # ... and give up (refuse) if the window has more than this
PIXEL_DIFF_MAX = 12.0        # for click_xy: mean pixel change allowed (0-255)

# --- Concurrent pipeline ---
SPEC_SILENCE_MS = 150        # pause this long mid-utterance: start a speculative request
SPEC_MIN_WORDS = 2           # Vosk's partial lags ("open" for "open notepad"): don't speculate on 1 word
WATCH_ACTIVE_S = 3.0         # after speech starts, refresh screen + UI list quickly for this long
WATCH_FAST_S = 0.3           # refresh interval while active
WATCH_IDLE_S = 2.0           # refresh interval while idle (saves CPU)
SNAPSHOT_MAX_AGE_S = 2.0     # older than this (or another window in front): refresh before planning
FAST_PATH_PHRASE_MIN = 0.80  # fuzzy match needed for a fixed command phrase ("select all")
FAST_PATH_APP_MIN = 0.75     # fuzzy match needed for an app name after "open"
FAST_PATH_MARGIN = 0.10      # best match must beat a different runner-up by this much

# --- Actions ---
START_MENU_WAIT_S = 0.4
SEARCH_RESULTS_WAIT_S = 0.8
APP_OPEN_TIMEOUT_S = 5.0

# --- Safety ---
CONFIRM_TIMEOUT_S = 8.0
HARD_STOP_S = 1.5            # after Esc, force exit if not stopped by then
RISKY_WORDS = (r"\b(delete|deleting|deleted|remove|erase|trash|discard|wipe|"
               r"send|sending|submit|post|reply|forward|publish|purchase|buy)\b")
RISKY_KEYS = {"delete", "shift+delete", "ctrl+enter", "ctrl+d", "alt+s",
              "backspace", "ctrl+backspace", "ctrl+x"}  # erasing or cutting text is deleting

# Enter is pressed ONLY if the spoken instruction contains the word "enter".
EXPLICIT_ENTER = r"\benter\b"
# Typing or pressing keys in these needs confirmation (text there can run as a command).
TERMINAL_PROCESSES = {"powershell.exe", "pwsh.exe", "cmd.exe", "windowsterminal.exe", "openconsole.exe",
                      "conhost.exe", "wsl.exe", "bash.exe", "mintty.exe", "wezterm-gui.exe",
                      "alacritty.exe", "putty.exe", "kitty.exe"}
# (python.exe is not listed: a Python console's window belongs to conhost / Windows Terminal,
#  which are listed; python.exe itself only owns GUI windows such as the benchmark pad.)
TERMINAL_WORDS = r"\b(terminal|powershell|pwsh|command prompt|cmd|bash|wsl|console)\b"
# Opening one of these is risky (a terminal runs whatever is typed next): needs confirmation.
TERMINAL_APP_WORDS = r"\b(terminal|powershell|pwsh|prompt|cmd|bash|wsl|console|shell|python)\b"
# In these, Enter means "send" and needs confirmation.
CHAT_PROCESSES = {"outlook.exe", "olk.exe", "thunderbird.exe", "slack.exe", "teams.exe", "ms-teams.exe",
                  "discord.exe", "whatsapp.exe", "telegram.exe", "signal.exe", "zoom.exe", "skype.exe"}
CHAT_WORDS = (r"\b(message|messages|chat|reply|compose|inbox|mail|gmail|outlook|whatsapp|slack|"
              r"teams|discord|telegram|messenger|comment|send)\b")
START_PROCESSES = {"searchhost.exe", "startmenuexperiencehost.exe", "searchapp.exe"}
# Apps launched directly (no typing into Start search). Name as the planner/fast path gives it.
LAUNCH = {
    "notepad": "notepad.exe", "calculator": "calc.exe", "calc": "calc.exe", "paint": "mspaint.exe",
    "settings": "ms-settings:", "file explorer": "explorer.exe", "explorer": "explorer.exe",
    "task manager": "taskmgr.exe", "command prompt": "cmd.exe", "terminal": "wt.exe",
    "microsoft edge": "microsoft-edge:", "edge": "microsoft-edge:", "google chrome": "chrome.exe",
    "chrome": "chrome.exe", "word": "winword.exe", "excel": "excel.exe", "clock": "ms-clock:",
    "photos": "ms-photos:", "camera": "microsoft.windows.camera:", "control panel": "control.exe",
}
