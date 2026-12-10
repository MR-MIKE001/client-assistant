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
| D36 | E2E | An open action from the model runs only if the request names its site, app or folder (`quick.grounded`); otherwise it is `unknown` | Answers O7 without a read-back on every request: a vague request opened gov.ng from the prompt examples. |
| D37 | E2E | Model timeout raised from 8 s to 12 s | Replies take 1.4–6 s on 2 cores. Under load (after a long test run) they passed 8 s, and every request then became "did not understand", including refusals. |
| D38 | E2E | Model answers containing template text (`[...]`, `{...}`, `<...>`) become `unknown`; more date and time phrasings are answered from the clock | "What is the date today" reached the model and was answered "Today's date is [insert current date]". |
| D39 | E2E | While the model is loading, a request the simple rules cannot handle gets "still starting up" instead of "did not understand" | Loading takes 15–25 s; typed requests in that window were silently misunderstood. |
| D40 | E2E | An open action whose request also names a reserved action ("open notepad; del C:\*") still runs, and the reply says the rest was not done; an `http://` request says the https address was used | The person hears what did and did not happen. |
| D41 | E2E | App icon: white speech bubble with three sound bars on a teal (#0B5566) tile, drawn in code (`ui/icon.py`, `packaging/make_icon.py`) and used by the exe, installer, shortcut and window | The build showed PyInstaller's default Python icon. About 8:1 contrast, readable at 16 px; the tray keeps its state shapes (E5). |
| D42 | 7 | Any app in Windows' own app list (`Get-StartApps`, Store apps included) may be opened, launched as `explorer.exe shell:AppsFolder\<AppID>`; a caregiver-editable `installed_apps.blocked` list refuses shells, registry and admin tools, installers and uninstallers, and remote-control tools | Client asked for "all the apps on the system". App IDs are checked against a strict pattern; a blocked name wins over an allowed one. |
| D43 | 7 | A misheard app, folder, website or document is offered back: "did you mean: open the app Calculator?" It runs only on yes | Mispronounced names were refused outright. A target the request never mentioned is still dropped (D36). |
| D44 | 7 | The client's name and the assistant's name can be set by voice ("call me Bisi", "your name is Jarvis") or in Settings, and are saved to the user profile | Client request. The names are spoken and shown only; they change no safety rule. |
| D45 | 7 | Wake by name: while idle, speech is transcribed and checked for the assistant's name at the start. **Changes D24**: the microphone is open while idle when this is on | No licensed wake model exists (O5). Nothing is kept or logged unless the name is heard. Costs CPU, and TV speech that says the name can wake it. Off in Settings. |
| D46 | 7 | After a spoken request is answered, the assistant listens once more for `follow_up_s` (8 s) without the name; silence or "thanks" ends it | Client found it "went to sleep" after one reply. |
| D47 | 7 | `websites.allow_any`: any https website may be opened, except `blocked_domains`. Address checks stay: https only, no credentials, port 443, no IP addresses or local names. An app name that is a well-known site ("open youtube") is offered as the website; unknown names are never guessed as `<name>.com` | Client asked to "load any web site". A guessed domain could be a look-alike, so a site not said in full is asked about first (D43). |
| D48 | 7 | `open_file`: a document in an approved folder (3 levels deep) is opened in its own program to read or edit ("edit my shopping list"). Only listed document types; programs, scripts, shortcuts and macro documents (`NEVER_OPEN`) can never be listed or opened. The newest match wins | Client asked to edit files. The assistant itself still never writes, moves or deletes a file; editing and saving happen in Word or Notepad as usual. |
| D49 | 7 | Every result says what was done: "Done. I have opened Paint." | Client wants to hear that the action happened. |
| D50 | 7 | The window fits the screen's work area, is centred, and scrolls (the focused control is scrolled into view); the name fields come first in Settings | On a 672 px-high work area the 780 px window hid the name fields and "Save names" below the screen edge. |
| D51 | 7 | **Replaces D30.** The close button and Alt+F4 end the program, like Quit in the tray. Minimise keeps it running | Client expected the close button to close the program; a hidden window that keeps listening was surprising. |
| D52 | 7 | `create_folder`, `create_file` and `add_text`: a new folder, a new plain-text file (with the person's words, then opened to keep editing), or one line added to the end of a .txt, .md or .csv file. All inside approved folders, switched on by `files.create` / `files.add_text`, and **always read back and confirmed (fixed in code)**. Nothing is ever replaced (`mkdir`, open mode "x" and "a" only), no text is removed, no control characters or line breaks are written, and only words the person said are written (`keep_said_words`, then grounding) | Client asked to create folders and create and edit files. Delete, move, rename and overwrite stay reserved and refused. |
| D53 | 7 | Spoken yes/no: after the question, a 0.35 s gap, the microphone queue is cleared, and the listening tone plays; the answer is transcribed with a yes/no hint (not the names hint). `classify_answer` accepts natural replies ("Yes, please do.", "Okay.") but any refusal word means no and a mix of yes and no is unclear; an unclear answer is asked again | Client said it only offered buttons. With no tone, a strict exact-phrase match and the names hint, spoken answers were missed. |
| D54 | 7 | Short names (5 letters or fewer) also wake on a sound-alike ("bot": "but", "bought", "boat"), but only alone or followed by a request word, so "But I think..." does not wake it. A short or one-sound name gets a spoken tip. "What is your name", "what is my name", "hello", "how are you" and "thank you" are answered from the messages file, never by the model | Client named the assistant "bot" and was not heard; "what is your name" got the status reply. The name stays required (client's choice) so the TV and other people are ignored. |
| D55 | 7 | After the "speak now" tone, wait 0.3 s and clear the microphone queue before listening (requests and yes/no answers). Greetings and name questions that include the name ("hi bot", "bot, how are you") are answered as small talk | The laptop microphone picked up the tone and took it as the start of speech; anyone who paused after the tone got "I did not hear anything", so after its name it seemed deaf until Speak was pressed. |
| D56 | 7 | `read_file` reads a .txt, .md, .csv, .docx, .odt or .rtf document aloud, about 900 characters at a time at sentence ends; "read more" goes on. The text is taken by the assistant itself (zip XML and RTF parsing, no Office, no macros), files over 20 MB are refused, and nothing is written. PDF and old .doc files are opened, not read. Pictures (Pictures folder, image types) and songs and videos (Music, Videos, media types) open in their usual program via `open_file`; "play X by Y" falls back to "X" when nothing matches | Client asked it to read documents, play songs and open pictures. Reading changes no file, so it is not confirmed; it is rate limited like opening. |
| D57 | 7 | Speech starts only when two of three 80 ms frames are loud, so one click or a late echo of the tone is not an utterance. If a capture gives no words, listening goes on until the wait time is up, and the room's noise level is kept between captures (capped). "The first / latest / last / newest image, video or song" opens the newest of that kind ("oldest" the oldest), optionally matching other words said; its name is spoken | On the client's laptop the tone reached the microphone after the queue was cleared; that blip plus 0.8 s of quiet ended the capture before the person spoke, giving "I did not hear anything". "Open the first image in my system" was searched as a file called "first image". "First" is taken as newest, like the top of a phone gallery. |
| D58 | 7 | New window look: a teal header (icon, title, status with a coloured light), and white rounded cards for Ask, Conversation and Settings on a light grey page; Speak is the one coloured button; names, check boxes and speech settings sit in two columns. Still native controls only; each label is created just before its control so Windows uses it as the accessible name; decoration never takes focus and the light repeats what the status text says. Every text colour meets 4.5:1 (7:1 in high contrast). When Windows' own high contrast mode is on, its colours are used instead | Client asked for a better-looking window. |
| D59 | 7 | While the assistant talks (and the microphone is open), short utterances are checked for a stop phrase ("stop", "be quiet", "enough", "wait", with or without the name) or the name alone. It then stops talking at once (`interrupt`, not the kill switch) and listens with the tone. Words it is saying itself ("..., or stop.") count only with the name, so its own echo never stops it. The conversation is a read-only text box that wraps, not a list box | Client wanted to stop it mid-answer and be heard. A list box cannot wrap, so long replies ran past the window's edge. |
| D60 | 7 | "I said yes" counts as yes. A yes that comes within 30 s after a question timed out asks the same question again; the request is never done on the late answer alone | The client answered, the answer was not heard, the question timed out, and "I said yes." was then taken as a new request (the status reply). |

## Open questions

| # | Question |
|---|---|
| O1 | A person who cannot use their hands cannot resume after "pause" or "stop" by voice (D10). Should the wake phrase stay active while paused, accepting only "resume"? That means the microphone stays open while paused. |
| O2 | The example greeting said "Good morning" at any hour; it now says "Hello". Should it follow the time of day (see IDEAS.md)? |
| O3 | Memory is about 2.1 GB in total (target under 1 GB). Accept, or trade accuracy for a smaller model? |
| O4 | Stop by voice takes about 3.6 s on this laptop (target 1 s), because the word must be transcribed first. Hotkey and tray meet the target. Accept, or add a dedicated "stop" keyword model (needs a licensed model, like the wake phrase)? |
| O5 | Who supplies a licensed "hey assistant" wake model (and the two feature models)? |
| O6 | The open-folder response is about 3.6 s after end of speech on 2 cores (target 3 s). Lower `silence_timeout_s` from 1.2 to 0.8? Slow speakers may then be cut off. |
| O7 | A vague request ("Erm, that one, you know now") produced open_url gov.ng. Should typed or voice requests that open websites always be read back first? Partly answered by D36: the target must now be named in the request. |
| O8 | Q2 (first user group), Q6 (who approves consent and data handling), Q7 (signing certificate) and Q8 (budget) are still open. CONSENT.md is a draft awaiting legal review. |
| O9 | Not verified here: NVDA session with the monitor off; a real microphone round trip with a person; install and uninstall on a clean Windows 11 VM. See docs/ACCESSIBILITY.md and the Phase 6 report. |
