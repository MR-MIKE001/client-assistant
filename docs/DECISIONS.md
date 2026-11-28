# Decisions

## Answered by the owner

| Date | Question | Answer |
|---|---|---|
| 2026-11-28 | "Delete my Downloads": sections 4.2, 9.1 and 10.1 say refuse, the Phase 4 test says confirm | Always refuse. No delete code exists. The confirmation flow is tested with a harmless action marked risky. |
| 2026-11-28 | Q5 approved websites and apps | The brief's defaults, with the placeholder bank commented out. |
| 2026-11-28 | Do allowlisted domains include subdomains? | Opt-in per entry: `example.com` is exact, `*.example.com` is subdomains. |
| 2026-11-28 | Q1 deadline | No date given. The owner asked for all phases to be finished. |
| 2026-11-28 | Piper is GPL-3.0 | Run it as a separate helper process (`piper-helper/`). The app never imports it. |
| 2026-11-28 | openWakeWord pretrained models are non-commercial | Build and test wake support with "hey jarvis" on the development PC only. Ship nothing non-commercial; wake stays off until a licensed model is supplied. |
| 2026-11-28 | Q3 languages | English only (with Nigerian English phrasings). |
| 2026-11-28 | Q4 hardware | Like the development PC or weaker (2 cores, 8 GB). |

## Made without asking, for the owner to review

| # | Phase | Decision | Why |
|---|---|---|---|
| D1 | 1 | `websites.enabled: false` denies every website | Section 10.1 could also mean "allow every site". Failing closed is the safe reading. |
| D2 | 1 | Executable and folder paths must be absolute; `calc.exe` became `C:/Windows/System32/calc.exe` | A bare name is searched for on PATH, so another program could take its place. |
| D3 | 1 | The reserved actions are intents the model can produce, with no handler | They must be recognised to be refused clearly (9.1), but 9.2 left them out. |
| D4 | 1 | Added intents `pause` and `adjust_speech` | Needed by 5.1 and E4, but missing from 9.1. `adjust_speech` changes only the assistant's own voice. |
| D5 | 1 | `reply` may be empty | Handlers produce the spoken result, so the model cannot claim success for something that failed. |
| D6 | 1 | The rate limit counts only open_folder, open_url and open_app | Stop, repeat and speech settings must always work. |
| D7 | 1 | If a folder is not in the root the model chose, the other approved roots are tried | "Open my Invoices folder" names no root. Every candidate gets the same checks. |
| D8 | 1 | Only comfort settings can be changed at runtime (speech, theme, wake on or off, start with login) | Safety, confirmation and audit settings cannot be weakened from user files or by voice. |
| D9 | 1 | Stop, pause, repeat, speech settings, time and date are matched as fixed phrases before the model | 10.4 requires stop outside the model, and a model cannot know the time. |
| D10 | 1 | While paused or stopped the microphone is closed, so resuming needs the hotkey, tray, window or typing | "Not listening" must be true (P3, P4). See open question O1. |
| D11 | 1 | Saying "Stopped." after a stop | E2: a blind user needs to know the stop worked. |
| D12 | 1 | Extra files: `platform_adapter.py`, `brain/quick.py`, `config/messages.en-GB.yaml`, `tests/test_app.py`, this file | Required by 4.2, 10.4, 13 and 15, but missing from the section 7 layout. |
| D13 | 1 | Python 3.12 | Every dependency has a Windows wheel for it. |
| D14 | 2 | Qwen2.5 1.5B Q4_K_M kept; 0.5B rejected | 1.5B scores 39/40, 0.5B scores 27/40 (docs/PERFORMANCE.md). |
| D15 | 2 | llama.cpp runtime from the official `b12651` release, not the DLLs in the llama-cpp-python wheel | The wheel's DLLs crash with an illegal instruction on the i5-6200U. The release picks CPU code at runtime. `ggml-rpc.dll` (network backend) is not extracted. |
| D16 | 2 | `n_threads: 0` means one per physical core | 4 threads on 2 cores was no faster and caused a timeout. |
| D17 | 2 | The grammar does not ask the model for `reply` | Fewer tokens, so faster. The reply always comes from the handler. |
| D18 | 3 | The language model runs in its own process | llama.cpp (LLVM OpenMP) and CTranslate2 (Intel OpenMP) abort when loaded together. |
| D19 | 3 | Plain commands naming an approved app or root ("open notepad") skip the model | Saves about 3.5 s per request on 2 cores. Everything else goes to the model. |
| D20 | 3 | Whisper `base`, not `small`, by default | Q4 answer (low-end hardware). `small` is still available in `default.yaml`. |
| D21 | 3 | Whisper gets the approved names and the folder names inside each root as a hint | "Invoices" was heard as "Envases" without it. |
| D22 | 3 | Energy-based end-of-speech detection; 6 s to start speaking after the hotkey | Simple and fast on CPU. |
| D23 | 3 | Low-confidence threshold for read-back: 0.6 (`app.py` LOW_CONFIDENCE) | Synthetic clips scored 0.58 to 0.96. Needs tuning with real voices. |
| D24 | 3 | Microphone is open only when needed: wake phrase on, push-to-talk, or a pending question | With no wake model, nothing listens until the hotkey is pressed. |
| D25 | 3 | A short tone means "speak now" | Blind users need to know when to start talking. Can be turned off. |
| D26 | 3 | Hotkey library: `keyboard` (MIT), not `pynput` (LGPL-3.0) | Simpler licence. `suppress=False`, so screen reader keys still pass through. |
| D27 | 3 | Speech fixtures are synthetic (Piper) | No people to record. Real recordings are still needed. |
| D28 | 5 | Window toolkit: wxPython (native Win32 controls) | Screen readers read native controls. Tkinter is largely invisible to them. |
| D29 | 5 | Replies are not also sent to the screen reader; only the status line is a live region | Avoids every reply being heard twice (Piper and NVDA). |
| D30 | 5 | Closing the window hides it; the tray icon stays; Quit is in the tray | The assistant is never hidden while running (section 14). |
| D31 | 6 | Models live in `%PROGRAMDATA%\ClientAssistant\models` (users may write), downloaded and verified on first run, or copied from a `models` folder next to setup | One copy for all users. The install folder stays read-only. |
| D32 | 6 | Consent uses the installer's licence page (an "I accept" choice, not a tick box) and writes `consent.json`; the installed app refuses to start without it; silent installs are refused | Standard and accessible. Cannot be skipped. |
| D33 | 6 | Consent time is the installing computer's local time (Inno Setup has no UTC); the app's audit entry is UTC | Inno Setup limitation. |
| D34 | 6 | Start-with-login is a per-user `HKCU\...\Run` entry, set by the app on first start if the installer box was ticked | A user-session entry, not a service. Works with an admin install. |
| D35 | 6 | `CLIENT_ASSISTANT_MODELS` environment variable can point to another models folder | Testing, or a second drive. Files are still checked against the manifest. |

## Open questions

| # | Question |
|---|---|
| O1 | A person who cannot use their hands cannot resume after "pause" or "stop" by voice (D10). Should the wake phrase stay active while paused, accepting only "resume"? That means the microphone stays open while paused. |
| O2 | The example greeting says "Good morning" at any hour. Should it follow the time of day? |
| O3 | Memory is about 2.1 GB in total (target under 1 GB). Accept, or trade accuracy for a smaller model? |
| O4 | Stop by voice takes about 3.6 s on this laptop (target 1 s), because the word must be transcribed first. Hotkey and tray meet the target. Accept, or add a dedicated "stop" keyword model (needs a licensed model, like the wake phrase)? |
| O5 | Who supplies a licensed "hey assistant" wake model (and the two feature models)? |
| O6 | The open-folder response is about 3.6 s after end of speech on 2 cores (target 3 s). Lower `silence_timeout_s` from 1.2 to 0.8? Slow speakers may then be cut off. |
| O7 | A vague request ("Erm, that one, you know now") produced open_url gov.ng. Should typed or voice requests that open websites always be read back first? |
| O8 | Q2 (first user group), Q6 (who approves consent and data handling), Q7 (signing certificate) and Q8 (budget) are still open. CONSENT.md is a draft awaiting legal review. |
| O9 | Not verified here: NVDA session with the monitor off; a real microphone round trip with a person; install and uninstall on a clean Windows 11 VM. See docs/ACCESSIBILITY.md and the Phase 6 report. |
