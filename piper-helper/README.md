# piper-helper

A small program that turns text into speech with [Piper](https://github.com/OHF-Voice/piper1-gpl).
It is licensed under **GPL-3.0-or-later** because piper-tts is.

Client Assistant starts it as a separate process and talks to it over standard input and output
(see the protocol in `piper_helper.py`). The main app does not import Piper. This keeps the GPL
code in its own program that can be replaced. The owner must still confirm with a lawyer that this
arrangement fits their distribution plans (brief section 14).

When distributing, ship this folder's source (or a written offer for it) and the GPL-3.0 text
with the installer.

    uv sync --project piper-helper
    piper-helper/.venv/Scripts/python piper-helper/piper_helper.py models/piper
