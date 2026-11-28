# Decisions

## Answered by the owner

| Date | Question | Answer |
|---|---|---|
| 2026-11-28 | "Delete my Downloads": sections 4.2, 9.1 and 10.1 say refuse, the Phase 4 test says confirm | Always refuse. No delete code exists. The confirmation flow is tested with a harmless action marked risky. |
| 2026-11-28 | Q5 approved websites and apps | The brief's defaults, with the placeholder bank commented out. |
| 2026-11-28 | Do allowlisted domains include subdomains? | Opt-in per entry: `example.com` is exact, `*.example.com` is subdomains. |
| 2026-11-28 | Q1 deadline | No date given. The owner asked for all phases to be finished. |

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

## Open questions

| # | Question |
|---|---|
| O1 | A person who cannot use their hands cannot resume after "pause" or "stop" by voice (D10). Should the wake phrase stay active while paused, accepting only "resume"? That means the microphone stays open while paused. |
| O2 | The example greeting says "Good morning" at any hour. Should it follow the time of day? |
