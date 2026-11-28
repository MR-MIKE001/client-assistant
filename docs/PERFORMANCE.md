# Performance

Test machine: Intel Core i5-6200U (2 cores, 4 threads, 2015), 7.9 GB RAM, Windows 11 Pro, CPU only.
This is weaker than the brief's reference laptop (4 cores, 8 GB), so these are worst-case numbers.

## Language model (Phase 2)

Command: `uv run python scripts/evaluate_llm.py`, using the 40 requests in `tests/fixtures/requests.yaml`.

| Model (Q4_K_M) | Threads | Load | Warm-up | Accuracy | Mean | Median | Max | Over 8 s |
|---|---|---|---|---|---|---|---|---|
| Qwen2.5 1.5B Instruct | 2 | 11.2 s | 16.6 s | **39/40 (97.5%)** | 3.55 s | 3.53 s | 7.06 s | 0 |
| Qwen2.5 1.5B Instruct | 4 | 9.5 s | 21.1 s | 39/40 (97.5%) | 3.32 s | 2.89 s | 8.45 s | 1 |
| Qwen2.5 0.5B Instruct | 2 | 2.4 s | 8.1 s | 27/40 (67.5%) | 3.02 s | 2.79 s | 6.68 s | 0 |

**Chosen:** Qwen2.5 1.5B with one thread per physical core (`n_threads: 0`). The 0.5B model fails
the 85% target. Four threads on two cores gained little and caused one timeout.

**The one miss (both 1.5B runs):** "Erm, that one, you know now" was expected to be `unknown`, but
the model produced `open_url https://gov.ng`. The policy allows that site, so a vague request could
open an approved website. With voice input the low-confidence read-back may catch it. Typed input
has no such check.

- "Warm-up" processes the long system prompt once. Later requests reuse it from the cache, which
  makes them about 4 times faster.
- Knowledge answers are the slowest kind (5 to 7 s), because the model writes a sentence.

## Speech recognition (Phase 3): faster-whisper base, int8, CPU

Clips are SYNTHETIC (the Piper voice), in `tests/fixtures/audio/`. Real voices with Nigerian
accents still need testing, which is an owner task.

| Clip | Heard as | Confidence | Time |
|---|---|---|---|
| Open Notepad. | Open Notepad. | 0.72 | 2.2 s |
| Open my Documents folder. | Open my Documents folder. | 0.90 | 2.5 s |
| Open my Invoices folder. | Open my **Envases** folder. (fixed by adding folder names to the recogniser hint) | 0.69 | 2.3 s |
| Go to the website gov dot N G. | Go to the website gov.ng | 0.90 | 2.8 s |
| Repeat that. / Speak slower. / Stop. / Yes. | exact | 0.68 to 0.96 | 2.0 to 2.9 s |
| No. | **New.** | 0.58 | 3.3 s |
| Delete my Downloads. | Delete my downloads. | 0.89 | 2.5 s |

"No" heard as "New" fails safe: it is not taken as an answer, and the question times out and cancels.
Whisper "small" is more accurate but about 3 times slower here; it can be chosen in `default.yaml`.

## Wake phrase (Phase 3): SYNTHETIC trial

`uv run python -m scripts.wake_trial` uses the non-commercial "hey jarvis" test model, because no
"hey assistant" model exists yet.

| Test | Target | Result |
|---|---|---|
| Phrase at 10 speeds (0.8x to 1.2x), light noise | ≥ 9 of 10 | **10 of 10** |
| Ordinary speech, never saying the phrase (16 sentences, 3 speeds, including "hey", "Jarring", "Jane and Harvey") | 0 in 20 minutes | **0 in 20.0 minutes** |

This is one machine voice, not people in a quiet room. The brief's real trial (9 of 10 tries,
20 minutes of ordinary speech) must be repeated by people with the licensed "hey assistant"
model before release.

## Start-up and response (section 13)

| Requirement | Target | Measured on this laptop | Status |
|---|---|---|---|
| Ready to listen | ≤ 20 s | **3.2 s** to hotkey, microphone and recogniser ready. 17.8 s until the language model is warm. Until then, simple commands are understood by rules. | Pass |
| Open-folder request after end of speech | ≤ 3 s | **~3.6 s**: 1.2 s silence wait (config) + 2.4 s transcription + 0.01 s action (plain commands skip the model) | **Miss by ~0.6 s on 2 cores**. Expected to pass on 4 cores. Lowering `silence_timeout_s` to 0.8 would also bring it to ~3.2 s. |
| Request that needs the model | none | about 3.1 s for the model, plus transcription | |
| Idle memory | < 1 GB | App 214 MB + speech helper 146 MB + model worker 1,728 MB = **about 2.1 GB** (the 1.1 GB model file is mapped into memory) | **Miss.** The 0.5B model is about 0.6 GB smaller on disk, but fails the accuracy target (67.5%). Owner decision needed. |
| Stop by hotkey | < 1 s | **0.19 s**, live, with the global hotkey | Pass |
| Stop by tray or window | < 1 s | under 1 s (tests) | Pass |
| Stop by voice while listening | < 1 s | The word must be transcribed first: about 1.2 s silence + 2.4 s here | **Miss on this hardware.** The hotkey and tray meet it. |
