# Accessibility

## Automated results (2026-11-28, `tests/test_ui.py`, all passing)

| Check | Result |
|---|---|
| Every interactive control has an accessible name | Pass. 14 controls, each named from the messages file |
| Every control can take keyboard focus | Pass |
| Tab reaches every control | Pass |
| Large text body size ≥ 18 px | Pass. 14 pt = 18.7 px at 96 DPI (`ui/theme.py`) |
| High contrast ratio ≥ 7:1 | Pass. White on black = 21:1 |
| Theme applies within 1 second, without restart | Pass. Measured under 1 s from the window. Changes made by voice or in the file are picked up within 0.5 s. |
| Status never by colour alone | Pass. Each state has a text label (status line, tray tooltip) and its own tray icon shape, drawn in white on dark only. |
| Window and voice use the same wording | Pass. Both read from `config/messages.en-GB.yaml`, and the test checks they match. |

## Design notes

- The window uses native Windows controls (wxPython), which NVDA and JAWS read without extra work.
  Each control has a visible text label just before it, which Windows uses as its accessible name.
- The status line raises the Windows live-region event (`EVENT_OBJECT_LIVEREGIONCHANGED`) when it
  changes, so NVDA announces "Status: Listening" and so on.
- Replies are spoken by the assistant's own voice and listed in the Conversation list. They are not
  also sent to the screen reader, to avoid hearing everything twice. A screen reader user can
  review them in the list.
- When a confirmation is pending and the window is active, focus moves to **No** (the safe answer).
  Y and N also answer.
- Closing the window only hides it. The tray icon stays, and the hotkeys keep working.
- A short rising tone means "speak now" (turn off with `activation.listening_tone`).

## Manual checklist: must be done by a person with NVDA, monitor off (brief Phase 5)

**Not yet done.** A screen reader session could not be run in the development environment. Record results in the table.

| # | Task (NVDA running, monitor off, keyboard only) | Result | Notes |
|---|---|---|---|
| 1 | Start the app. Hear the greeting with the client's name. | | |
| 2 | Alt+Tab to "Client Assistant". NVDA reads the window title and focuses "Type a request". | | |
| 3 | Type "open Documents", press Enter. Hear "Done. Documents is open." | | |
| 4 | Type "go to gov.ng", press Enter. The browser opens gov.ng. | | |
| 5 | Mark a harmless action as risky in a test install (for example add `open_app` to `risky_actions`). Ask for it. Hear the question, Tab to Yes or No, answer. | | |
| 6 | Press Ctrl+Alt+S. Hear "Stopped". The status line is read as "Status: Stopped, not listening". | | |
| 7 | Tab through every control. Each has a name and role (edit, button, list, check box, spin button). | | |
| 8 | Each control shows a visible focus indicator (sighted helper checks with the monitor on). | | |
| 9 | Turn on Large text and High contrast with the space bar. The window changes within a second. | | |
| 10 | Open the tray menu (Windows+B, arrows, Enter). Every item is read. | | |
| 11 | Repeat 2 to 7 with JAWS, if available. | | |
| 12 | Check the hotkeys do not clash with NVDA or JAWS commands on the client's keyboard layout. | | |
