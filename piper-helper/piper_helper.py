# SPDX-License-Identifier: GPL-3.0-or-later
"""Piper speech helper: a separate program, so the GPL-3.0 piper-tts stays out of the main app.

Protocol, over stdin and stdout:
  request:  one JSON line {"voice": "en_GB-alba-medium", "text": "...", "length_scale": 1.0}
  response: one JSON line {"sample_rate": 22050} or {"error": "..."}, then audio chunks.
            Each chunk is a 4-byte little-endian length and that many bytes of mono int16 PCM.
            A zero length ends the reply.
Voices are loaded only from the folder given on the command line.
"""

from __future__ import annotations

import json
import re
import struct
import sys
from pathlib import Path
from typing import Any

VOICE_NAME = re.compile(r"^[A-Za-z0-9_\-]{1,64}$")


def main() -> int:
    from piper import PiperVoice, SynthesisConfig

    voices_dir = Path(sys.argv[1]).resolve()
    out = sys.stdout.buffer
    loaded: dict[str, Any] = {}

    def send_json(value: dict[str, Any]) -> None:
        out.write(json.dumps(value).encode() + b"\n")

    for line in sys.stdin.buffer:
        try:
            request = json.loads(line)
            name = str(request["voice"])
            if not VOICE_NAME.match(name):
                raise ValueError("bad voice name")
            if name not in loaded:
                loaded[name] = PiperVoice.load(voices_dir / f"{name}.onnx")
            voice = loaded[name]
            scale = min(3.0, max(0.3, float(request.get("length_scale", 1.0))))
            config = SynthesisConfig(length_scale=scale)
            text = str(request["text"])[:2000]
        except Exception as exc:  # report and keep serving
            send_json({"error": f"{type(exc).__name__}: {exc}"})
            out.write(struct.pack("<I", 0))
            out.flush()
            continue
        send_json({"sample_rate": voice.config.sample_rate})
        out.flush()
        try:
            for chunk in voice.synthesize(text, syn_config=config):
                data = chunk.audio_int16_bytes
                out.write(struct.pack("<I", len(data)) + data)
                out.flush()
        finally:
            out.write(struct.pack("<I", 0))
            out.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
