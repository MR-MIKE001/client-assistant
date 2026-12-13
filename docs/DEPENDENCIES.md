# Dependencies

Every package, model and voice: version, licence and source. Exact versions of all packages,
including indirect ones, are locked in `uv.lock` and `piper-helper/uv.lock`.

**The owner must confirm every licence before commercial distribution (brief section 14).**
Items marked ⚠ need a decision or legal advice.

## Models and voices

Downloaded by `scripts/fetch_models.py`. Each file is pinned to a commit and checked against its SHA-256 in
`config/models.manifest.json`; a mismatch stops the download.

| Item | Version | Licence | Source | Shipped? |
|---|---|---|---|---|
| Qwen2.5-1.5B-Instruct GGUF Q4_K_M | commit `91cad511` | Apache-2.0 | huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF | In the full installer; otherwise downloaded on first run |
| faster-whisper base (CTranslate2) | commit `ebe41f70` | MIT (OpenAI Whisper weights: MIT) | huggingface.co/Systran/faster-whisper-base | In the full installer; otherwise downloaded on first run |
| faster-whisper small (optional, more accurate) | commit `536b0662` | MIT | huggingface.co/Systran/faster-whisper-small | Optional |
| Piper voice en_GB-alba-medium | commit `7d191292` | Voice data CC BY 4.0 (University of Edinburgh); repository MIT | huggingface.co/rhasspy/piper-voices | In the full installer; otherwise downloaded on first run |
| llama.cpp CPU runtime `b12651` (DLLs only; network backend `ggml-rpc.dll` left out) | b12651 | MIT; `libomp.dll` Apache-2.0 WITH LLVM-exception | github.com/ggml-org/llama.cpp releases | In the full installer; otherwise downloaded on first run |
| ⚠ openWakeWord `hey_jarvis_v0.1`, `melspectrogram`, `embedding_model` | v0.5.1 | **CC BY-NC-SA 4.0 (non-commercial)** per the openWakeWord README | github.com/dscripka/openWakeWord releases | **Never shipped.** Development testing only (group `wake-dev-noncommercial`). |

The alba voice requires attribution under CC BY 4.0. The About text and installer must credit
"Alba voice: University of Edinburgh, CC BY 4.0".

⚠ **Wake phrase:** there is no licensed "hey assistant" model. The wake phrase is off until the owner
supplies one (train a custom openWakeWord model on licensed data, or buy one), and the hotkey works
meanwhile. The two feature models (`melspectrogram.onnx`, `embedding_model.onnx`) must also be
covered by that licence.

## Main application packages (Python 3.12)

| Package | Version | Licence | Use |
|---|---|---|---|
| pydantic | 2.14.4 | MIT | Intents and configuration |
| PyYAML | 6.0.4 | MIT | Configuration files |
| pypdf | 7.2.0 | BSD-3-Clause | Text of PDF documents read aloud (D62); pure Python, nothing in the PDF is run |
| llama-cpp-python | 0.3.38 | MIT | Language model bindings. Its own DLLs are **not** used: they crash on older CPUs (illegal instruction on an i5-6200U). The llama.cpp `b12651` runtime above is used instead. |
| faster-whisper | 1.2.1 | MIT | Speech to text |
| ctranslate2 | 4.9.1 | MIT | Whisper inference (brings Intel OpenMP, which is why the model runs in its own process) |
| av (PyAV) | 19.0.2 | BSD-3-Clause; bundles FFmpeg (LGPL) | Audio decoding for faster-whisper |
| tokenizers | 0.23.3 | Apache-2.0 | Whisper tokenizer |
| huggingface-hub | 2.5.0 | Apache-2.0 | Required by faster-whisper; not used to download at runtime |
| onnxruntime | 1.32.0 | MIT | Wake phrase models |
| openwakeword | 0.6.0 | Apache-2.0 (code only, see models above) | Wake phrase detection |
| sounddevice | 0.5.6 | MIT (bundles PortAudio, MIT) | Microphone and speaker |
| keyboard | 0.13.5 | MIT | Global hotkeys (chosen over pynput, which is LGPL-3.0) |
| numpy | 2.5.5 | BSD-3-Clause and others | Audio arrays |
| pystray | 0.19.5 | LGPL-3.0 | Tray icon. Fine to ship as a separate, replaceable module in the onedir build. |
| Pillow | 13.0.0 | MIT-CMU | Tray icon images |
| wxPython | 4.3.2 | LGPL-2.0+ WITH wxWindows exception | Accessible window (native Windows controls) |
| scipy, scikit-learn | 1.18.1, 1.9.1 | BSD-3-Clause | Pulled in by openwakeword; left out of the installed build |

Development only: pytest 9.2.0 (MIT), hypothesis 6.170.23 (MPL-2.0), ruff 0.17.6 (MIT),
mypy 2.4.1 (MIT), PyInstaller 6.22.3 (GPL-2.0 with bootloader exception: the built app is not GPL).

## Speech helper (separate program, `piper-helper/`)

| Package | Version | Licence |
|---|---|---|
| ⚠ piper-tts | 1.8.0 | **GPL-3.0-or-later** (includes espeak-ng, GPL-3.0) |
| onnxruntime | 1.32.0 | MIT |
| numpy | 2.5.5 | BSD-3-Clause and others |
| pathvalidate | 3.3.1 | MIT |
| flatbuffers, protobuf, packaging | see lock file | Apache-2.0 / BSD |

⚠ Owner decision (2026-11-28): Piper runs as a separate process that the app talks to over pipes,
and the app never imports it. The helper is GPL-3.0. Its source and the GPL text ship with the installer.
A lawyer must confirm this arrangement before any commercial distribution.
