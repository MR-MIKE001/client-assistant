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
- Peak memory is recorded below with the full app.

## Start-up and response targets (section 13)

Filled in by Phase 3 measurements below.
